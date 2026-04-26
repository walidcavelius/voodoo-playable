"""Stage 3 — TechnicalSpec: Claude turns SemanticSpec into a build plan.

Includes the `tunables` block (source of truth for CONFIG, slider UI, AI variant generator),
the portrait `layout` (genre→pattern lookup), and the entity→asset map.

Uses Anthropic's tool-based structured output: we declare a single tool whose input_schema
matches `TechnicalSpec`, force `tool_choice` to that tool, and read tool_use.input back.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Literal, Optional

import anthropic
from pydantic import BaseModel, ValidationError

PROMPT_PATH = Path("prompts/v1/technical.md")
MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 4096


# --- schema ---


class Tunable(BaseModel):
    default: float
    min: float
    max: float
    step: Optional[float] = None
    role: Literal["pacing", "feel", "difficulty", "cosmetic"]


class Layout(BaseModel):
    orientation: Literal["portrait"]
    logicalResolution: List[int]  # [width, height], expect [720, 1280]
    pattern: str


class Scene(BaseModel):
    name: str
    purpose: str
    transitionsTo: List[str]


class AssetSlot(BaseModel):
    entityName: str
    role: Literal["sprite", "background", "ui"]
    requiredFrames: int
    fallbackPriority: List[Literal["folder", "extracted", "scenario"]]


class TechnicalSpec(BaseModel):
    tunables: Dict[str, Tunable]
    layout: Layout
    scenes: List[Scene]
    assetMap: Dict[str, AssetSlot]


# --- pipeline ---


def _client() -> anthropic.Anthropic:
    """Pin base_url to api.anthropic.com.

    Bypasses any ANTHROPIC_BASE_URL override (e.g. Datadog's internal AI gateway)
    so the hackathon-credit key hits Anthropic directly.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    return anthropic.Anthropic(base_url="https://api.anthropic.com")


def _tool_schema() -> dict:
    """JSON Schema for the emit_technical_spec tool input.

    Anthropic's tool input_schema is JSON Schema; Pydantic gives us one for free.
    """
    return TechnicalSpec.model_json_schema()


def derive(semantic_spec: dict, grounding_hints: dict | None = None) -> dict:
    """Derive the TechnicalSpec from a SemanticSpec via Claude tool use.

    grounding_hints: optional spatial summary from grounding.load() — used to anchor
    assetMap positions and identify UI vs gameplay elements.

    Returns a TechnicalSpec dict. Raises on persistent validation failure.
    """
    if not PROMPT_PATH.exists():
        raise FileNotFoundError(f"prompt missing: {PROMPT_PATH}")
    prompt = PROMPT_PATH.read_text()

    client = _client()

    grounding_block = ""
    if grounding_hints and grounding_hints.get("summary_text"):
        grounding_block = (
            "\n\n## GROUNDING_HINTS\n"
            "Use the spatial data below (sparingly) to inform button/UI placement in assetMap "
            "and to name entities consistently with what was actually detected on screen.\n\n"
            + grounding_hints["summary_text"]
        )

    user_content = (
        "Here is the SemanticSpec. Emit the corresponding TechnicalSpec.\n\n"
        "```json\n"
        + json.dumps(semantic_spec, indent=2)
        + "\n```"
        + grounding_block
    )

    last_err: Exception | None = None
    for _ in range(2):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                system=prompt,
                tools=[
                    {
                        "name": "emit_technical_spec",
                        "description": "Emit the TechnicalSpec for this game.",
                        "input_schema": _tool_schema(),
                    }
                ],
                tool_choice={"type": "tool", "name": "emit_technical_spec"},
                messages=[{"role": "user", "content": user_content}],
            )
            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                last_err = RuntimeError("no tool_use block in response")
                continue
            spec = TechnicalSpec.model_validate(tool_uses[0].input)
            return spec.model_dump()
        except ValidationError as e:
            last_err = e
            continue
        except Exception as e:  # API error, etc. — retry once
            last_err = e
            continue

    raise RuntimeError(f"technical stage failed after retries: {last_err}")
