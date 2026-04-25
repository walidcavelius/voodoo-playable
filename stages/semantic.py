"""Stage 2 — SemanticSpec: Gemini analyzes the video and emits a game-agnostic spec.

What the game IS, not how to build it. Native structured output via response_schema —
Gemini conforms or we retry. Flash first, Pro on persistent failure.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import List, Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, ValidationError

PROMPT_PATH = Path("prompts/v1/semantic.md")

# Models — Flash is the default; Pro is the heavy fallback.
MODEL_FAST = "gemini-3.1-pro-preview"
MODEL_HEAVY = "gemini-3.1-pro-preview"

# How long to wait for the Files API to mark the upload ACTIVE.
FILE_READY_TIMEOUT_S = 120
FILE_POLL_INTERVAL_S = 2


# --- schema (mirrors prompts/v1/semantic.md v2) ---


class Entity(BaseModel):
    name: str
    role: Literal[
        "player_unit", "enemy", "projectile", "resource",
        "obstacle", "ui", "background", "environment",
    ]
    appearance: str
    behavior: str
    spawn: str
    approx_count_visible: str


class Arena(BaseModel):
    layout: str
    camera: Literal[
        "static", "scrolling-vertical", "scrolling-horizontal",
        "follows-player", "zooms-on-action",
    ]
    regions: List[str]
    convergence: Literal[
        "player-static-enemy-approaches",
        "both-converge",
        "player-approaches-enemy-static",
        "none",
    ]


class PrimaryInput(BaseModel):
    verb: Literal[
        "throw", "drag-and-release", "tap", "hold", "swipe",
        "drag", "tilt", "flick", "slide", "pinch",
    ]
    what_player_directly_controls: str
    what_happens_on_release_or_tap: str
    literal_motion_description: str


class Interaction(BaseModel):
    trigger: str
    effect: str
    cost: str
    feedback: str


class AdSpecific(BaseModel):
    first_frame: str
    first_interaction_at_s: float
    tap_hint: str
    end_card: str


class Art(BaseModel):
    style: Literal[
        "cartoon", "pixel", "low-poly-3D", "vector", "painterly", "photoreal", "other"
    ]
    palette: str
    mood: Literal["comedic", "tense", "epic", "cozy", "chaotic"]
    scale_feel: str


class AudioInfo(BaseModel):
    music: str
    sfx_notes: List[str]


class SpecificMoment(BaseModel):
    t_s: float
    what: str
    why_it_matters: str


class SemanticSpec(BaseModel):
    title: str
    genre: Literal[
        "lane-defense", "runner", "shooter", "merge", "puzzle",
        "tower", "idle", "clicker", "rpg", "platformer", "other",
    ]
    elevator_pitch: str
    primary_input: PrimaryInput
    core_loop: str
    arena: Arena
    entities: List[Entity]
    interactions: List[Interaction]
    progression: str
    climax_moment: str
    win_condition: str
    lose_condition: str
    expected_win_time_s: int
    signature_details: List[str]
    ad_specific: AdSpecific
    art: Art
    audio: AudioInfo
    specific_moments: List[SpecificMoment]
    difficulty: Literal["easy", "medium", "hard"]


# --- pipeline ---


def _client() -> genai.Client:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    return genai.Client(api_key=key)


def _upload_and_wait(client: genai.Client, video: Path):
    """Upload to the Files API and poll until ACTIVE."""
    file = client.files.upload(file=str(video))
    deadline = time.time() + FILE_READY_TIMEOUT_S
    while file.state.name == "PROCESSING":
        if time.time() > deadline:
            raise TimeoutError(f"Gemini Files API still PROCESSING after {FILE_READY_TIMEOUT_S}s")
        time.sleep(FILE_POLL_INTERVAL_S)
        file = client.files.get(name=file.name)
    if file.state.name != "ACTIVE":
        raise RuntimeError(f"Gemini Files API state: {file.state.name}")
    return file


def _call(client: genai.Client, model: str, files: list, prompt: str) -> SemanticSpec:
    # Interleave label + file for each video so Gemini can cross-reference them
    contents: list = []
    for i, f in enumerate(files):
        contents.append(f"Video {i + 1} of {len(files)}:")
        contents.append(f)
    contents.append(prompt)

    response = client.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=SemanticSpec,
            temperature=0.3,
        ),
    )
    return SemanticSpec.model_validate_json(response.text)


def analyze(videos: Path | list[Path]) -> dict:
    """Analyze one or more normalized videos and return a SemanticSpec dict.

    Multiple videos of the same game are uploaded together so Gemini can
    cross-reference them for a more precise spec.
    Strategy: try Fast twice; if both fail validation, escalate to Heavy once.
    """
    if isinstance(videos, Path):
        videos = [videos]

    if not PROMPT_PATH.exists():
        raise FileNotFoundError(f"prompt missing: {PROMPT_PATH}")
    prompt = PROMPT_PATH.read_text()

    client = _client()
    files = [_upload_and_wait(client, v) for v in videos]

    last_err: Exception | None = None
    for attempt, model in enumerate([MODEL_FAST, MODEL_FAST, MODEL_HEAVY]):
        try:
            spec = _call(client, model, files, prompt)
            return spec.model_dump()
        except ValidationError as e:
            last_err = e
            continue
        except Exception as e:
            last_err = e
            if attempt == 2:
                break
            continue

    raise RuntimeError(f"semantic stage failed after retries: {last_err}")
