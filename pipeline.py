"""Video → playable HTML ad pipeline (Voodoo hackathon, Track 2)."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import click
from dotenv import load_dotenv

from stages import assets, audio, codegen, ingest, semantic, technical, verify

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


@cli.command()
@click.argument("variant_name")
@click.option("--video", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
def variant(variant_name: str, video: Path) -> None:
    """Apply a named variant override (variants/{name}.json) and emit playable-{name}.html."""
    variant_path = Path("variants") / f"{variant_name}.json"
    if not variant_path.exists():
        click.echo(f"variant not found: {variant_path}", err=True)
        sys.exit(1)
    raise NotImplementedError("variant codegen not wired yet")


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
