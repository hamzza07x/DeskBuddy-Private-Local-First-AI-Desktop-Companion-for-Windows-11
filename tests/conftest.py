"""Shared pytest fixtures for DeskBuddy's test-suite.

All tests run fully offline. The only tests that talk to a real Ollama server
live in ``test_live_ai.py`` and are skipped unless ``DESKBUDDY_LIVE_AI=1``.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.application import DeskBuddyApplication  # noqa: E402
from app.core.configuration import AppSettings  # noqa: E402
from app.core.credentials import MemoryCredentialStore  # noqa: E402
from app.core.paths import RuntimePaths  # noqa: E402
from app.database.database import Database  # noqa: E402
from app.database.models import ScreenshotInsert  # noqa: E402


@pytest.fixture
def paths(tmp_path: Path) -> RuntimePaths:
    return RuntimePaths.create(tmp_path / "home")


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "deskbuddy-test.db")
    yield database
    database.close()


@pytest.fixture
def app_service(paths: RuntimePaths) -> DeskBuddyApplication:
    service = DeskBuddyApplication(
        paths, start_services=False, credentials=MemoryCredentialStore()
    )
    yield service
    service.shutdown()


@pytest.fixture
def enabled_app(app_service: DeskBuddyApplication) -> DeskBuddyApplication:
    """App with onboarding complete and monitoring enabled (no background threads)."""
    settings = app_service.current_settings()
    settings.onboarding_complete = True
    settings.monitoring_enabled = True
    app_service.settings = app_service.config_manager.save(settings)
    app_service.privacy.reload(app_service.settings)
    return app_service


def make_analysis(
    *,
    application: str = "Visual Studio Code",
    website: str = "",
    category: str = "Programming",
    description: str = "Editing Python source code.",
    classification: str = "productive",
    confidence: float = 0.86,
    sensitive: bool = False,
) -> dict[str, Any]:
    return {
        "timestamp": "",
        "application": application,
        "website": website,
        "activity_category": category,
        "task_description": description,
        "activity_classification": classification,
        "confidence": confidence,
        "visible_evidence": ["code editor with a Python file open"],
        "possible_task": "",
        "observations": [],
        "recommendations": [],
        "sensitive_content_detected": sensitive,
    }


def insert_analyzed(
    db: Database,
    captured_at: datetime,
    *,
    active_app: str = "Visual Studio Code",
    process_name: str = "Code.exe",
    window_title: str = "main.py",
    analysis: dict[str, Any] | None = None,
    file_path: str | None = None,
    model: str = "qwen3-vl:2b-instruct",
) -> int:
    """Insert a screenshot row plus its analysis and mark it analyzed."""
    stamp = captured_at.replace(microsecond=0).isoformat()
    sid = db.insert_screenshot(
        ScreenshotInsert(
            captured_at=stamp,
            file_path=file_path,
            active_app=active_app,
            process_name=process_name,
            window_title=window_title,
            status="pending",
            queued_at=stamp,
        )
    )
    payload = make_analysis() if analysis is None else dict(analysis)
    payload.setdefault("timestamp", stamp)
    db.save_analysis(sid, payload, model=model, inference_ms=1200.0, raw_model="{}")
    db.update_screenshot(sid, status="analyzed", analyzed_at=stamp, inference_ms=1200.0, model=model)
    return sid


def insert_duplicate(db: Database, captured_at: datetime, original_id: int, *, active_app: str = "Visual Studio Code") -> int:
    stamp = captured_at.replace(microsecond=0).isoformat()
    return db.insert_screenshot(
        ScreenshotInsert(
            captured_at=stamp,
            file_path=None,
            active_app=active_app,
            process_name="Code.exe",
            window_title="main.py",
            duplicate_of=original_id,
            status="duplicate",
            status_reason=f"Near-identical to screenshot #{original_id}",
        )
    )


class FakeOllamaClient:
    """Scripted stand-in for OllamaClient used by analyzer tests."""

    def __init__(self, replies: list[Any] | None = None):
        self.replies = list(replies or [])
        self.calls: list[dict[str, Any]] = []

    @staticmethod
    def encode_image_bytes(data: bytes) -> str:
        import base64

        return base64.b64encode(data).decode("ascii")

    def chat(self, model: str, prompt: str, **kwargs: Any):
        from app.ai.ollama_client import OllamaChatResponse

        self.calls.append({"model": model, "prompt": prompt, **kwargs})
        if not self.replies:
            raise AssertionError("FakeOllamaClient has no scripted reply left")
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, dict):
            return OllamaChatResponse(
                content=json.dumps(reply),
                model=model,
                total_duration_ms=1500.0,
                load_duration_ms=100.0,
                prompt_eval_count=900,
                eval_count=120,
                eval_duration_ms=1200.0,
            )
        return OllamaChatResponse(
            content=str(reply), model=model, total_duration_ms=1500.0,
            prompt_eval_count=900, eval_count=120, eval_duration_ms=1200.0,
        )


class FakeModelManager:
    """Model manager double: reports the model as available and serves a fake client."""

    def __init__(self, client: FakeOllamaClient | None = None, *, available: bool = True):
        self.client = client or FakeOllamaClient()
        self.available = available
        self.status_calls = 0

    def client_for(self, settings: AppSettings):
        return self.client

    def refresh_status(self, settings: AppSettings, **kwargs: Any):
        from app.ai.model_manager import ModelStatus

        self.status_calls += 1
        model = settings.ai.effective_model()
        return ModelStatus(
            ollama_installed=True,
            ollama_path="C:/fake/ollama.exe",
            server_available=self.available,
            model_present=self.available,
            model_available=self.available,
            model_loaded=self.available,
            effective_model=model,
            configured_model=model,
            message="Ready" if self.available else "Local AI is not available",
            hint="" if self.available else "Start Ollama",
        )

    def required_load_ram_mb(self, model: str) -> int:
        return 2500


@pytest.fixture
def fake_ollama():
    return FakeOllamaClient


@pytest.fixture
def fake_model_manager():
    return FakeModelManager


def make_screenshot_file(paths: RuntimePaths, day: datetime, name: str = "screenshot_090000.jpg", color=(40, 110, 160)) -> tuple[Path, str]:
    """Write a small real JPEG under the screenshots tree and return (abs_path, relative)."""
    from PIL import Image, ImageDraw

    day_dir = paths.screenshots_dir / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
    day_dir.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (640, 400), color)
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 600, 120), fill=(245, 245, 245))
    draw.rectangle((40, 150, 300, 360), fill=(25, 30, 45))
    for i in range(8):
        draw.line((60, 170 + i * 22, 280, 170 + i * 22), fill=(120, 200, 180), width=3)
    file_path = day_dir / name
    image.save(file_path, "JPEG", quality=85)
    return file_path, paths.relative_screenshot_path(file_path)
