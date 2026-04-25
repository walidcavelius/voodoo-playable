"""Stage 6 — Verify: Playwright loads the HTML, simulates taps, Claude vision critiques.

Up to 2 iterations. Hard timeout — fall back to the last working HTML on non-convergence.
"""
from __future__ import annotations

from pathlib import Path


def run(html_path: Path, semantic_spec: dict) -> dict:
    """Headless Playwright + Claude Sonnet vision critique against semantic_spec.

    Returns: {"status": "pass"|"fail"|"degraded", "iterations": int, "issues": [str, ...]}
    """
    raise NotImplementedError("stages.verify.run")
