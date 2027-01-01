"""Local model catalog, Ollama discovery/lifecycle, downloads and benchmarking."""

from __future__ import annotations

import base64
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import psutil

from app.ai import analysis_prompts
from app.ai.ollama_client import (
    OllamaCancelledError,
    OllamaClient,
    OllamaError,
    OllamaModelNotFoundError,
    OllamaTimeoutError,
    OllamaUnavailableError,
)
from app.ai.resource_monitor import ollama_rss_mb
from app.core.configuration import AppSettings, MODEL_NAME_RE
from app.database.database import Database
from app.utils.time_utils import now_local, to_iso

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[dict[str, Any]], None]


@dataclass(frozen=True, slots=True)
class ModelSpec:
    name: str
    label: str
    parameters: str
    download_gb: float
    peak_ram_mb: int
    min_total_ram_gb: float
    speed: str
    quality: str
    role: str
    context: str = "256K"
    recommended_default: bool = False
    note: str = ""


MODEL_CATALOG: dict[str, ModelSpec] = {
    "qwen3-vl:2b-instruct": ModelSpec(
        name="qwen3-vl:2b-instruct",
        label="Qwen3-VL 2B Instruct",
        parameters="2.1B",
        download_gb=1.9,
        peak_ram_mb=3400,
        min_total_ram_gb=8.0,
        speed="≈60 s per screenshot on CPU (measured, i5-1334U)",
        quality="Good for app/category/task recognition",
        role="Default on this hardware",
        recommended_default=True,
        note="Explicit Instruct tag; measured ~2.8 GB peak Ollama RAM and 61 s per 1280 px screenshot on the reference laptop, so it roughly matches a 60 s capture interval.",
    ),
    "qwen3-vl:4b-instruct": ModelSpec(
        name="qwen3-vl:4b-instruct",
        label="Qwen3-VL 4B Instruct",
        parameters="4.4B",
        download_gb=3.3,
        peak_ram_mb=5200,
        min_total_ram_gb=12.0,
        speed="≈116 s per screenshot on CPU (measured, 1.9× slower than 2B)",
        quality="More detailed descriptions, not benchmarked as more accurate",
        role="Optional quality upgrade",
        note="Measured ~4.4 GB peak Ollama RAM. Cannot keep up with a 60 s capture interval on the reference laptop; raise the capture/analysis interval if you select it.",
    ),
    "qwen3-vl:8b-instruct": ModelSpec(
        name="qwen3-vl:8b-instruct",
        label="Qwen3-VL 8B Instruct",
        parameters="8.8B",
        download_gb=6.2,
        peak_ram_mb=8400,
        min_total_ram_gb=16.0,
        speed="Slow on CPU",
        quality="Best detail of the three CPU options",
        role="Only if hardware supports it",
        note="On a 16 GB CPU-only laptop, 8B is heavy. DeskBuddy requires free RAM before loading it.",
    ),
    "qwen3-vl:2b": ModelSpec(
        name="qwen3-vl:2b",
        label="Qwen3-VL 2B (thinking tag)",
        parameters="2.1B",
        download_gb=1.9,
        peak_ram_mb=3800,
        min_total_ram_gb=8.0,
        speed="Slower — emits reasoning before the answer",
        quality="Good, but wastes CPU time on hidden reasoning",
        role="Legacy alias (not recommended)",
        note="The unqualified :2b tag is now a thinking variant. Prefer qwen3-vl:2b-instruct.",
    ),
    "qwen3-vl:4b": ModelSpec(
        name="qwen3-vl:4b",
        label="Qwen3-VL 4B (thinking tag)",
        parameters="4.4B",
        download_gb=3.3,
        peak_ram_mb=5800,
        min_total_ram_gb=12.0,
        speed="Slow on CPU — long reasoning",
        quality="Detailed, but reasoning can be truncated",
        role="Legacy alias (not recommended)",
        note="Prefer qwen3-vl:4b-instruct for structured JSON analysis.",
    ),
}

_PROCESS_NAMES = ("ollama.exe", "ollama app.exe")


def _parse_version_number(name: str) -> float:
    match = re.search(r"(\d+(?:\.\d+)?)b", (name or "").lower())
    return float(match.group(1)) if match else 0.0


def spec_for_model(model: str) -> ModelSpec:
    if model in MODEL_CATALOG:
        return MODEL_CATALOG[model]
    size = _parse_version_number(model)
    if size:
        download = round(max(1.0, size * 0.72 + 0.45), 1)
        peak = int(max(3000, download * 1024 * 0.9 + 1600))
        min_ram = max(8.0, round(peak / 1024.0 + 2.5, 1))
        return ModelSpec(
            name=model, label=model, parameters=f"~{size:g}B", download_gb=download,
            peak_ram_mb=peak, min_total_ram_gb=min_ram, speed="Unknown — benchmark before use",
            quality="Unknown", role="Custom local model",
            note="Custom tags are allowed if they are local vision models on loopback Ollama.",
        )
    return ModelSpec(
        name=model, label=model, parameters="unknown", download_gb=2.0, peak_ram_mb=4000,
        min_total_ram_gb=8.0, speed="Unknown — benchmark before use", quality="Unknown",
        role="Custom local model", note="Custom tag on your local Ollama server.",
    )


@dataclass(slots=True)
class HardwareInfo:
    cpu_name: str
    physical_cores: int
    logical_cores: int
    total_ram_gb: float
    os_name: str
    gpu_names: list[str] = field(default_factory=list)
    backend_note: str = ""


@dataclass(slots=True)
class ModelStatus:
    ollama_installed: bool
    ollama_path: str | None
    server_available: bool
    model_present: bool
    model_available: bool
    model_loaded: bool
    effective_model: str
    configured_model: str
    message: str
    hint: str = ""
    vision_supported: bool | None = None
    fits_ram: bool = True
    free_ram_mb: float = 0.0
    total_ram_gb: float = 0.0
    download_gb: float = 0.0
    low_resource_mode: bool = False
    models_installed: list[str] = field(default_factory=list)
    loaded_models: list[str] = field(default_factory=list)
    checked_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _registry_gpu_names() -> list[str]:
    if sys.platform != "win32":
        return []
    try:
        import winreg

        names: list[str] = []
        base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as key:
            index = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(key, index)
                    index += 1
                except OSError:
                    break
                if not sub_name.isdigit():
                    continue
                try:
                    with winreg.OpenKey(key, sub_name) as sub:
                        desc, _ = winreg.QueryValueEx(sub, "DriverDesc")
                        if desc and str(desc) not in names:
                            names.append(str(desc))
                except OSError:
                    continue
        return names
    except Exception:
        return []


def _cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            ) as key:
                value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if value:
                    return " ".join(str(value).split())
        except Exception:
            pass
    return platform.processor() or platform.machine() or "Unknown CPU"


def detect_hardware() -> HardwareInfo:
    gpus = _registry_gpu_names()
    note = ""
    lowered = " ".join(gpus).lower()
    if "intel" in lowered:
        note = (
            "Intel integrated graphics detected. Ollama acceleration needs a compatible oneAPI/SYCL "
            "backend, which is not guaranteed on Windows laptops; DeskBuddy therefore defaults to CPU-first."
        )
    elif "nvidia" in lowered:
        note = "NVIDIA GPU detected. CPU-first is the default; 'auto' lets Ollama use CUDA when available."
    elif "amd" in lowered or "radeon" in lowered:
        note = "AMD GPU detected. Acceleration depends on Ollama's ROCm/Vulkan support for this device."
    elif not gpus:
        note = "No GPU details detected; CPU-first inference is used."
    try:
        total_gb = psutil.virtual_memory().total / (1024 ** 3)
    except Exception:
        total_gb = 0.0
    return HardwareInfo(
        cpu_name=_cpu_name(),
        physical_cores=psutil.cpu_count(logical=False) or 1,
        logical_cores=psutil.cpu_count(logical=True) or 1,
        total_ram_gb=round(total_gb, 1),
        os_name=f"{platform.system()} {platform.release()}",
        gpu_names=gpus,
        backend_note=note,
    )


class ModelManager:
    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        db: Database | None = None,
        client: OllamaClient | None = None,
        executable_finder: Callable[[], str | None] | None = None,
        server_starter: Callable[[str, AppSettings], bool] | None = None,
    ):
        self.base_url = base_url
        self.db = db
        self._client = client or OllamaClient(base_url)
        self._client_base_url = base_url
        self._finder = executable_finder or find_ollama_executable
        self._starter = server_starter or self._start_server_process
        self._last_start_attempt = 0.0
        self._status_lock = threading.Lock()
        self._cached_status: ModelStatus | None = None
        self._cached_at = 0.0
        self._hardware: HardwareInfo | None = None
        # Ollama started by DeskBuddy (not a server the user already had running)
        # is stopped again on clean exit so no background process/model is orphaned.
        self._owned_server_process: subprocess.Popen[bytes] | None = None
        self._owned_lock = threading.Lock()

    # ------------------------------------------------------------------ discovery/lifecycle
    def hardware(self) -> HardwareInfo:
        if self._hardware is None:
            self._hardware = detect_hardware()
        return self._hardware

    def find_executable(self) -> str | None:
        try:
            found = self._finder()
            return str(found) if found else None
        except Exception:
            return None

    def client_for(self, settings: AppSettings) -> OllamaClient:
        if settings.ai.ollama_base_url.rstrip("/") != self._client_base_url.rstrip("/"):
            self._client = OllamaClient(settings.ai.ollama_base_url)
            self._client_base_url = settings.ai.ollama_base_url.rstrip("/")
            self._cached_status = None
        return self._client

    def set_client(self, client: OllamaClient) -> None:
        self._client = client
        self._client_base_url = client.base_url
        self._cached_status = None

    def start_server(self, settings: AppSettings) -> bool:
        exe = self.find_executable()
        if not exe:
            return False
        try:
            return bool(self._starter(exe, settings))
        except Exception:
            logger.exception("Could not start local Ollama server")
            return False

    def _start_server_process(self, executable: str, settings: AppSettings) -> bool:
        parsed = urlparse(settings.ai.ollama_base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 11434
        env = os.environ.copy()
        env["OLLAMA_HOST"] = f"{host}:{port}"
        env.setdefault("OLLAMA_NO_CLOUD", "1")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        with self._owned_lock:
            existing = self._owned_server_process
            if existing is None or existing.poll() is not None:
                logger.info("Starting local Ollama server via %s", executable)
                process = subprocess.Popen(
                    [executable, "serve"], env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=creationflags, close_fds=True,
                )
                self._owned_server_process = process
            else:
                logger.info("Waiting for the Ollama server started by DeskBuddy")
        client = self.client_for(settings)
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if client.is_server_available(timeout=0.8):
                logger.info("Local Ollama server is ready")
                return True
            time.sleep(0.4)
        logger.warning("The Ollama server started by DeskBuddy did not become ready in time; stopping it")
        self._stop_owned_server_process()
        return False

    def _stop_owned_server_process(self) -> None:
        """Terminate only an Ollama process tree that DeskBuddy itself started."""
        with self._owned_lock:
            process = self._owned_server_process
            self._owned_server_process = None
        if process is None:
            return
        try:
            if process.poll() is not None:
                return
        except Exception:
            pass
        pid = getattr(process, "pid", None)
        if sys.platform == "win32" and pid:
            # ``ollama serve`` starts a child llama-server; /T stops the whole tree.
            try:
                completed = subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=10,
                    check=False,
                )
                if completed.returncode == 0:
                    try:
                        process.wait(timeout=5)
                    except Exception:
                        pass
                    return
                try:
                    if process.poll() is not None:
                        return
                except Exception:
                    pass
                logger.debug("taskkill returned %s for owned Ollama process; falling back to terminate()", completed.returncode)
            except Exception:
                logger.debug("taskkill failed for owned Ollama process; falling back to terminate()", exc_info=True)
        try:
            process.terminate()
            process.wait(timeout=5)
        except Exception:
            logger.debug("Could not stop owned Ollama process", exc_info=True)

    def shutdown(self) -> None:
        """Stop any Ollama server/model process started by this ModelManager."""
        self._stop_owned_server_process()
        self._cached_status = None

    # ------------------------------------------------------------------ status
    def required_load_ram_mb(self, model: str) -> int:
        return int(spec_for_model(model).peak_ram_mb)

    def refresh_status(
        self,
        settings: AppSettings,
        *,
        auto_start_server: bool = False,
        use_cache_seconds: float = 0.0,
    ) -> ModelStatus:
        now = time.monotonic()
        with self._status_lock:
            if (
                use_cache_seconds > 0
                and self._cached_status is not None
                and now - self._cached_at < use_cache_seconds
            ):
                return self._cached_status
            status = self._build_status(settings, auto_start_server=auto_start_server)
            self._cached_status = status
            self._cached_at = now
            return status

    def cached_status(self) -> ModelStatus | None:
        return self._cached_status

    def _build_status(self, settings: AppSettings, *, auto_start_server: bool) -> ModelStatus:
        ai = settings.ai
        client = self.client_for(settings)
        effective = ai.effective_model()
        spec = spec_for_model(effective)
        hw = self.hardware()
        exe = self.find_executable()
        server_available = client.is_server_available(timeout=1.5)
        if not server_available and auto_start_server and ai.auto_start_ollama and exe and ai.enabled:
            if time.monotonic() - self._last_start_attempt > 20.0:
                self._last_start_attempt = time.monotonic()
                server_available = self.start_server(settings)
        try:
            free_ram_mb = psutil.virtual_memory().available / (1024 * 1024)
        except Exception:
            free_ram_mb = 0.0
        base = ModelStatus(
            ollama_installed=bool(exe) or server_available,
            ollama_path=exe,
            server_available=server_available,
            model_present=False,
            model_available=False,
            model_loaded=False,
            effective_model=effective,
            configured_model=ai.model,
            message="",
            free_ram_mb=round(free_ram_mb, 0),
            total_ram_gb=hw.total_ram_gb,
            download_gb=spec.download_gb,
            low_resource_mode=ai.low_resource_mode,
            checked_at=to_iso(now_local()),
            fits_ram=hw.total_ram_gb >= spec.min_total_ram_gb,
        )
        if not server_available:
            if exe:
                base.message = "Ollama is installed, but its local server isn't responding."
                base.hint = "Open Settings → AI & Model and click 'Start Ollama', or open the Ollama app from the Start menu."
            else:
                base.message = "Ollama isn't installed yet, so local AI analysis is unavailable."
                base.hint = "Install Ollama from https://ollama.com/download (no admin rights needed), then click 'Refresh status'."
            return base
        try:
            models = client.list_models(timeout=3.0)
        except OllamaError as exc:
            base.message = "Ollama's local server responded unexpectedly."
            base.hint = str(exc)
            return base
        names = [str(m.get("name") or m.get("model") or "") for m in models]
        base.models_installed = names
        present = any(OllamaClient._model_matches(name, effective) for name in names)
        base.model_present = present
        try:
            running = client.running_models(timeout=2.0)
            loaded_names = [str(m.get("name") or m.get("model") or "") for m in running]
            base.loaded_models = loaded_names
            base.model_loaded = any(OllamaClient._model_matches(name, effective) for name in loaded_names)
        except OllamaError:
            base.model_loaded = False

        if not present:
            if ai.low_resource_mode and ai.lightweight_model != ai.model:
                base.message = (
                    f"Low-resource mode needs {effective} ({spec.download_gb:.1f} GB), which isn't downloaded yet."
                )
            else:
                base.message = f"{effective} isn't downloaded yet ({spec.download_gb:.1f} GB). Nothing downloads without your approval."
            base.hint = "Open Settings → AI & Model and click 'Download model'."
            return base

        vision_ok: bool | None = None
        try:
            shown = client.show_model(effective, timeout=5.0)
            capabilities = shown.get("capabilities")
            if isinstance(capabilities, list):
                vision_ok = "vision" in [str(c).lower() for c in capabilities]
        except OllamaModelNotFoundError:
            base.message = f"{effective} could not be inspected. Try downloading it again."
            base.hint = "The model manifest may be incomplete."
            return base
        except OllamaError:
            vision_ok = None
        base.vision_supported = vision_ok
        if vision_ok is False:
            base.message = f"{effective} is installed but does not advertise vision support."
            base.hint = "Choose qwen3-vl:2b-instruct or another local vision-language model."
            return base
        if not base.fits_ram:
            base.message = (
                f"{effective} needs roughly {spec.peak_ram_mb / 1024:.1f} GB of free RAM, "
                f"but this PC has {hw.total_ram_gb:.1f} GB total."
            )
            base.hint = (
                "Use qwen3-vl:2b-instruct in Settings → AI & Model, or enable Low-resource mode. "
                "A larger model is never loaded silently."
            )
            return base

        base.model_available = True
        mode = "CPU" if ai.device == "cpu" else ai.device.upper()
        if base.model_loaded:
            base.message = f"Ready — {effective} is loaded in memory ({mode}-first)."
        else:
            base.message = f"Ready — {effective} is installed ({mode}-first) and will load when needed."
        if ai.low_resource_mode:
            base.hint = (
                "Low-resource mode is on: sequential inference, shorter prompt, smaller images, "
                f"and at most one analysis every {settings.effective_inference_interval()}s."
            )
        return base

    # ------------------------------------------------------------------ downloads
    def pull_model(
        self,
        model: str,
        *,
        approved: bool,
        settings: AppSettings,
        progress_callback: ProgressCallback | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ModelStatus:
        """Download a model only after explicit user approval (``approved=True``)."""
        if not approved:
            raise PermissionError(
                "Model downloads require explicit user approval. Nothing was downloaded."
            )
        model = (model or "").strip()
        if not MODEL_NAME_RE.match(model) or ".." in model or "//" in model:
            raise ValueError("Invalid model tag")
        client = self.client_for(settings)
        if not client.is_server_available(timeout=1.5):
            if not self.start_server(settings):
                raise OllamaUnavailableError(
                    "Ollama isn't running and couldn't be started. Install/open Ollama and try again."
                )
        if progress_callback:
            progress_callback({"status": "starting", "percent": 0.0, "total": 0, "completed": 0})
        logger.info("Starting user-approved model download: %s", model)
        try:
            client.pull_model(model, progress_callback=progress_callback, cancel_event=cancel_event)
        except OllamaCancelledError:
            logger.info("Model download cancelled by user: %s", model)
            raise
        except Exception:
            logger.exception("Model download failed: %s", model)
            raise
        if self.db:
            self.db.add_metric("model_download", 1, "count", context={"model": model})
        logger.info("Model download finished: %s", model)
        self._cached_status = None
        return self.refresh_status(settings)

    # ------------------------------------------------------------------ benchmarking
    def benchmark_model(
        self,
        model: str,
        image_path: str | Path,
        settings: AppSettings,
        *,
        unload_first: bool = True,
        keep_loaded: bool = True,
        timeout: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Measure real end-to-end inference plus resident memory for a local model.

        The request mirrors production analysis: the same system/user prompt, the same
        JSON-schema constrained decoding and the configured ``num_predict`` budget
        (override with ``max_tokens``).
        """
        image_file = Path(image_path)
        if not image_file.exists():
            raise FileNotFoundError(f"Benchmark image not found: {image_file}")
        client = self.client_for(settings)
        if not client.is_server_available(timeout=1.5) and not self.start_server(settings):
            raise OllamaUnavailableError("Ollama server is not available for benchmarking")
        was_loaded = client.is_model_loaded(model)
        if unload_first and was_loaded:
            client.unload_model(model)
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline and client.is_model_loaded(model):
                time.sleep(0.3)
        image_b64 = base64.b64encode(image_file.read_bytes()).decode("ascii")
        options = {
            "temperature": 0, "top_p": 0.9, "seed": 42,
            "num_ctx": int(settings.ai.num_ctx),
            "num_predict": int(max_tokens if max_tokens is not None else settings.ai.num_predict),
            "num_thread": int(settings.ai.cpu_threads),
        }
        if settings.ai.device == "cpu":
            options["num_gpu"] = 0
        baseline_rss = ollama_rss_mb()
        available_before = psutil.virtual_memory().available / (1024 * 1024)
        samples: list[float] = []
        stop_sampling = threading.Event()

        def sampler() -> None:
            while not stop_sampling.is_set():
                samples.append(ollama_rss_mb())
                stop_sampling.wait(0.2)

        thread = threading.Thread(target=sampler, name="BenchmarkMemorySampler", daemon=True)
        thread.start()
        started = time.perf_counter()
        try:
            response = client.chat(
                model,
                analysis_prompts.build_analysis_prompt(False),
                images_b64=[image_b64],
                system=analysis_prompts.SYSTEM_PROMPT,
                keep_alive=settings.ai.keep_alive if keep_loaded else 0,
                options=options,
                format_schema=analysis_prompts.ANALYSIS_JSON_SCHEMA,
                think=False,
                timeout=timeout or settings.ai.request_timeout_seconds,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
        finally:
            stop_sampling.set()
            thread.join(timeout=2.0)
        peak_rss = max(samples + [baseline_rss])
        available_after = psutil.virtual_memory().available / (1024 * 1024)
        eval_tok_s = (
            response.eval_count / (response.eval_duration_ms / 1000.0)
            if response.eval_count > 0 and response.eval_duration_ms > 0 else 0.0
        )
        valid_json = False
        parsed: dict[str, Any] = {}
        try:
            from app.ai.response_validator import extract_json_object

            parsed = extract_json_object(response.content)
            valid_json = True
        except Exception:
            parsed = {}
        result: dict[str, Any] = {
            "model": model,
            "image": str(image_file),
            "elapsed_ms": round(elapsed_ms, 1),
            "total_duration_ms": round(response.total_duration_ms, 1),
            "load_duration_ms": round(response.load_duration_ms, 1),
            "prompt_eval_count": response.prompt_eval_count,
            "eval_count": response.eval_count,
            "eval_tokens_per_s": round(eval_tok_s, 2),
            "baseline_ollama_rss_mb": round(baseline_rss, 1),
            "peak_ollama_rss_mb": round(peak_rss, 1),
            "rss_delta_mb": round(max(0.0, peak_rss - baseline_rss), 1),
            "available_ram_before_mb": round(available_before, 1),
            "available_ram_after_mb": round(available_after, 1),
            "valid_json": valid_json,
            "fields": {
                key: parsed.get(key)
                for key in ("application", "website", "activity_category", "task_description",
                            "activity_classification", "confidence", "sensitive_content_detected")
            } if valid_json else {},
            "raw_excerpt": response.content[:600],
            "was_loaded_before": was_loaded,
            "device": settings.ai.device,
            "threads": options["num_thread"],
            "num_predict": options["num_predict"],
            "prompt": "screenshot_analysis",
            "format": "json-schema",
            "measured_at": to_iso(now_local()),
        }
        if self.db and valid_json:
            ctx = {"model": model, "threads": options["num_thread"]}
            self.db.add_metric("benchmark_elapsed_ms", result["elapsed_ms"], "ms", context=ctx)
            self.db.add_metric("benchmark_load_ms", result["load_duration_ms"], "ms", context=ctx)
            self.db.add_metric("benchmark_eval_tokens_per_s", result["eval_tokens_per_s"], "tok/s", context=ctx)
            self.db.add_metric("benchmark_peak_ollama_rss_mb", result["peak_ollama_rss_mb"], "MB", context=ctx)
        if not keep_loaded:
            try:
                client.unload_model(model)
            except OllamaError:
                pass
        self._cached_status = None
        return result


def find_ollama_executable() -> str | None:
    """Locate the Ollama CLI/runtime without requiring administrator privileges."""
    found = shutil.which("ollama")
    if found:
        return found
    candidates: list[Path] = []
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        if local:
            candidates += [
                Path(local) / "Programs" / "Ollama" / "ollama.exe",
                Path(local) / "Ollama" / "ollama.exe",
            ]
        candidates.append(Path(program_files) / "Ollama" / "ollama.exe")
    else:
        candidates += [Path("/usr/local/bin/ollama"), Path("/usr/bin/ollama")]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


def generate_benchmark_image(path: str | Path) -> Path:
    """Create a synthetic IDE screenshot for model benchmarking (no user data)."""
    from PIL import Image, ImageDraw

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    width, height = 1280, 800
    image = Image.new("RGB", (width, height), (13, 17, 28))
    draw = ImageDraw.Draw(image)
    # Sidebar, editor, terminal and status bar to resemble a real development session.
    draw.rectangle([0, 0, 56, height], fill=(17, 24, 39))
    draw.rectangle([56, 0, 300, height], fill=(21, 28, 44))
    draw.rectangle([300, 36, width, 590], fill=(11, 15, 25))
    draw.rectangle([300, 590, width, 760], fill=(15, 23, 42))
    draw.rectangle([0, 760, width, height], fill=(45, 212, 191))
    draw.rectangle([300, 0, width, 36], fill=(24, 33, 52))
    draw.text((76, 16), "EXPLORER", fill=(148, 163, 184))
    for i, name in enumerate(["src", "  analysis.py", "  scheduler.py", "  report.py", "tests", "  test_ai.py"]):
        draw.text((76, 60 + i * 28), name, fill=(203, 213, 225))
    draw.text((330, 10), "analysis.py — deskbuddy — Visual Studio Code", fill=(226, 232, 240))
    lines = [
        ("1", "from pathlib import Path"),
        ("2", "import json"),
        ("3", ""),
        ("4", "def analyse_screenshot(image_path: Path) -> dict:"),
        ("5", '    """Run the local vision model and validate its JSON response."""'),
        ("6", "    payload = client.chat(model=MODEL, image=image_path)"),
        ("7", "    result = validate_analysis(payload)"),
        ("8", "    return result.model_dump()"),
        ("9", ""),
        ("10", "def rebuild_sessions(day: str) -> list[Session]:"),
        ("11", '    """Group related screenshots into activity sessions."""'),
        ("12", "    observations = repo.observations_for(day)"),
        ("13", "    return group_sessions(observations)"),
    ]
    for index, (number, code) in enumerate(lines):
        y = 60 + index * 30
        draw.text((322, y), number, fill=(100, 116, 139))
        color = (147, 197, 253) if code.strip().startswith(("def ", "from ", "import ")) else (226, 232, 240)
        if '"""' in code:
            color = (134, 239, 172)
        draw.text((364, y), code, fill=color)
    draw.text((322, 600), "TERMINAL", fill=(148, 163, 184))
    draw.text((322, 632), "$ pytest tests/test_ai.py -q", fill=(226, 232, 240))
    draw.text((322, 664), "12 passed in 1.84s", fill=(134, 239, 172))
    draw.text((322, 700), "$ git status --short", fill=(226, 232, 240))
    draw.text((322, 730), " M app/ai/screenshot_analyzer.py", fill=(253, 224, 71))
    draw.text((16, 774), "main  Python 3.12  UTF-8  Ln 7, Col 24", fill=(8, 51, 68))
    image.save(target, format="JPEG", quality=80)
    return target
