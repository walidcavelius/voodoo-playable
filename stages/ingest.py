"""Stage 1 — Ingest: normalize a local video file to ≤720p mp4 ≤ 60s, record orientation.

API-based ingestion (TikTok, YouTube, ad libraries) will be added later via a
separate `Source` interface that resolves to a local file before this stage runs.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Protocol

import ffmpeg

MAX_DURATION_S = 60
MAX_DIM = 1280


class Source(Protocol):
    """Resolves a video reference to a local file path. Local-files-only in v1."""

    def fetch(self) -> Path: ...


def _probe(path: Path) -> dict:
    """Return width, height, duration_s for the first video stream."""
    probe = ffmpeg.probe(str(path))
    streams = [s for s in probe["streams"] if s["codec_type"] == "video"]
    if not streams:
        raise ValueError(f"no video stream in {path}")
    v = streams[0]
    return {
        "width": int(v["width"]),
        "height": int(v["height"]),
        "duration_s": float(probe["format"]["duration"]),
    }


def normalize(video: Path, output_dir: Path) -> dict:
    """Re-encode to ≤MAX_DIM on the long edge, ≤MAX_DURATION_S, h264/aac mp4.

    Output goes to {output_dir}/normalized.mp4. Idempotent — overwrites.

    Returns:
        {"normalized_path": str, "orientation": "portrait"|"landscape",
         "duration_s": float, "width": int, "height": int}
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / "normalized.mp4"

    meta = _probe(video)
    w, h = meta["width"], meta["height"]
    orientation = "portrait" if h > w else "landscape"

    # Scale long edge to MAX_DIM, keep aspect, force even dims for x264.
    vf = (
        f"scale='if(gt(iw,ih),min({MAX_DIM},iw),-2)':"
        f"'if(gt(iw,ih),-2,min({MAX_DIM},ih))'"
    )

    try:
        (
            ffmpeg.input(str(video))
            .output(
                str(out_path),
                t=MAX_DURATION_S,
                vf=vf,
                vcodec="libx264",
                preset="medium",
                crf=23,
                acodec="aac",
                **{"b:a": "128k"},
            )
            .overwrite_output()
            .run(quiet=True, capture_stdout=True, capture_stderr=True)
        )
    except ffmpeg.Error as e:  # surface stderr — silent ffmpeg failures are murder
        raise RuntimeError(f"ffmpeg failed: {e.stderr.decode(errors='ignore')[-2000:]}") from e

    out_meta = _probe(out_path)
    return {
        "normalized_path": str(out_path),
        "orientation": orientation,
        "duration_s": out_meta["duration_s"],
        "width": out_meta["width"],
        "height": out_meta["height"],
        "source_width": w,
        "source_height": h,
        "source_duration_s": meta["duration_s"],
    }
