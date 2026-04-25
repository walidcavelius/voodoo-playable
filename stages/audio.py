"""Stage 4b — Audio extraction: ffmpeg silence-split + dedup → SFX clips.

Output clips are inlined as base64 OGG at low bitrate. SFX naming hints come from
SemanticSpec.audio.sfxNotes; matching is best-effort (Claude assigns at codegen).
"""
from __future__ import annotations

from pathlib import Path


def extract(normalized_video: Path, semantic_spec: dict) -> dict:
    """Split audio on silence, dedup near-duplicates, encode each as base64 OGG.

    Returns: {"clips": [{"name": "tap"|"hit"|"win"|..., "ogg_b64": "...", "duration_s": float}, ...]}
    """
    raise NotImplementedError("stages.audio.extract")
