"""Minimal local-only Ollama REST client.

Only loopback URLs are accepted: screenshot data is sent to ``/api/chat`` on the
same machine and never to a remote host. Covers tags/ps/show, chat with images,
streaming model pulls with progress, and model unload.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class OllamaError(RuntimeError):
    pass


class OllamaUnavailableError(OllamaError):
    pass


class OllamaModelNotFoundError(OllamaError):
    pass


class OllamaTimeoutError(OllamaError):
    pass


class OllamaCancelledError(OllamaError):
    pass


@dataclass(slots=True)
class OllamaChatResponse:
    content: str
    model: str = ""
    total_duration_ms: float = 0.0
    load_duration_ms: float = 0.0
    prompt_eval_count: int = 0
    eval_count: int = 0
    eval_duration_ms: float = 0.0
    done_reason: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def _ns_to_ms(value: Any) -> float:
    try:
        return float(value) / 1_000_000.0
    except (TypeError, ValueError):
        return 0.0


def _validate_loopback(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").lower() not in LOOPBACK_HOSTS:
        raise ValueError("Ollama base URL must be a local loopback address (127.0.0.1/localhost/::1)")
    return cleaned


class OllamaClient:
    def __init__(self, base_url: str = "http://127.0.0.1:11434", *, session: Any | None = None):
        self.base_url = _validate_loopback(base_url)
        self._local = threading.local()
        self._injected_session = session is not None
        self._session = session if session is not None else requests.Session()
        if session is not None:
            self._local.session = session

    def _session_for_thread(self) -> Any:
        # requests.Session is not guaranteed thread-safe; each worker thread gets its own
        # unless a caller injected a session/transport explicitly.
        if self._injected_session:
            return self._session
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
        return session

    def set_session(self, session: Any) -> None:
        """Inject a session/transport (used by tests and custom adapters)."""
        self._session = session
        self._local.session = session
        self._injected_session = True

    # ------------------------------------------------------------------ health & discovery
    def is_server_available(self, timeout: float = 1.5) -> bool:
        try:
            response = self._get("/api/tags", timeout=timeout)
            return response.status_code == 200
        except Exception:
            return False

    def _get(self, path: str, timeout: Any = 5) -> Any:
        try:
            return self._session_for_thread().get(self.base_url + path, timeout=timeout)
        except requests.Timeout as exc:
            raise OllamaTimeoutError("Local Ollama server timed out") from exc
        except requests.RequestException as exc:
            raise OllamaUnavailableError("Local Ollama server is not reachable") from exc

    def _post(self, path: str, payload: dict[str, Any], timeout: Any = 30, **kwargs: Any) -> Any:
        try:
            return self._session_for_thread().post(self.base_url + path, json=payload, timeout=timeout, **kwargs)
        except requests.Timeout as exc:
            raise OllamaTimeoutError("Local Ollama server timed out") from exc
        except requests.RequestException as exc:
            raise OllamaUnavailableError("Local Ollama server is not reachable") from exc

    @staticmethod
    def _error_text(response: Any) -> str:
        try:
            data = response.json()
            if isinstance(data, dict) and data.get("error"):
                return str(data["error"])[:300]
        except Exception:
            pass
        return f"HTTP {getattr(response, 'status_code', '?')}"

    def list_models(self, timeout: float = 3.0) -> list[dict[str, Any]]:
        try:
            response = self._get("/api/tags", timeout=timeout)
        except OllamaError:
            raise
        if response.status_code != 200:
            raise OllamaError(f"Could not list local models: {self._error_text(response)}")
        data = response.json()
        models = data.get("models", []) if isinstance(data, dict) else []
        return [m for m in models if isinstance(m, dict)]

    @staticmethod
    def _model_matches(name: str, requested: str) -> bool:
        left = (name or "").strip().lower()
        right = (requested or "").strip().lower()
        if not left or not right:
            return False
        if left == right:
            return True
        if ":" not in right and left == f"{right}:latest":
            return True
        if ":" not in left and f"{left}:latest" == right:
            return True
        return False

    def find_model(self, requested: str, timeout: float = 3.0) -> dict[str, Any] | None:
        for model in self.list_models(timeout=timeout):
            name = str(model.get("name") or model.get("model") or "")
            if self._model_matches(name, requested):
                return model
        return None

    def show_model(self, model: str, timeout: float = 5.0) -> dict[str, Any]:
        response = self._post("/api/show", {"model": model}, timeout=timeout)
        if response.status_code != 200:
            text = self._error_text(response)
            if response.status_code == 404:
                raise OllamaModelNotFoundError(text)
            raise OllamaError(f"Could not inspect model '{model}': {text}")
        data = response.json()
        return data if isinstance(data, dict) else {}

    def running_models(self, timeout: float = 3.0) -> list[dict[str, Any]]:
        response = self._get("/api/ps", timeout=timeout)
        if response.status_code != 200:
            raise OllamaError(f"Could not query loaded models: {self._error_text(response)}")
        data = response.json()
        models = data.get("models", []) if isinstance(data, dict) else []
        return [m for m in models if isinstance(m, dict)]

    def is_model_loaded(self, model: str, timeout: float = 3.0) -> bool:
        try:
            for item in self.running_models(timeout=timeout):
                if self._model_matches(str(item.get("name") or item.get("model") or ""), model):
                    return True
        except OllamaError:
            return False
        return False

    def unload_model(self, model: str, timeout: float = 10.0) -> None:
        response = self._post(
            "/api/generate", {"model": model, "prompt": "", "keep_alive": 0, "stream": False}, timeout=timeout
        )
        if response.status_code not in (200, 404):
            raise OllamaError(f"Could not unload model '{model}': {self._error_text(response)}")

    # ------------------------------------------------------------------ chat
    def chat(
        self,
        model: str,
        prompt: str,
        *,
        images_b64: list[str] | None = None,
        system: str | None = None,
        keep_alive: str | int = "15m",
        options: dict[str, Any] | None = None,
        format_schema: dict[str, Any] | str | None = None,
        think: bool = False,
        timeout: float | tuple[float, float] = 300.0,
    ) -> OllamaChatResponse:
        messages: list[dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        user_message: dict[str, Any] = {"role": "user", "content": prompt}
        if images_b64:
            user_message["images"] = list(images_b64)
        messages.append(user_message)

        def build_payload(fmt: Any) -> dict[str, Any]:
            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": False,
                "keep_alive": keep_alive,
                "options": dict(options or {}),
            }
            if fmt:
                payload["format"] = fmt
            if think is not None:
                payload["think"] = bool(think)
            return payload

        response = self._post("/api/chat", build_payload(format_schema), timeout=timeout)
        if response.status_code == 400 and isinstance(format_schema, dict):
            # Older Ollama builds accept "json" but not a full JSON schema. Retry once safely.
            logger.warning("Ollama rejected JSON-schema format; retrying with format='json'")
            response = self._post("/api/chat", build_payload("json"), timeout=timeout)
        if response.status_code != 200:
            text = self._error_text(response)
            if response.status_code == 404:
                raise OllamaModelNotFoundError(f"Model '{model}' is not available locally ({text})")
            raise OllamaError(f"Local analysis request failed: {text}")
        try:
            data = response.json()
        except ValueError as exc:
            raise OllamaError("Local Ollama server returned an unreadable response") from exc
        if isinstance(data, dict) and data.get("error"):
            text = str(data["error"])
            if "not found" in text.lower():
                raise OllamaModelNotFoundError(text)
            raise OllamaError(f"Local analysis failed: {text[:300]}")
        message = data.get("message") if isinstance(data, dict) else None
        content = ""
        if isinstance(message, dict):
            content = str(message.get("content") or "")
        if not content and isinstance(data, dict):
            content = str(data.get("response") or "")
        return OllamaChatResponse(
            content=content,
            model=str(data.get("model") or model) if isinstance(data, dict) else model,
            total_duration_ms=_ns_to_ms(data.get("total_duration")) if isinstance(data, dict) else 0.0,
            load_duration_ms=_ns_to_ms(data.get("load_duration")) if isinstance(data, dict) else 0.0,
            prompt_eval_count=int(data.get("prompt_eval_count") or 0) if isinstance(data, dict) else 0,
            eval_count=int(data.get("eval_count") or 0) if isinstance(data, dict) else 0,
            eval_duration_ms=_ns_to_ms(data.get("eval_duration")) if isinstance(data, dict) else 0.0,
            done_reason=str(data.get("done_reason") or "") if isinstance(data, dict) else "",
            raw=data if isinstance(data, dict) else {},
        )

    # ------------------------------------------------------------------ model download
    def pull_model(
        self,
        model: str,
        *,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        """Download a model via Ollama's local /api/pull, reporting progress.

        Callers must obtain explicit user approval before invoking this method.
        """
        payload = {"model": model, "stream": True}
        response = self._post("/api/pull", payload, timeout=(5, 60), stream=True)
        try:
            if response.status_code != 200:
                raise OllamaError(f"Could not download model '{model}': {self._error_text(response)}")
            last: dict[str, Any] = {}
            for line in response.iter_lines(decode_unicode=True):
                if cancel_event is not None and cancel_event.is_set():
                    raise OllamaCancelledError("Model download cancelled")
                if not line:
                    continue
                if isinstance(line, bytes):
                    line = line.decode("utf-8", errors="replace")
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("error"):
                    raise OllamaError(f"Model download failed: {str(event['error'])[:300]}")
                last = event
                if progress_callback:
                    progress_callback(self._normalise_pull_event(event))
            if progress_callback:
                done = dict(last) if last else {}
                done["status"] = "success"
                # The stream ended without error, so the download is complete even if the
                # last event carried no byte counters (e.g. {"status": "success"}).
                done["total"] = max(int(done.get("total") or 0), 1)
                done["completed"] = done["total"]
                progress_callback(self._normalise_pull_event(done))
        finally:
            try:
                response.close()
            except Exception:
                pass

    @staticmethod
    def _normalise_pull_event(event: dict[str, Any]) -> dict[str, Any]:
        total = int(event.get("total") or 0)
        completed = int(event.get("completed") or 0)
        percent = round((completed / total) * 100.0, 1) if total > 0 else 0.0
        return {
            "status": str(event.get("status") or ""),
            "digest": str(event.get("digest") or ""),
            "total": total,
            "completed": completed,
            "percent": min(100.0, max(0.0, percent)),
        }

    @staticmethod
    def encode_image_bytes(data: bytes) -> str:
        return base64.b64encode(data).decode("ascii")

    def close(self) -> None:
        try:
            if not self._injected_session:
                self._session.close()
        except Exception:
            pass
