"""Video → playable HTML ad pipeline (Voodoo hackathon, Track 2)."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Optional

import anthropic
import click
from dotenv import load_dotenv

from stages import assets, audio, codegen, ingest, scenario, semantic, technical, verify

load_dotenv()

CACHE_ROOT = Path("cache")
OUT_ROOT = Path("out")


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
def run(video: Path, out_path: Path | None, no_cache: bool, skip_verify: bool) -> None:
    """Run the full pipeline on a local video file."""
    out_path = out_path or OUT_ROOT / "playable.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    vhash = video_hash(video)
    cdir = cache_dir(vhash)
    click.echo(f"video hash: {vhash}")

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
        technical_spec = technical.derive(semantic_spec)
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

    # Sidecar: if any entity fell back to placeholder, emit a task list an AI
    # session can fulfill via the Scenario MCP. Pipeline still continues with
    # placeholders so it produces something runnable; user re-runs after fulfilling.
    pending = asset_manifest.get("pending_scenario")
    if pending and pending.get("to_generate"):
        pending_path = cdir / "scenario_pending.json"
        pending_path.write_text(json.dumps(pending, indent=2))
        n = len(pending["to_generate"])
        click.echo(click.style(
            f"\n{n} entities are placeholders. To upgrade with Scenario:\n"
            f"  1. Open an AI session (claude or opencode) authenticated to Scenario MCP\n"
            f"  2. Ask it to follow prompts/v1/scenario_fulfill.md on {pending_path}\n"
            f"  3. Re-run with --no-cache (or delete cache/{vhash}/assets.json)\n",
            fg="cyan",
        ))

    # Stage 5: codegen
    html = codegen.generate(
        semantic_spec=semantic_spec,
        technical_spec=technical_spec,
        asset_manifest=asset_manifest,
        audio_manifest=audio_manifest,
    )
    out_path.write_text(html)
    size_mb = out_path.stat().st_size / (1024 * 1024)
    click.echo(f"codegen done: {out_path} ({size_mb:.2f} MB)")
    if size_mb > 5.0:
        click.echo(click.style(f"WARNING: exceeds 5 MB AppLovin limit", fg="yellow"))

    # Stage 6: verify
    if not skip_verify:
        verdict = verify.run(out_path, semantic_spec)
        click.echo(f"verify: {verdict.get('status')}")


@click.group(name="scenario")
def scenario_cli():
    """Scenario integration commands."""


cli.add_command(scenario_cli)


@scenario_cli.command("upload-refs")
@click.option(
    "--dir", "asset_dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=Path("assets"),
    help="Asset folder to upload as style references (default: assets/).",
)
def scenario_upload_refs(asset_dir: Path) -> None:
    """Upload every image under DIR to Scenario as style references.

    Idempotent: files already in cache/scenario_references.json are skipped.
    The pipeline's asset stage will pass these IDs to every Scenario generation
    so produced sprites match the existing art style.
    """
    if not scenario.is_configured():
        click.echo(
            "SCENARIO_API_KEY is not set. Generate one at "
            "https://app.scenario.com → Settings → API and add to .env",
            err=True,
        )
        sys.exit(1)
    cache = scenario.upload_references(asset_dir)
    click.echo(f"reference cache now contains {len(cache)} assets")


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
