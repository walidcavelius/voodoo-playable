"""Video → playable HTML ad pipeline (Voodoo hackathon, Track 2)."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import anthropic
import click
import requests
from dotenv import load_dotenv

from stages import assets, audio, codegen, codegen_agent, grounding, ingest, semantic, technical, verify

load_dotenv()

CACHE_ROOT = Path("cache")
OUT_ROOT = Path("out")
ST_API_BASE = "https://api.sensortower.com"


def video_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def cache_dir(vhash: str) -> Path:
    d = CACHE_ROOT / vhash
    d.mkdir(parents=True, exist_ok=True)
    return d


def stage_cache(vhash: str, stage: str) -> Path:
    return cache_dir(vhash) / f"{stage}.json"


def cached(path: Path):
    if path.exists():
        return json.loads(path.read_text())
    return None


def write_cache(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2))


@click.group()
def cli():
    """Voodoo playable ad pipeline."""


@cli.command()
@click.argument("video", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--out", "out_path", type=click.Path(path_type=Path), default=None,
              help="Output HTML path (default: out/playable.html)")
@click.option("--no-cache", is_flag=True, help="Ignore cached stage outputs.")
@click.option("--skip-verify", is_flag=True, help="Skip the verify loop.")
@click.option("--agent", is_flag=True, help="Use agentic multi-turn codegen instead of one-shot.")
@click.option("--grounding", "grounding_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None,
              help="Pre-computed GroundingDINO JSON (spatial hints for UI/button layout).")
def run(video: Path, out_path: Path | None, no_cache: bool, skip_verify: bool, agent: bool, grounding_path: Path | None) -> None:
    """Run the full pipeline on a local video file."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_path or OUT_ROOT / f"playable_{timestamp}.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    vhash = video_hash(video)
    cdir = cache_dir(vhash)
    click.echo(f"video hash: {vhash}")

    grounding_hints: dict | None = None
    if grounding_path:
        grounding_hints = grounding.load(grounding_path)
        click.echo(f"grounding: {len(grounding_hints['objects'])} objects, {len(grounding_hints['buttons'])} buttons")

    # Stage 1: ingest
    p = stage_cache(vhash, "ingest")
    if no_cache or not (data := cached(p)):
        data = ingest.normalize(video, cdir)
        write_cache(p, data)
    norm_video = Path(data["normalized_path"])
    click.echo(f"ingest done: {norm_video} ({data['orientation']})")

    # Stage 2: SemanticSpec
    p = stage_cache(vhash, "semantic")
    if no_cache or not (semantic_spec := cached(p)):
        semantic_spec = semantic.analyze(norm_video)
        write_cache(p, semantic_spec)
    click.echo(f"semantic spec done: genre={semantic_spec.get('genre')}")

    # Stage 3: TechnicalSpec
    p = stage_cache(vhash, "technical")
    if no_cache or not (technical_spec := cached(p)):
        technical_spec = technical.derive(semantic_spec, grounding_hints=grounding_hints)
        write_cache(p, technical_spec)
    click.echo(f"technical spec done: {len(technical_spec.get('tunables', {}))} tunables")

    # Stage 4: assets + audio (parallel-ish, sequential here)
    p = stage_cache(vhash, "assets")
    if no_cache or not (asset_manifest := cached(p)):
        asset_manifest = assets.build(semantic_spec, technical_spec, norm_video)
        write_cache(p, asset_manifest)

    p = stage_cache(vhash, "audio")
    if no_cache or not (audio_manifest := cached(p)):
        audio_manifest = audio.extract(norm_video, semantic_spec)
        write_cache(p, audio_manifest)
    click.echo(f"assets ready: {len(asset_manifest['entities'])} sprites, {len(audio_manifest['clips'])} sfx")

    # Stage 5: codegen
    _codegen = codegen_agent if agent else codegen
    html = _codegen.generate(
        semantic_spec=semantic_spec,
        technical_spec=technical_spec,
        asset_manifest=asset_manifest,
        audio_manifest=audio_manifest,
        grounding_hints=grounding_hints,
    )
    out_path.write_text(html)
    size_mb = out_path.stat().st_size / (1024 * 1024)
    click.echo(f"codegen done: {out_path} ({size_mb:.2f} MB)")
    if size_mb > 5.0:
        click.echo(click.style(f"WARNING: exceeds 5 MB AppLovin limit", fg="yellow"))

    # Stage 6: verify
    if not skip_verify:
        verdict = verify.run(
            out_path, semantic_spec,
            technical_spec=technical_spec,
            asset_manifest=asset_manifest,
            audio_manifest=audio_manifest,
            provider="gemini",
        )
        click.echo(f"verify: {verdict.get('status')} ({verdict.get('iterations', 0)} iterations)")
        for issue in verdict.get("issues", []):
            click.echo(f"  - {issue}")


def _apply_role_multipliers(technical_spec: dict, role_multipliers: dict) -> dict:
    """Return a deep-copied TechnicalSpec with tunable defaults scaled by role.

    Each tunable's `default` is multiplied by the role's multiplier then clamped to [min, max].
    Tunables whose role has no entry in role_multipliers are left unchanged.
    """
    spec = copy.deepcopy(technical_spec)
    for key, tunable in spec.get("tunables", {}).items():
        role = tunable.get("role")
        if role not in role_multipliers:
            continue
        mult = role_multipliers[role]
        new_val = tunable["default"] * mult
        new_val = max(tunable["min"], min(tunable["max"], new_val))
        # Preserve integer-ness when step is 1 or default is a whole number
        if tunable.get("step") == 1 or float(tunable["default"]).is_integer():
            new_val = round(new_val)
        else:
            new_val = round(new_val, 2)
        tunable["default"] = new_val
    return spec


def _ai_variant(technical_spec: dict, brief: str) -> dict:
    """Call Claude with variant.md to generate game-specific overrides from the brief.

    Returns overrides dict: {tunable_key: value}.
    """
    prompt_path = Path("prompts/v1/variant.md")
    if not prompt_path.exists():
        raise FileNotFoundError(f"variant prompt missing: {prompt_path}")
    prompt = prompt_path.read_text()

    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    client = anthropic.Anthropic()

    tunables = technical_spec.get("tunables", {})
    user_content = (
        "## tunables\n```json\n"
        + json.dumps(tunables, indent=2)
        + "\n```\n\n"
        "## brief\n" + brief
    )

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1024,
        system=prompt,
        tools=[
            {
                "name": "emit_variant",
                "description": "Emit the variant overrides for this game.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "summary": {"type": "string"},
                        "overrides": {
                            "type": "object",
                            "additionalProperties": {"type": "number"},
                        },
                    },
                    "required": ["name", "summary", "overrides"],
                },
            }
        ],
        tool_choice={"type": "tool", "name": "emit_variant"},
        messages=[{"role": "user", "content": user_content}],
    )
    tool_uses = [b for b in response.content if b.type == "tool_use"]
    if not tool_uses:
        raise RuntimeError("no tool_use in variant response")
    return tool_uses[0].input  # {name, summary, overrides}


def _apply_overrides(technical_spec: dict, overrides: dict) -> dict:
    """Return a deep-copied TechnicalSpec with specific tunable defaults replaced and clamped."""
    spec = copy.deepcopy(technical_spec)
    for key, value in overrides.items():
        if key not in spec.get("tunables", {}):
            continue
        t = spec["tunables"][key]
        value = max(t["min"], min(t["max"], value))
        if t.get("step") == 1 or float(t["default"]).is_integer():
            value = round(value)
        else:
            value = round(value, 2)
        t["default"] = value
    return spec


@cli.command()
@click.argument("variant_name")
@click.option("--video", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@click.option("--ai", "use_ai", is_flag=True, help="Call Claude to generate game-specific overrides (ignores role_multipliers).")
@click.option("--out", "out_path", type=click.Path(path_type=Path), default=None,
              help="Output HTML path (default: out/playable-{name}.html)")
def variant(variant_name: str, video: Path, use_ai: bool, out_path: Optional[Path]) -> None:
    """Apply a named variant override (variants/{name}.json) and emit playable-{name}.html."""
    variant_path = Path("variants") / f"{variant_name}.json"
    if not variant_path.exists():
        click.echo(f"variant not found: {variant_path}", err=True)
        sys.exit(1)

    vdef = json.loads(variant_path.read_text())
    brief = vdef.get("brief", variant_name)
    role_multipliers = vdef.get("role_multipliers", {})

    vhash = video_hash(video)
    click.echo(f"video hash: {vhash}")

    # Load cached specs (require prior `run` to have been called)
    for stage in ("ingest", "semantic", "technical", "assets", "audio"):
        p = stage_cache(vhash, stage)
        if not p.exists():
            click.echo(
                f"stage '{stage}' cache missing — run `pipeline run {video}` first.", err=True
            )
            sys.exit(1)

    semantic_spec = cached(stage_cache(vhash, "semantic"))
    technical_spec = cached(stage_cache(vhash, "technical"))
    asset_manifest = cached(stage_cache(vhash, "assets"))
    audio_manifest = cached(stage_cache(vhash, "audio"))

    # Derive modified technical_spec
    if use_ai:
        click.echo(f"calling Claude to generate '{variant_name}' overrides for this game…")
        result = _ai_variant(technical_spec, brief)
        click.echo(f"  → {result['name']}: {result['summary']}")
        modified_spec = _apply_overrides(technical_spec, result["overrides"])
    else:
        click.echo(f"applying role multipliers: {role_multipliers}")
        modified_spec = _apply_role_multipliers(technical_spec, role_multipliers)

    # Codegen with the modified spec
    html = codegen.generate(
        semantic_spec=semantic_spec,
        technical_spec=modified_spec,
        asset_manifest=asset_manifest,
        audio_manifest=audio_manifest,
    )

    out_path = out_path or Path("out") / f"playable-{variant_name}.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html)
    size_mb = out_path.stat().st_size / (1024 * 1024)
    click.echo(f"variant '{variant_name}' → {out_path} ({size_mb:.2f} MB)")


# --- SensorTower helpers ---


def _st_get(path: str, **params) -> dict:
    key = os.environ.get("SENSORTOWER_API_KEY")
    if not key:
        raise RuntimeError("SENSORTOWER_API_KEY is not set")
    resp = requests.get(f"{ST_API_BASE}{path}", params={"auth_token": key, **params}, timeout=30)
    resp.raise_for_status()
    return resp.json()


def _st_search(term: str) -> list[dict]:
    return _st_get("/v1/unified/search_entities", entity_type="app", term=term, limit=10)


def _st_pick_app(results: list[dict], term: str) -> dict:
    """Auto-pick best match: exact name first, then Voodoo publisher, then top result."""
    term_lower = term.lower()
    for app in results:
        if app.get("name", "").lower() == term_lower:
            return app
    for app in results:
        if "voodoo" in app.get("publisher_name", "").lower():
            return app
    return results[0]


def _st_fetch_videos(app_id: str, max_videos: int) -> list[str]:
    """Return up to max_videos portrait creative URLs sorted by share desc."""
    data = _st_get(
        "/v1/unified/ad_intel/creatives",
        app_ids=app_id,
        start_date="2024-01-01",
        end_date=datetime.now().strftime("%Y-%m-%d"),
        countries="US,GB,FR,DE",
        networks="Admob,Unity,Applovin,Facebook,TikTok,Meta Audience Network,Mintegral,Vungle",
        ad_types="video,video-interstitial,video-other",
        limit=50,
    )
    units = sorted(data.get("ad_units", []), key=lambda u: u.get("share", 0), reverse=True)
    urls, seen = [], set()
    for unit in units:
        for c in unit.get("creatives", []):
            w, h, dur = c.get("width", 0), c.get("height", 0), c.get("video_duration", 0) or 0
            url = c.get("creative_url", "")
            if url and url not in seen and h > w and 10 <= dur <= 90:
                urls.append(url)
                seen.add(url)
        if len(urls) >= max_videos:
            break
    return urls[:max_videos]


def _st_download(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        with dest.open("wb") as f, click.progressbar(length=total, label=dest.name) as bar:
            for chunk in r.iter_content(chunk_size=1 << 16):
                f.write(chunk)
                bar.update(len(chunk))
    return dest


@cli.command()
@click.argument("game_name")
@click.option("--videos", "num_videos", default=2, show_default=True,
              help="Number of creatives to download and analyze together.")
@click.option("--out", "out_path", type=click.Path(path_type=Path), default=None)
@click.option("--skip-verify", is_flag=True)
@click.option("--agent", is_flag=True, help="Use agentic multi-turn codegen.")
def fetch(game_name: str, num_videos: int, out_path: Path | None, skip_verify: bool, agent: bool) -> None:
    """Search SensorTower for GAME_NAME, download top video creatives, and run the pipeline."""
    click.echo(f"searching SensorTower for '{game_name}'…")
    results = _st_search(game_name)
    if not results:
        click.echo("no results found", err=True)
        sys.exit(1)

    app = _st_pick_app(results, game_name)
    app_id = app["app_id"]
    click.echo(f"selected: {app['name']} by {app.get('publisher_name', '?')} (id={app_id})")

    click.echo(f"fetching up to {num_videos} portrait video creative(s)…")
    urls = _st_fetch_videos(app_id, num_videos)
    if not urls:
        click.echo("no portrait video creatives found", err=True)
        sys.exit(1)
    click.echo(f"found {len(urls)} creative(s)")

    dl_dir = CACHE_ROOT / "st_videos" / app_id
    video_paths = []
    for i, url in enumerate(urls):
        dest = dl_dir / f"creative_{i}.mp4"
        if dest.exists():
            click.echo(f"already cached: {dest}")
        else:
            _st_download(url, dest)
        video_paths.append(dest)

    slug = game_name.lower().replace(" ", "_")
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_path or OUT_ROOT / f"playable_{slug}_{timestamp}.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Reuse run logic: hash primary video, run pipeline
    primary = video_paths[0]
    vhash = video_hash(primary)
    cdir = cache_dir(vhash)
    click.echo(f"video hash: {vhash} ({len(video_paths)} video(s))")

    norm_videos = []
    for v in video_paths:
        vh = video_hash(v)
        p = stage_cache(vh, "ingest")
        if not (data := cached(p)):
            data = ingest.normalize(v, cache_dir(vh))
            write_cache(p, data)
        norm_videos.append(Path(data["normalized_path"]))
    norm_video = norm_videos[0]
    click.echo(f"ingest done: {norm_video} ({data['orientation']})")

    p = stage_cache(vhash, "semantic")
    if not (semantic_spec := cached(p)):
        semantic_spec = semantic.analyze(norm_videos if len(norm_videos) > 1 else norm_videos[0])
        write_cache(p, semantic_spec)
    click.echo(f"semantic spec done: genre={semantic_spec.get('genre')}")

    p = stage_cache(vhash, "technical")
    if not (technical_spec := cached(p)):
        technical_spec = technical.derive(semantic_spec)
        write_cache(p, technical_spec)
    click.echo(f"technical spec done: {len(technical_spec.get('tunables', {}))} tunables")

    p = stage_cache(vhash, "assets")
    if not (asset_manifest := cached(p)):
        asset_manifest = assets.build(semantic_spec, technical_spec, norm_video)
        write_cache(p, asset_manifest)

    p = stage_cache(vhash, "audio")
    if not (audio_manifest := cached(p)):
        audio_manifest = audio.extract(norm_video, semantic_spec)
        write_cache(p, audio_manifest)
    click.echo(f"assets ready: {len(asset_manifest['entities'])} sprites, {len(audio_manifest['clips'])} sfx")

    _codegen = codegen_agent if agent else codegen
    html = _codegen.generate(
        semantic_spec=semantic_spec,
        technical_spec=technical_spec,
        asset_manifest=asset_manifest,
        audio_manifest=audio_manifest,
    )
    out_path.write_text(html)
    size_mb = out_path.stat().st_size / (1024 * 1024)
    click.echo(f"codegen done: {out_path} ({size_mb:.2f} MB)")

    if not skip_verify:
        verdict = verify.run(
            out_path, semantic_spec,
            technical_spec=technical_spec,
            asset_manifest=asset_manifest,
            audio_manifest=audio_manifest,
            provider="gemini",
        )
        click.echo(f"verify: {verdict.get('status')} ({verdict.get('iterations', 0)} iterations)")
        for issue in verdict.get("issues", []):
            click.echo(f"  - {issue}")


@cli.command()
@click.argument("video", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def inspect(video: Path) -> None:
    """Show cached stage outputs for a video."""
    vhash = video_hash(video)
    cache_dir = CACHE_ROOT / vhash
    if not cache_dir.exists():
        click.echo("no cache for this video")
        return
    for p in sorted(cache_dir.glob("*.json")):
        click.echo(f"=== {p.name} ===")
        click.echo(p.read_text()[:500])


if __name__ == "__main__":
    cli()
