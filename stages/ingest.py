"""Stage 1 — Ingest: normalize a local video file to 720p mp4 ≤ 60s, record orientation.

API-based ingestion (TikTok, YouTube, ad libraries) will be added later via a
separate `Source` interface that resolves to a local file before this stage runs.
"""
from __future__ import annotations

from pathlib import Path
from typing import Protocol


class Source(Protocol):
    """Resolves a video reference to a local file path. Local-files-only in v1."""

    def fetch(self) -> Path: ...


def normalize(video: Path) -> dict:
    """Normalize the input video. Records orientation via ffprobe.

    Returns: {"normalized_path": str, "orientation": "portrait"|"landscape",
              "duration_s": float, "width": int, "height": int}
    """
    raise NotImplementedError("stages.ingest.normalize")
