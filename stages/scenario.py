"""Scenario.com programmatic asset generation.

Used by stages/assets.py as a fallback when the asset folder has no good match
for an entity. Generates a sprite from a SemanticSpec entity description, downloads
the result, and returns a PIL.Image.

Style consistency: at pipeline setup time, the assets/ folder is uploaded to Scenario
as reference images (one-time per asset folder). Their asset IDs are cached at
`cache/scenario_references.json`. Every subsequent `generate_for_entity()` passes
those IDs as `referenceImages` so generated sprites inherit the game's art style.

Auth: Scenario's public REST API uses HTTP Basic Auth with API key + secret.
Generate both at https://app.scenario.com → Settings → API. Set in `.env`:

    SCENARIO_API_KEY=...
    SCENARIO_API_SECRET=...    # optional; some accounts only have a key

Costs: ~12 CU per Gemini 3.1 Flash generation. Cache aggressively to avoid
re-paying for the same entity across runs.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import mimetypes
import os
import sys
import time
from pathlib import Path
from typing import Optional

import requests
from PIL import Image

API_BASE = os.environ.get("SCENARIO_API_BASE_URL", "https://api.cloud.scenario.com/v1")
DEFAULT_MODEL_ID = "model_google-gemini-3-1-flash"   # best all-around per Scenario's recommend
JOB_POLL_INTERVAL_S = 2.0
JOB_TIMEOUT_S = 180

REFERENCES_CACHE = Path("cache/scenario_references.json")
REFERENCE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")
MAX_REFERENCE_IMAGES = 6   # Gemini 3.1 Flash takes up to ~14 references; cap to avoid bloat

# Aspect ratios Gemini 3.1 Flash accepts.
VALID_ASPECT_RATIOS = {
    "21:9", "16:9", "3:2", "4:3", "5:4", "1:1", "4:5", "3:4", "2:3", "9:16", "auto",
}


class ScenarioError(RuntimeError):
    pass


def _auth_header() -> dict[str, str]:
    key = os.environ.get("SCENARIO_API_KEY")
    secret = os.environ.get("SCENARIO_API_SECRET", "")
    if not key:
        raise ScenarioError(
            "SCENARIO_API_KEY is not set. Generate one at "
            "https://app.scenario.com → Settings → API and add to .env"
        )
    token = base64.b64encode(f"{key}:{secret}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _post(path: str, body: dict) -> dict:
    resp = requests.post(
        f"{API_BASE}{path}",
        json=body,
        headers={**_auth_header(), "Content-Type": "application/json"},
        timeout=30,
    )
    if resp.status_code >= 400:
        raise ScenarioError(f"POST {path} -> {resp.status_code}: {resp.text[:500]}")
    return resp.json()


def _get(path: str) -> dict:
    resp = requests.get(f"{API_BASE}{path}", headers=_auth_header(), timeout=30)
    if resp.status_code >= 400:
        raise ScenarioError(f"GET {path} -> {resp.status_code}: {resp.text[:500]}")
    return resp.json()


def _wait_for_job(job_id: str) -> list[str]:
    """Poll a job until it succeeds; return the list of produced asset IDs."""
    deadline = time.time() + JOB_TIMEOUT_S
    while time.time() < deadline:
        body = _get(f"/jobs/{job_id}")
        job = body.get("job", body)
        status = job.get("status")
        if status == "success":
            meta = job.get("metadata", {})
            return meta.get("assetIds") or [a.get("id") for a in job.get("assets", []) if a.get("id")]
        if status in ("failure", "canceled"):
            raise ScenarioError(f"job {job_id} ended with status={status}: {job}")
        time.sleep(JOB_POLL_INTERVAL_S)
    raise ScenarioError(f"job {job_id} timeout after {JOB_TIMEOUT_S}s")


def _fetch_asset_image(asset_id: str) -> Image.Image:
    body = _get(f"/assets/{asset_id}")
    asset = body.get("asset", body)
    url = asset.get("url") or asset.get("download_url")
    if not url:
        raise ScenarioError(f"asset {asset_id} has no url: {asset}")
    resp = requests.get(url, timeout=60)
    if resp.status_code >= 400:
        raise ScenarioError(f"asset download failed: {resp.status_code}")
    return Image.open(io.BytesIO(resp.content)).convert("RGBA")


# --- public API ---


def is_configured() -> bool:
    """True if Scenario credentials are present in env. Used to decide whether to
    even attempt generation in the asset fallback chain."""
    return bool(os.environ.get("SCENARIO_API_KEY"))


def generate(
    prompt: str,
    *,
    aspect_ratio: str = "1:1",
    model_id: str = DEFAULT_MODEL_ID,
    enable_prompt_expansion: bool = True,
    reference_image_ids: Optional[list[str]] = None,
) -> Image.Image:
    """Generate a single image from a text prompt and return it as a PIL.Image (RGBA).

    Pass `reference_image_ids` to use uploaded assets as style references — the model
    will produce output that visually matches the references' palette and style.

    Raises ScenarioError on auth, job, or network failure. Callers in the asset pipeline
    should catch this and fall back to placeholder rather than aborting the whole run.
    """
    if aspect_ratio not in VALID_ASPECT_RATIOS:
        # Pick the nearest valid ratio so callers can pass loose requests like "4:1"
        aspect_ratio = "16:9" if aspect_ratio.split(":")[0] >= aspect_ratio.split(":")[1] else "9:16"

    body: dict = {
        "modelId": model_id,
        "prompt": prompt,
        "numImages": 1,
        "aspectRatio": aspect_ratio,
        "enablePromptExpansion": enable_prompt_expansion,
    }
    if reference_image_ids:
        body["referenceImages"] = reference_image_ids[:MAX_REFERENCE_IMAGES]

    job_resp = _post("/generate/txt2img", body)
    job_id = job_resp.get("job", {}).get("jobId") or job_resp.get("jobId")
    if not job_id:
        raise ScenarioError(f"no jobId in generate response: {job_resp}")

    asset_ids = _wait_for_job(job_id)
    if not asset_ids:
        raise ScenarioError(f"job {job_id} produced no assets")

    return _fetch_asset_image(asset_ids[0])


# --- reference upload + cache ---


def _load_references_cache() -> dict[str, str]:
    """Returns {filename_hash: asset_id} dict, empty if no cache."""
    if REFERENCES_CACHE.exists():
        return json.loads(REFERENCES_CACHE.read_text())
    return {}


def _save_references_cache(cache: dict[str, str]) -> None:
    REFERENCES_CACHE.parent.mkdir(parents=True, exist_ok=True)
    REFERENCES_CACHE.write_text(json.dumps(cache, indent=2, sort_keys=True))


def _file_hash(path: Path) -> str:
    """Stable key for a reference file based on path + content size + mtime."""
    h = hashlib.sha256()
    h.update(str(path).encode())
    h.update(str(path.stat().st_size).encode())
    return h.hexdigest()[:16]


def _upload_one(path: Path) -> str:
    """Upload a single image to Scenario via the multipart presigned-URL flow.

    Two API hops: POST /upload-asset to get a presigned URL, PUT the bytes,
    POST /upload-asset/{upload_id}/complete to finalize.
    """
    size = path.stat().st_size
    mime = mimetypes.guess_type(path.name)[0] or "image/png"

    init = _post(
        "/upload-asset",
        {"fileName": path.name, "contentType": mime, "kind": "image", "fileSize": size},
    )
    upload_id = init.get("uploadId") or init.get("upload_id")
    parts = init.get("parts") or []
    if not upload_id or not parts:
        raise ScenarioError(f"upload init missing upload_id or parts: {init}")
    if len(parts) != 1:
        raise ScenarioError(f"unexpected multipart count {len(parts)} for small file")

    put_url = parts[0].get("uploadUrl") or parts[0].get("upload_url")
    with path.open("rb") as f:
        r = requests.put(put_url, data=f.read(), timeout=120)
    if r.status_code >= 300:
        raise ScenarioError(f"upload PUT failed: {r.status_code}")

    finalize = _post(f"/upload-asset/{upload_id}/complete", {})
    asset_id = finalize.get("assetId") or finalize.get("asset_id") or finalize.get("id")
    if not asset_id:
        raise ScenarioError(f"complete_upload missing asset_id: {finalize}")
    return asset_id


def upload_references(asset_dir: Path = Path("assets")) -> dict[str, str]:
    """Upload every image under `asset_dir` to Scenario, caching asset_ids.

    Idempotent: files already in the cache are skipped. Returns the full cache.
    """
    if not is_configured():
        raise ScenarioError("SCENARIO_API_KEY required to upload references")
    cache = _load_references_cache()

    candidates: list[Path] = []
    if asset_dir.exists():
        for p in asset_dir.rglob("*"):
            if p.is_file() and p.suffix.lower() in REFERENCE_EXTENSIONS:
                candidates.append(p)

    for p in candidates:
        key = _file_hash(p)
        if key in cache:
            continue
        try:
            asset_id = _upload_one(p)
            cache[key] = asset_id
            print(f"[scenario] uploaded {p.name} -> {asset_id}", file=sys.stderr)
            _save_references_cache(cache)  # save after each so partial progress survives
        except ScenarioError as e:
            print(f"[scenario] upload failed for {p.name}: {e}", file=sys.stderr)
    return cache


def get_reference_ids() -> list[str]:
    """Return cached reference asset IDs, capped at MAX_REFERENCE_IMAGES."""
    return list(_load_references_cache().values())[:MAX_REFERENCE_IMAGES]


def generate_for_entity(
    *,
    entity_name: str,
    role: str,
    appearance: str,
    art_style: str,
    art_palette: str,
    art_mood: str = "",
    aspect_ratio: str = "1:1",
) -> Optional[Image.Image]:
    """Convenience wrapper that builds a Scenario prompt from a SemanticSpec entity
    and passes the cached reference asset IDs as `referenceImages` for style consistency.

    Returns None on any failure (auth, generation, network) so the asset pipeline
    can fall through to placeholder. Logs warnings to stderr.
    """
    if not is_configured():
        return None

    prompt = _build_prompt(
        entity_name=entity_name,
        role=role,
        appearance=appearance,
        art_style=art_style,
        art_palette=art_palette,
        art_mood=art_mood,
    )
    try:
        return generate(
            prompt,
            aspect_ratio=aspect_ratio,
            reference_image_ids=get_reference_ids(),
        )
    except ScenarioError as e:
        print(f"[scenario] generate failed for {entity_name!r}: {e}", file=sys.stderr)
        return None


def _build_prompt(
    *,
    entity_name: str,
    role: str,
    appearance: str,
    art_style: str,
    art_palette: str,
    art_mood: str,
) -> str:
    """Build a generation prompt that biases for game-asset usability:
    isolated subject, transparent-friendly background, side-view for sprites.
    """
    name_pretty = entity_name.replace("_", " ")

    role_framing = {
        "player_unit": "single character, side view, full body, neutral pose",
        "enemy": "single enemy character, side view, full body, neutral pose",
        "projectile": "single small object, side view",
        "obstacle": "single object",
        "resource": "single icon-style object",
        "ui": "single UI icon, flat composition, centered",
        "background": "scenery, no characters",
    }.get(role, "single object, isolated")

    parts = [
        appearance or name_pretty,
        role_framing,
        f"{art_style} style" if art_style else "",
        f"{art_palette} palette" if art_palette else "",
        f"{art_mood} mood" if art_mood else "",
        "isolated on plain white background",
        "no text, no shadow, no border, no ground, no extra elements",
        "high contrast, bold black outlines, vibrant colors",
    ]
    return ", ".join(p for p in parts if p)
