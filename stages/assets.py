"""Stage 4 — Asset pipeline: provided folder → sprite extraction → Scenario fallback.

Per-entity fallback chain. Backgrounds: Scenario portrait gen → tile vertically → crop slice.
Enforces the 5 MB budget at the end via a deterministic priority drop order.
"""
from __future__ import annotations

from pathlib import Path

ASSET_BUDGET_BYTES = int(4.5 * 1024 * 1024)


def build(semantic_spec: dict, technical_spec: dict, normalized_video: Path) -> dict:
    """Resolve every entity in technical_spec.assetMap to a sprite, with fallbacks.

    Returns: {
        "entities": {"knight": {"png_b64": "...", "w": int, "h": int, "source": "folder"|"extracted"|"scenario"}, ...},
        "background": {"png_b64": "...", "source": "scenario"|"tile"|"crop"},
        "total_bytes": int,
        "budget_drops": [str, ...],   # what we dropped to fit 5MB
    }
    """
    raise NotImplementedError("stages.assets.build")
