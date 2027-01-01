"""Local AI layer tests: response validation, Ollama client, model manager, analyzer worker."""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.ai import analysis_prompts
from app.ai.model_manager import ModelManager, ModelStatus, generate_benchmark_image, spec_for_model
from app.ai.ollama_client import (
    OllamaChatResponse,
    OllamaClient,
    OllamaError,
    OllamaModelNotFoundError,
    OllamaUnavailableError,
)
from app.ai.resource_monitor import ResourceMonitor
from app.ai.response_validator import (
    AnalysisValidationError,
    extract_json_object,
    parse_analysis_response,
    validate_analysis_payload,
)
from app.ai.screenshot_analyzer import ScreenshotAnalyzer
from app.core.configuration import AppSettings
from app.database.models import ScreenshotInsert
from tests.conftest import FakeModelManager, FakeOllamaClient, make_screenshot_file

VALID_REPLY = {
    "timestamp": "2026-12-25T10:00:00",
    "application": "Visual Studio Code",
    "website": "",
    "activity_category": "Programming",
    "task_description": "Editing a Python script in the code editor.",
    "activity_classification": "productive",
    "confidence": 0.87,
    "visible_evidence": ["code editor with Python syntax highlighting"],
    "possible_task": "Implementing a feature",
    "observations": ["main.py is open"],
    "recommendations": [],
    "sensitive_content_detected": False,
}


# --------------------------------------------------------------------------- response validator
def test_parse_valid_json_and_fenced_json():
    result = parse_analysis_response(json.dumps(VALID_REPLY))
    assert result.application == "Visual Studio Code"
    assert result.activity_category == "Programming"
    assert result.activity_classification == "productive"
    assert result.confidence == pytest.approx(0.87)
    assert result.visible_evidence == ["code editor with Python syntax highlighting"]

    fenced = "Here is the analysis:\n```json\n" + json.dumps(VALID_REPLY) + "\n```\nDone."
    assert parse_analysis_response(fenced).task_description.startswith("Editing a Python script")

    noisy = "Sure! " + json.dumps(VALID_REPLY) + " Hope that helps."
    assert parse_analysis_response(noisy).application == "Visual Studio Code"


def test_parse_tolerates_trailing_commas():
    text = '{"activity_category": "Reading", "task_description": "Reading docs.", "activity_classification": "productive", "confidence": 0.8, "visible_evidence": ["docs page",],}'
    result = parse_analysis_response(text)
    assert result.activity_category == "Reading"
    assert result.visible_evidence == ["docs page"]


def test_parse_rejects_non_json_and_non_object():
    for bad in ("", "   ", "I cannot help with that.", "[1, 2, 3]", "```json\nnot json\n```"):
        with pytest.raises(AnalysisValidationError):
            parse_analysis_response(bad)
    with pytest.raises(AnalysisValidationError):
        extract_json_object("null")


def test_validate_requires_core_fields_and_valid_classification():
    for missing in ("activity_category", "task_description", "activity_classification", "confidence"):
        payload = dict(VALID_REPLY)
        payload.pop(missing)
        with pytest.raises(AnalysisValidationError, match=missing):
            validate_analysis_payload(payload)
    bad = dict(VALID_REPLY, activity_classification="very productive")
    with pytest.raises(AnalysisValidationError):
        validate_analysis_payload(bad)
    empty_category = dict(VALID_REPLY, activity_category="  ")
    with pytest.raises(AnalysisValidationError):
        validate_analysis_payload(empty_category)
    with pytest.raises(AnalysisValidationError):
        validate_analysis_payload(["not", "a", "dict"])  # type: ignore[arg-type]


def test_confidence_coercion_and_bounds():
    assert validate_analysis_payload(dict(VALID_REPLY, confidence="85")).confidence == pytest.approx(0.85)
    assert validate_analysis_payload(dict(VALID_REPLY, confidence="72%")).confidence == pytest.approx(0.72)
    assert validate_analysis_payload(dict(VALID_REPLY, confidence=1)).confidence == pytest.approx(1.0)
    assert validate_analysis_payload(dict(VALID_REPLY, confidence=0)).confidence == pytest.approx(0.0)
    for bad in ("high", 150, -0.5, True, float("nan"), float("inf")):
        with pytest.raises(AnalysisValidationError):
            validate_analysis_payload(dict(VALID_REPLY, confidence=bad))


def test_list_and_bool_coercion_and_fallback_application():
    payload = dict(
        VALID_REPLY,
        application="",
        visible_evidence="single evidence string",
        observations=["a", "b", "c", "d", "e", "f", "g", "h", "i", "j"],
        recommendations=None,
        sensitive_content_detected="yes",
        extra_field="ignored",
    )
    result = validate_analysis_payload(payload, fallback_application="Code.exe")
    assert result.application == "Code.exe"
    assert result.visible_evidence == ["single evidence string"]
    assert len(result.observations) == 8
    assert result.recommendations == []
    assert result.sensitive_content_detected is True
    with pytest.raises(AnalysisValidationError):
        validate_analysis_payload(dict(VALID_REPLY, sensitive_content_detected="maybe"))
    with pytest.raises(AnalysisValidationError):
        validate_analysis_payload(dict(VALID_REPLY, visible_evidence={"not": "a list"}))


# --------------------------------------------------------------------------- Ollama client
class _FakeResponse:
    def __init__(self, status_code: int = 200, payload: Any = None, lines: list[str] | None = None):
        self.status_code = status_code
        self._payload = payload
        self._lines = lines or []
        self.closed = False

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    def iter_lines(self, decode_unicode: bool = False):
        for line in self._lines:
            yield line

    def close(self):
        self.closed = True


class _FakeSession:
    def __init__(self, responses: list[_FakeResponse]):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def get(self, url, timeout=None):
        self.calls.append({"method": "GET", "url": url, "timeout": timeout})
        return self.responses.pop(0)

    def post(self, url, json=None, timeout=None, **kwargs):
        self.calls.append({"method": "POST", "url": url, "json": json, "timeout": timeout, **kwargs})
        return self.responses.pop(0)

    def close(self):
        pass


def test_ollama_client_rejects_non_loopback_urls():
    for bad in ("http://192.168.0.5:11434", "https://api.example.com", "http://0.0.0.0:11434"):
        with pytest.raises(ValueError):
            OllamaClient(bad)
    assert OllamaClient("http://localhost:11434/").base_url == "http://localhost:11434"


def test_chat_request_payload_and_metrics_parsing():
    session = _FakeSession([
        _FakeResponse(200, {
            "model": "qwen3-vl:2b-instruct",
            "message": {"role": "assistant", "content": json.dumps(VALID_REPLY)},
            "total_duration": 2_500_000_000,
            "load_duration": 300_000_000,
            "prompt_eval_count": 812,
            "eval_count": 140,
            "eval_duration": 1_900_000_000,
            "done_reason": "stop",
        })
    ])
    client = OllamaClient("http://127.0.0.1:11434", session=session)
    response = client.chat(
        "qwen3-vl:2b-instruct", "Analyze this screenshot.",
        images_b64=["QUJD"], system="You are DeskBuddy.",
        keep_alive="15m",
        options={"temperature": 0, "num_ctx": 4096, "num_predict": 420, "num_thread": 8, "num_gpu": 0},
        format_schema=analysis_prompts.ANALYSIS_JSON_SCHEMA, think=False, timeout=300,
    )
    assert response.content == json.dumps(VALID_REPLY)
    assert response.total_duration_ms == pytest.approx(2500.0)
    assert response.load_duration_ms == pytest.approx(300.0)
    assert response.prompt_eval_count == 812 and response.eval_count == 140
    assert response.eval_duration_ms == pytest.approx(1900.0)
    call = session.calls[0]
    assert call["url"] == "http://127.0.0.1:11434/api/chat"
    payload = call["json"]
    assert payload["model"] == "qwen3-vl:2b-instruct"
    assert payload["stream"] is False
    assert payload["think"] is False
    assert payload["keep_alive"] == "15m"
    assert payload["format"] == analysis_prompts.ANALYSIS_JSON_SCHEMA
    assert payload["options"]["num_gpu"] == 0
    assert payload["messages"][0] == {"role": "system", "content": "You are DeskBuddy."}
    assert payload["messages"][1]["images"] == ["QUJD"]
    assert payload["messages"][1]["content"] == "Analyze this screenshot."


def test_chat_falls_back_to_json_format_on_http_400():
    session = _FakeSession([
        _FakeResponse(400, {"error": "invalid format"}),
        _FakeResponse(200, {"message": {"content": json.dumps(VALID_REPLY)}}),
    ])
    client = OllamaClient("http://127.0.0.1:11434", session=session)
    response = client.chat("qwen3-vl:2b-instruct", "prompt", format_schema={"type": "object"})
    assert response.content
    assert session.calls[0]["json"]["format"] == {"type": "object"}
    assert session.calls[1]["json"]["format"] == "json"


def test_chat_error_mapping():
    session = _FakeSession([_FakeResponse(404, {"error": "model 'x' not found"})])
    client = OllamaClient("http://127.0.0.1:11434", session=session)
    with pytest.raises(OllamaModelNotFoundError):
        client.chat("x", "prompt")
    session = _FakeSession([_FakeResponse(500, {"error": "boom"})])
    with pytest.raises(OllamaError):
        OllamaClient("http://127.0.0.1:11434", session=session).chat("x", "prompt")
    session = _FakeSession([_FakeResponse(200, {"error": "model not found"})])
    with pytest.raises(OllamaModelNotFoundError):
        OllamaClient("http://127.0.0.1:11434", session=session).chat("x", "prompt")


def test_unreachable_server_raises_unavailable():
    class _BoomSession:
        def get(self, *a, **k):
            import requests

            raise requests.ConnectionError("refused")

        def post(self, *a, **k):
            import requests

            raise requests.ConnectionError("refused")

    client = OllamaClient("http://127.0.0.1:11434", session=_BoomSession())
    assert client.is_server_available() is False
    with pytest.raises(OllamaUnavailableError):
        client.chat("m", "p")


def test_list_and_find_models():
    listing = {"models": [{"name": "qwen3-vl:2b-instruct"}, {"name": "llama3:latest"}]}
    session = _FakeSession([_FakeResponse(200, listing) for _ in range(4)])
    client = OllamaClient("http://127.0.0.1:11434", session=session)
    assert len(client.list_models()) == 2
    assert client.find_model("qwen3-vl:2b-instruct")["name"] == "qwen3-vl:2b-instruct"
    assert client.find_model("llama3")["name"] == "llama3:latest"
    assert client.find_model("qwen3-vl:4b-instruct") is None


def test_pull_model_reports_progress_and_honours_cancel():
    lines = [
        json.dumps({"status": "pulling manifest"}),
        json.dumps({"status": "pulling abc", "digest": "sha256:abc", "total": 200, "completed": 50}),
        json.dumps({"status": "pulling abc", "digest": "sha256:abc", "total": 200, "completed": 200}),
        json.dumps({"status": "success"}),
    ]
    session = _FakeSession([_FakeResponse(200, lines=lines)])
    client = OllamaClient("http://127.0.0.1:11434", session=session)
    events: list[dict] = []
    client.pull_model("qwen3-vl:2b-instruct", progress_callback=events.append)
    assert session.calls[0]["url"].endswith("/api/pull")
    assert session.calls[0]["json"] == {"model": "qwen3-vl:2b-instruct", "stream": True}
    assert events[1]["percent"] == pytest.approx(25.0)
    assert events[-1]["percent"] == 100.0 and events[-1]["status"] == "success"

    cancel = threading.Event()
    cancel.set()
    session = _FakeSession([_FakeResponse(200, lines=lines)])
    client = OllamaClient("http://127.0.0.1:11434", session=session)
    from app.ai.ollama_client import OllamaCancelledError

    with pytest.raises(OllamaCancelledError):
        client.pull_model("qwen3-vl:2b-instruct", cancel_event=cancel)


# --------------------------------------------------------------------------- resource monitor
def test_resource_monitor_defers_on_low_ram_and_high_cpu(monkeypatch):
    monitor = ResourceMonitor(sample_cpu_blocking=False)
    settings = AppSettings()
    monkeypatch.setattr(ResourceMonitor, "available_ram_mb", staticmethod(lambda: 900.0))
    defer, reason = monitor.should_defer(settings, model_loaded=True, required_load_ram_mb=3400)
    assert defer is True and "memory" in reason.lower()
    monkeypatch.setattr(ResourceMonitor, "available_ram_mb", staticmethod(lambda: 8000.0))
    monkeypatch.setattr(monitor, "cpu_percent", lambda interval=0.2: 95.0)
    defer, reason = monitor.should_defer(settings, model_loaded=True, required_load_ram_mb=3400)
    assert defer is True and "cpu" in reason.lower()
    settings.ai.pause_on_high_load = False
    assert monitor.should_defer(settings, model_loaded=True, required_load_ram_mb=3400) == (False, "")
    settings.ai.pause_on_high_load = True
    monkeypatch.setattr(monitor, "cpu_percent", lambda interval=0.2: 20.0)
    assert monitor.should_defer(settings, model_loaded=True, required_load_ram_mb=3400) == (False, "")
    # When the model is not loaded yet, loading RAM is required.
    monkeypatch.setattr(ResourceMonitor, "available_ram_mb", staticmethod(lambda: 3000.0))
    defer, reason = monitor.should_defer(settings, model_loaded=False, required_load_ram_mb=3400)
    assert defer is True and "load" in reason.lower()


def test_resource_logging_and_pruning(app_service):
    monitor = ResourceMonitor(sample_cpu_blocking=False)
    snap = monitor.log_resources(app_service.db, app_service.paths, low_resource=True)
    assert snap.total_ram_mb > 0 and snap.available_ram_mb > 0
    assert app_service.db.get_metrics("cpu_percent")
    old = (datetime.now() - timedelta(days=30)).isoformat(timespec="seconds")
    app_service.db.add_metric("cpu_percent", 10.0, "%", recorded_at=old)
    removed = ResourceMonitor.prune_metrics(app_service.db, keep_days=14)
    assert removed >= 1


# --------------------------------------------------------------------------- model manager
class _StatusClient:
    """Minimal client double for ModelManager status checks."""

    def __init__(self, *, server=True, models=None, running=None, capabilities=None, show_error=None):
        self.base_url = "http://127.0.0.1:11434"
        self.server = server
        self.models = models if models is not None else ["qwen3-vl:2b-instruct"]
        self.running = running or []
        self.capabilities = capabilities if capabilities is not None else ["completion", "vision"]
        self.show_error = show_error

    def is_server_available(self, timeout=1.5):
        return self.server

    def list_models(self, timeout=3.0):
        return [{"name": m} for m in self.models]

    def running_models(self, timeout=3.0):
        return [{"name": m} for m in self.running]

    def show_model(self, model, timeout=5.0):
        if self.show_error:
            raise self.show_error
        return {"capabilities": self.capabilities}


def _manager(client, exe="C:/fake/ollama.exe"):
    return ModelManager(client=client, executable_finder=lambda: exe, server_starter=lambda *_: False)


def test_model_status_ready_when_installed_and_vision_capable():
    manager = _manager(_StatusClient(running=["qwen3-vl:2b-instruct"]))
    status = manager.refresh_status(AppSettings())
    assert status.model_available is True
    assert status.model_loaded is True
    assert status.vision_supported is True
    assert "Ready" in status.message
    assert manager.cached_status() is status


def test_model_status_missing_model_and_missing_ollama():
    manager = _manager(_StatusClient(models=["llama3:latest"]))
    status = manager.refresh_status(AppSettings())
    assert status.model_available is False and status.model_present is False
    assert "isn't downloaded yet" in status.message
    assert "approval" in status.message.lower()

    manager = _manager(_StatusClient(server=False), exe=None)
    status = manager.refresh_status(AppSettings())
    assert status.ollama_installed is False and status.model_available is False
    assert "isn't installed" in status.message

    manager = _manager(_StatusClient(server=False), exe="C:/fake/ollama.exe")
    status = manager.refresh_status(AppSettings())
    assert status.ollama_installed is True and status.server_available is False
    assert "isn't responding" in status.message


def test_model_status_rejects_non_vision_model():
    manager = _manager(_StatusClient(capabilities=["completion"]))
    status = manager.refresh_status(AppSettings())
    assert status.model_available is False
    assert status.vision_supported is False
    assert "vision" in status.message.lower()


class _FakeOwnedProcess:
    def __init__(self, pid: int = 43210):
        self.pid = pid
        self.terminated = False
        self.waited = False

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        self.waited = True
        return 0


def test_owned_ollama_process_is_stopped_on_shutdown(monkeypatch):
    import app.ai.model_manager as model_manager_module

    events: list[tuple[Any, ...]] = []
    process = _FakeOwnedProcess()

    def fake_popen(args, **kwargs):
        events.append(("popen", list(args)))
        return process

    def fake_run(args, **kwargs):
        events.append(("run", list(args), kwargs.get("timeout")))

        class Completed:
            returncode = 0

        return Completed()

    monkeypatch.setattr(model_manager_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(model_manager_module.subprocess, "run", fake_run)

    manager = ModelManager(
        client=_StatusClient(server=True),
        executable_finder=lambda: "C:/fake/ollama.exe",
    )
    assert manager.start_server(AppSettings()) is True
    assert manager._owned_server_process is process
    assert events[0] == ("popen", ["C:/fake/ollama.exe", "serve"])

    manager.shutdown()
    assert manager._owned_server_process is None
    if sys.platform == "win32":
        assert ("run", ["taskkill", "/PID", "43210", "/T", "/F"], 10) in events
        assert process.waited is True
    else:
        assert process.terminated is True


def test_already_running_ollama_server_is_not_tracked_or_stopped(monkeypatch):
    import app.ai.model_manager as model_manager_module

    events: list[tuple[Any, ...]] = []

    def fail_popen(*args, **kwargs):  # pragma: no cover - assertion helper
        events.append(("popen", args))
        raise AssertionError("DeskBuddy must not start a second Ollama server")

    monkeypatch.setattr(model_manager_module.subprocess, "Popen", fail_popen)

    manager = ModelManager(
        client=_StatusClient(server=True),
        executable_finder=lambda: "C:/fake/ollama.exe",
    )
    status = manager.refresh_status(AppSettings(), auto_start_server=True)
    assert status.server_available is True
    assert manager._owned_server_process is None
    manager.shutdown()
    assert events == []


def test_failed_owned_ollama_start_is_stopped_again(monkeypatch):
    import app.ai.model_manager as model_manager_module

    events: list[tuple[Any, ...]] = []
    process = _FakeOwnedProcess(pid=5555)

    def fake_popen(args, **kwargs):
        events.append(("popen", list(args)))
        return process

    def fake_run(args, **kwargs):
        events.append(("run", list(args), kwargs.get("timeout")))

        class Completed:
            returncode = 0

        return Completed()

    clock = {"now": 0.0}

    def fake_monotonic():
        return clock["now"]

    def fake_sleep(delay):
        clock["now"] += 20.0

    monkeypatch.setattr(model_manager_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(model_manager_module.subprocess, "run", fake_run)
    monkeypatch.setattr(model_manager_module.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(model_manager_module.time, "sleep", fake_sleep)

    manager = ModelManager(
        client=_StatusClient(server=False),
        executable_finder=lambda: "C:/fake/ollama.exe",
    )
    assert manager.start_server(AppSettings()) is False
    assert manager._owned_server_process is None
    assert ("popen", ["C:/fake/ollama.exe", "serve"]) in events
    if sys.platform == "win32":
        assert ("run", ["taskkill", "/PID", "5555", "/T", "/F"], 10) in events
    else:
        assert process.terminated is True


def test_owned_ollama_stop_falls_back_to_terminate_when_taskkill_fails(monkeypatch):
    import app.ai.model_manager as model_manager_module

    process = _FakeOwnedProcess(pid=7777)

    def fake_run(args, **kwargs):
        class Completed:
            returncode = 1

        return Completed()

    monkeypatch.setattr(model_manager_module.subprocess, "run", fake_run)

    manager = ModelManager(
        client=_StatusClient(server=True),
        executable_finder=lambda: "C:/fake/ollama.exe",
    )
    manager._owned_server_process = process
    manager.shutdown()
    assert manager._owned_server_process is None
    assert process.terminated is True
    assert process.waited is True


def test_owned_ollama_stop_ignores_already_exited_process(monkeypatch):
    import app.ai.model_manager as model_manager_module

    events: list[tuple[Any, ...]] = []

    class ExitedProcess(_FakeOwnedProcess):
        def poll(self):
            return 0

    def fail_run(*args, **kwargs):  # pragma: no cover - assertion helper
        events.append(("run", args))
        raise AssertionError("An exited process must not be killed again")

    monkeypatch.setattr(model_manager_module.subprocess, "run", fail_run)

    manager = ModelManager(
        client=_StatusClient(server=True),
        executable_finder=lambda: "C:/fake/ollama.exe",
    )
    manager._owned_server_process = ExitedProcess(pid=8888)
    manager.shutdown()
    assert manager._owned_server_process is None
    assert events == []


def test_pull_model_requires_explicit_approval():
    manager = _manager(_StatusClient())
    with pytest.raises(PermissionError):
        manager.pull_model("qwen3-vl:2b-instruct", approved=False, settings=AppSettings())
    with pytest.raises(ValueError):
        manager.pull_model("../evil", approved=True, settings=AppSettings())


def test_model_catalog_and_specs():
    spec = spec_for_model("qwen3-vl:2b-instruct")
    assert spec.download_gb == 1.9 and spec.recommended_default is True
    assert spec_for_model("qwen3-vl:4b-instruct").download_gb == 3.3
    assert spec_for_model("qwen3-vl:8b-instruct").download_gb == 6.2
    custom = spec_for_model("my-vlm:7b")
    assert custom.download_gb > 0 and custom.peak_ram_mb >= 3000


def test_generate_benchmark_image(tmp_path: Path):
    target = tmp_path / "bench.png"
    generate_benchmark_image(target)
    assert target.exists() and target.stat().st_size > 5000
    from PIL import Image

    with Image.open(target) as image:
        assert image.size[0] >= 1000


def test_benchmark_model_mirrors_production_request_and_token_budget(tmp_path: Path):
    from app.ai.ollama_client import OllamaChatResponse

    image = generate_benchmark_image(tmp_path / "bench.jpg")
    reply = dict(VALID_REPLY)

    class _BenchClient(_StatusClient):
        base_url = "http://127.0.0.1:11434"

        def __init__(self):
            super().__init__(server=True, models=["qwen3-vl:4b-instruct"], running=[])
            self.calls: list[dict[str, Any]] = []
            self.unloaded: list[str] = []

        def is_server_available(self, timeout=1.5):
            return True

        def is_model_loaded(self, model, timeout=3.0):
            return False

        def unload_model(self, model, timeout=10.0):
            self.unloaded.append(model)

        def chat(self, model, prompt, **kwargs):
            self.calls.append({"model": model, "prompt": prompt, **kwargs})
            return OllamaChatResponse(
                content=json.dumps(reply), model=model, total_duration_ms=12_000.0,
                load_duration_ms=1_000.0, prompt_eval_count=1_500, eval_count=300,
                eval_duration_ms=75_000.0,
            )

    client = _BenchClient()
    manager = _manager(client)
    settings = AppSettings()
    result = manager.benchmark_model("qwen3-vl:4b-instruct", image, settings, unload_first=True, keep_loaded=False, timeout=60.0)
    call = client.calls[0]
    assert call["prompt"] == analysis_prompts.build_analysis_prompt(False)
    assert call["system"] == analysis_prompts.SYSTEM_PROMPT
    assert call["format_schema"] == analysis_prompts.ANALYSIS_JSON_SCHEMA
    assert call["options"]["num_predict"] == settings.ai.num_predict == 768
    assert call["options"]["num_gpu"] == 0 and call["options"]["num_thread"] == 8
    assert call["timeout"] == 60.0 and call["think"] is False and call["keep_alive"] == 0
    assert result["valid_json"] is True
    assert result["format"] == "json-schema" and result["num_predict"] == 768
    assert result["fields"]["task_description"] == reply["task_description"]
    assert result["eval_tokens_per_s"] == pytest.approx(4.0)
    assert client.unloaded == ["qwen3-vl:4b-instruct"]
    # An explicit override is honoured (e.g. comparing token budgets in benchmarks).
    manager.benchmark_model("qwen3-vl:4b-instruct", image, settings, unload_first=False, keep_loaded=False, timeout=60.0, max_tokens=512)
    assert client.calls[1]["options"]["num_predict"] == 512


# --------------------------------------------------------------------------- analyzer worker
class _NoDeferResources:
    def should_defer(self, settings, *, model_loaded, required_load_ram_mb):
        return False, ""


def _make_analyzer(app_service, client: FakeOllamaClient, *, available=True, events=None, sessions=None):
    manager = FakeModelManager(client, available=available)
    analyzer = ScreenshotAnalyzer(
        db=app_service.db,
        paths=app_service.paths,
        privacy=app_service.privacy,
        settings_provider=app_service.current_settings,
        model_manager=manager,  # type: ignore[arg-type]
        resource_monitor=_NoDeferResources(),  # type: ignore[arg-type]
        event_callback=(lambda topic, payload: events.append((topic, payload))) if events is not None else None,
        on_sessions_changed=(lambda day: sessions.append(day)) if sessions is not None else None,
    )
    return analyzer, manager


def _pending_capture(app_service, when: datetime, *, name="shot.jpg", color=(40, 110, 160)):
    file_path, rel = make_screenshot_file(app_service.paths, when, name, color=color)
    sid = app_service.db.insert_screenshot(
        ScreenshotInsert(
            captured_at=when.replace(microsecond=0).isoformat(), file_path=rel,
            file_size=file_path.stat().st_size, active_app="Visual Studio Code",
            process_name="Code.exe", window_title="main.py", status="pending",
            queued_at=when.replace(microsecond=0).isoformat(),
        )
    )
    return sid, file_path


def test_analyzer_success_persists_analysis_and_rebuilds_day(enabled_app):
    events: list[tuple[str, dict]] = []
    sessions: list[str] = []
    client = FakeOllamaClient([VALID_REPLY])
    analyzer, manager = _make_analyzer(enabled_app, client, events=events, sessions=sessions)
    when = datetime(2026, 12, 25, 10, 0, 0)
    sid, _ = _pending_capture(enabled_app, when)
    analyzer.process_one(sid)

    row = enabled_app.db.get_screenshot(sid)
    assert row["status"] == "analyzed"
    assert row["model"] == "qwen3-vl:2b-instruct"
    assert row["inference_ms"] > 0
    analysis = enabled_app.db.get_analysis(sid)
    assert analysis["timestamp"] == "2026-12-25T10:00:00"  # capture time, never a model-invented time
    assert analysis["activity_category"] == "Programming"
    assert analysis["activity_classification"] == "productive"
    assert analysis["confidence"] == pytest.approx(0.87)
    assert analysis["raw_model"] == ""  # raw model text is never stored
    assert sessions == ["2026-12-25"]
    topics = [topic for topic, _ in events]
    assert topics == ["analysis_started", "analysis_complete"]
    assert events[1][1]["day"] == "2026-12-25"

    # Request shape: single image, JSON schema, CPU-first options, no GPU offload.
    call = client.calls[0]
    assert call["model"] == "qwen3-vl:2b-instruct"
    assert len(call["images_b64"]) == 1
    assert call["format_schema"] == analysis_prompts.ANALYSIS_JSON_SCHEMA
    assert call["think"] is False
    assert call["options"]["num_gpu"] == 0
    assert call["options"]["num_thread"] == 8
    assert call["options"]["temperature"] == 0
    assert call["options"]["num_ctx"] == 4096
    assert call["options"]["num_predict"] == 768
    assert call["timeout"] == 900
    assert call["keep_alive"] == "15m"
    assert enabled_app.db.get_metrics("inference_duration_ms")


def test_analyzer_repairs_invalid_json_without_resending_image(enabled_app):
    events: list[tuple[str, dict]] = []
    client = FakeOllamaClient(["I think this is a code editor, not JSON.", VALID_REPLY])
    analyzer, _ = _make_analyzer(enabled_app, client, events=events)
    sid, _ = _pending_capture(enabled_app, datetime(2026, 12, 25, 10, 0, 0))
    analyzer.process_one(sid)
    assert enabled_app.db.get_screenshot(sid)["status"] == "analyzed"
    assert analyzer.counters["repairs"] == 1
    assert len(client.calls) == 2
    assert "images_b64" in client.calls[0]
    assert "images_b64" not in client.calls[1]  # repair is text-only
    assert "not valid JSON" in client.calls[1]["prompt"]


def test_analyzer_retries_then_marks_failed(enabled_app):
    events: list[tuple[str, dict]] = []
    client = FakeOllamaClient(["nope", "still nope", "nope again", "nope", "nope", "nope"])
    analyzer, _ = _make_analyzer(enabled_app, client, events=events)
    sid, _ = _pending_capture(enabled_app, datetime(2026, 12, 25, 10, 0, 0))
    analyzer.process_one(sid)
    row = enabled_app.db.get_screenshot(sid)
    assert row["status"] == "failed"
    assert row["analysis_attempts"] == 3  # 1 + retry_max(2)
    assert "Analysis failed after retries" in row["status_reason"]
    assert analyzer.counters["failed"] == 1
    assert any(topic == "analysis_failed" for topic, _ in events)
    assert enabled_app.db.get_analysis(sid) is None


def test_analyzer_defers_when_server_unavailable(enabled_app):
    events: list[tuple[str, dict]] = []
    client = FakeOllamaClient([])
    analyzer, manager = _make_analyzer(enabled_app, client, available=False, events=events)
    sid, _ = _pending_capture(enabled_app, datetime(2026, 12, 25, 10, 0, 0))
    worker = threading.Thread(target=analyzer.process_one, args=(sid,), daemon=True)
    worker.start()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and analyzer.counters["deferred"] == 0:
        time.sleep(0.02)
    analyzer._stop.set()
    analyzer._wake.set()
    worker.join(timeout=5.0)
    assert not worker.is_alive()
    row = enabled_app.db.get_screenshot(sid)
    assert row["status"] == "pending"  # stays queued for automatic retry
    assert analyzer.counters["deferred"] >= 1
    assert any(topic == "analysis_deferred" for topic, _ in events)
    assert client.calls == []  # no inference request was attempted


def test_analyzer_marks_missing_file_expired(enabled_app):
    events: list[tuple[str, dict]] = []
    analyzer, _ = _make_analyzer(enabled_app, FakeOllamaClient([]), events=events)
    sid = enabled_app.db.insert_screenshot(
        ScreenshotInsert(captured_at="2026-12-25T10:00:00", file_path="2026/12/25/missing.jpg", status="pending")
    )
    analyzer.process_one(sid)
    row = enabled_app.db.get_screenshot(sid)
    assert row["status"] == "expired"
    assert any(topic == "analysis_skipped" for topic, _ in events)


def test_analyzer_scrubs_sensitive_results_and_purges_file(enabled_app):
    events: list[tuple[str, dict]] = []
    leaky = dict(VALID_REPLY, task_description="Typing card 4539 1488 0343 6467 into checkout", application="Chrome")
    analyzer, _ = _make_analyzer(enabled_app, FakeOllamaClient([leaky]), events=events)
    sid, file_path = _pending_capture(enabled_app, datetime(2026, 12, 25, 10, 0, 0))
    assert file_path.exists()
    analyzer.process_one(sid)
    row = enabled_app.db.get_screenshot(sid)
    assert row["status"] == "sensitive"
    assert row["file_path"] is None and row["file_deleted"] == 1
    assert not file_path.exists()
    analysis = enabled_app.db.get_analysis(sid)
    assert analysis["sensitive_content_detected"] is True
    assert analysis["activity_category"] == "Idle or Uncertain"
    assert analysis["activity_classification"] == "uncertain"
    assert "4539" not in json.dumps(analysis)
    assert "checkout" not in json.dumps(analysis).lower()
    assert analyzer.counters["sensitive"] == 1
    assert any(topic == "analysis_sensitive" for topic, _ in events)


def test_analyzer_applies_low_confidence_policy(enabled_app):
    low = dict(VALID_REPLY, confidence=0.3, activity_category="Programming", activity_classification="productive")
    analyzer, _ = _make_analyzer(enabled_app, FakeOllamaClient([low]))
    sid, _ = _pending_capture(enabled_app, datetime(2026, 12, 25, 10, 0, 0))
    analyzer.process_one(sid)
    analysis = enabled_app.db.get_analysis(sid)
    assert analysis["activity_classification"] == "uncertain"
    assert analysis["task_description"].startswith("Uncertain:")
    assert analysis["low_confidence"] is True


def test_analyzer_low_resource_mode_uses_smaller_budget(enabled_app):
    settings = enabled_app.current_settings()
    settings.ai.low_resource_mode = True
    enabled_app.settings = enabled_app.config_manager.save(settings)
    enabled_app.privacy.reload(enabled_app.settings)
    client = FakeOllamaClient([VALID_REPLY])
    analyzer, _ = _make_analyzer(enabled_app, client)
    sid, _ = _pending_capture(enabled_app, datetime(2026, 12, 25, 10, 0, 0))
    analyzer.process_one(sid)
    call = client.calls[0]
    assert call["options"]["num_predict"] == 340
    assert call["options"]["num_thread"] == 6


def test_analyzer_delete_after_analysis_purges_file(enabled_app):
    settings = enabled_app.current_settings()
    settings.capture.delete_after_analysis = True
    enabled_app.settings = enabled_app.config_manager.save(settings)
    enabled_app.privacy.reload(enabled_app.settings)
    analyzer, _ = _make_analyzer(enabled_app, FakeOllamaClient([VALID_REPLY]))
    sid, file_path = _pending_capture(enabled_app, datetime(2026, 12, 25, 10, 0, 0))
    analyzer.process_one(sid)
    row = enabled_app.db.get_screenshot(sid)
    assert row["status"] == "analyzed"
    assert row["file_deleted"] == 1 and not file_path.exists()
    assert enabled_app.db.get_analysis(sid) is not None


def test_analyzer_queue_is_bounded_and_deduplicates_ids(enabled_app):
    analyzer, _ = _make_analyzer(enabled_app, FakeOllamaClient([]))
    settings = enabled_app.current_settings()
    settings.ai.max_queue_size = 2
    assert analyzer.submit(1, settings) is True
    assert analyzer.submit(1, settings) is True  # already queued
    assert analyzer.submit(2, settings) is True
    assert analyzer.submit(3, settings) is False  # bounded queue full
    assert analyzer.queue_size() == 2


def test_analyzer_worker_thread_processes_queue_and_stops(enabled_app):
    client = FakeOllamaClient([VALID_REPLY])
    analyzer, _ = _make_analyzer(enabled_app, client)
    sid, _ = _pending_capture(enabled_app, datetime(2026, 12, 25, 10, 0, 0))
    analyzer.start()
    try:
        assert analyzer.is_running
        assert analyzer.submit(sid, enabled_app.current_settings()) is True
        assert analyzer.drain(timeout=10.0)
        assert enabled_app.db.get_screenshot(sid)["status"] == "analyzed"
    finally:
        analyzer.stop(timeout=3.0)
    assert not analyzer.is_running


def test_analyzer_skips_within_inference_interval(enabled_app):
    events: list[tuple[str, dict]] = []
    analyzer, _ = _make_analyzer(enabled_app, FakeOllamaClient([]), events=events)
    analyzer._last_inference_capture_at = datetime(2026, 12, 25, 10, 0, 0)
    sid, _ = _pending_capture(enabled_app, datetime(2026, 12, 25, 10, 0, 30))
    analyzer.process_one(sid)
    row = enabled_app.db.get_screenshot(sid)
    assert row["status"] == "skipped"
    assert "inference interval" in row["status_reason"]
    assert analyzer.counters["skipped_interval"] == 1
