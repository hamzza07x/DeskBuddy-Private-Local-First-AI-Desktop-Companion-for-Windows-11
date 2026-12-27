"""Perceptual-hash duplicate detection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.capture.image_processing import hamming_distance


@dataclass(slots=True)
class DuplicateMatch:
    original_id: int
    distance: int
    captured_at: str


class DuplicateDetector:
    """Finds a recently captured near-identical original frame."""

    def __init__(self, hamming_threshold: int = 4):
        self.threshold = int(hamming_threshold)

    def find(
        self, phash: str, recent_originals: list[dict[str, Any]]
    ) -> DuplicateMatch | None:
        best: DuplicateMatch | None = None
        for row in recent_originals:
            candidate = row.get("phash")
            if not candidate:
                continue
            distance = hamming_distance(phash, candidate)
            if distance <= self.threshold and (best is None or distance < best.distance):
                best = DuplicateMatch(
                    original_id=int(row["id"]),
                    distance=distance,
                    captured_at=str(row.get("captured_at", "")),
                )
        return best
