"""Stage 3 — TechnicalSpec: Claude turns SemanticSpec into a build plan.

Includes the `tunables` block (source of truth for CONFIG, slider UI, AI variant generator),
the portrait `layout` (genre→pattern lookup), and the entity→asset map.
"""
from __future__ import annotations

PROMPT_PATH = "prompts/v1/technical.md"


def derive(semantic_spec: dict) -> dict:
    """Call Claude Sonnet with semantic spec + Voodoo example playables (few-shot).

    Returns TechnicalSpec dict with: tunables, scenes, assetMap, layout.
    """
    raise NotImplementedError("stages.technical.derive")
