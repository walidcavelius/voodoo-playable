"""Stage 2 — SemanticSpec: Gemini analyzes the video and emits a game-agnostic spec.

What the game IS, not how to build it. JSON-schema enforced; max 2 retries.
"""
from __future__ import annotations

from pathlib import Path

PROMPT_PATH = Path("prompts/v1/semantic.md")


def analyze(video: Path) -> dict:
    """Call Gemini 2.5 Flash (Pro fallback on schema failure) and return SemanticSpec.

    Returns SemanticSpec dict per prompts/v1/semantic.md schema.
    """
    raise NotImplementedError("stages.semantic.analyze")
