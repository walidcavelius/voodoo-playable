"""Stage 5 — Codegen: Claude Code emits the single self-contained HTML file.

One Opus session. Few-shot context: Voodoo example playables verbatim, TechnicalSpec,
asset+audio manifests, plus the SKILL.md library (physics, juice, applovin, portrait,
narrative). Discipline rule baked into the prompt: all tunables come from CONFIG.
"""
from __future__ import annotations

from pathlib import Path

PROMPT_PATH = Path("prompts/v1/codegen.md")
SKILLS_DIR = Path("skills")
EXAMPLES_DIR = Path("examples")


def generate(
    *,
    semantic_spec: dict,
    technical_spec: dict,
    asset_manifest: dict,
    audio_manifest: dict,
) -> str:
    """Generate the complete HTML string for the playable.

    All assets/audio inlined as base64. Returns the HTML source.
    """
    raise NotImplementedError("stages.codegen.generate")
