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
MODEL_FAST = "gemini-2.5-flash"
MODEL_HEAVY = "gemini-2.5-pro"

# How long to wait for the Files API to mark the upload ACTIVE.
FILE_READY_TIMEOUT_S = 120
FILE_POLL_INTERVAL_S = 2


# --- schema (mirrors prompts/v1/semantic.md) ---


class Entity(BaseModel):
    name: str
    role: Literal[
        "player_unit", "enemy", "projectile", "resource", "obstacle", "ui", "background"
    ]
    behavior: str
    visualDescription: str


class Art(BaseModel):
    style: str
    palette: str
    mood: str


class AudioInfo(BaseModel):
    music: str
    sfxNotes: List[str]


class SemanticSpec(BaseModel):
    genre: Literal[
        "lane-defense", "runner", "shooter", "merge", "puzzle", "tower", "idle", "other"
    ]
    playerEntity: str
    controls: str
    winCondition: str
    loseCondition: str
    coreLoop: str
    entities: List[Entity]
    pacing: str
    art: Art
    audio: AudioInfo
    estimatedDifficulty: Literal["easy", "medium", "hard"]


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


def _call(client: genai.Client, model: str, file, prompt: str) -> SemanticSpec:
    response = client.models.generate_content(
        model=model,
        contents=[file, prompt],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=SemanticSpec,
            temperature=0.3,
        ),
    )
    return SemanticSpec.model_validate_json(response.text)


def analyze(video: Path) -> dict:
    """Analyze the normalized video and return a SemanticSpec dict.

    Strategy: try Flash twice; if both fail validation, escalate to Pro once.
    """
    if not PROMPT_PATH.exists():
        raise FileNotFoundError(f"prompt missing: {PROMPT_PATH}")
    prompt = PROMPT_PATH.read_text()

    client = _client()
    file = _upload_and_wait(client, video)

    last_err: Exception | None = None
    for attempt, model in enumerate([MODEL_FAST, MODEL_FAST, MODEL_HEAVY]):
        try:
            spec = _call(client, model, file, prompt)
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
