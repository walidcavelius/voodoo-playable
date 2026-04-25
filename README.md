# voodoo-playable

Video -> playable HTML ad pipeline (Voodoo hackathon, Track 2).

This repository is implemented and runnable. It is no longer scaffold-only.

## What this pipeline does

Given a local gameplay/ad video, the pipeline:

1. normalizes video input (`ingest`)
2. extracts gameplay semantics (`semantic`)
3. derives implementation plan + tunables (`technical`)
4. resolves image/audio assets (`assets` + `audio`)
5. generates a single self-contained playable HTML (`codegen`)
6. optionally verifies visual behavior with headless playback + vision critique (`verify`)

## Quickstart

```bash
# Prereqs
brew install ffmpeg

# Setup
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
playwright install chromium

# Env
cp .env.example .env
# Fill required keys at minimum:
# - ANTHROPIC_API_KEY
# - GEMINI_API_KEY

# Main run
python pipeline.py run path/to/video.mp4

# Useful options
python pipeline.py run path/to/video.mp4 --out out/playable.html --no-cache
python pipeline.py run path/to/video.mp4 --skip-verify
python pipeline.py inspect path/to/video.mp4

# Variant generation
python pipeline.py variant chaos --video path/to/video.mp4
python pipeline.py variant short --video path/to/video.mp4 --ai
```

## CLI contract

Owned by `pipeline.py`.

- `run VIDEO`  
  Runs ingest -> semantic -> technical -> assets/audio -> codegen -> verify (unless `--skip-verify`).
- `variant VARIANT_NAME --video VIDEO`  
  Reuses cached specs/manifests from a prior `run`, applies variant overrides, regenerates playable.
- `inspect VIDEO`  
  Prints cached stage JSON snippets for debugging.

Caching is per-video SHA256 short hash under `cache/<hash>/`.

## File ownership and responsibilities

### Entrypoints and packaging

- `pipeline.py`  
  **Owner:** pipeline orchestration layer.  
  **Responsibility:** Click CLI, stage ordering, cache read/write, output sizing warnings, variant application paths.

- `pyproject.toml`  
  **Owner:** Python packaging/runtime dependencies.  
  **Responsibility:** project metadata, dependencies, and `pipeline` script entrypoint.

- `.env.example`  
  **Owner:** environment variable contract.  
  **Responsibility:** documents expected keys for local development.

### Stage package

- `stages/__init__.py`  
  **Owner:** stage module export surface.  
  **Responsibility:** central import list for `assets`, `audio`, `codegen`, `ingest`, `semantic`, `technical`, `verify`.

- `stages/ingest.py`  
  **Owner:** Stage 1 media normalization.  
  **Responsibility:** ffprobe metadata + ffmpeg re-encode to normalized MP4, duration cap, orientation tagging.

- `stages/semantic.py`  
  **Owner:** Stage 2 gameplay understanding.  
  **Responsibility:** Gemini Files upload/polling, strict `SemanticSpec` schema generation + retries, single/multi-video semantic extraction.

- `stages/technical.py`  
  **Owner:** Stage 3 build-plan derivation.  
  **Responsibility:** Claude tool-call structured output into `TechnicalSpec` (`tunables`, `layout`, `scenes`, `assetMap`) with schema validation.

- `stages/assets.py`  
  **Owner:** Stage 4 visual asset manifest generation.  
  **Responsibility:** map `assetMap` entities to files in `assets/` (token overlap + dedup), PSD/PSB support, placeholder fallback, background resolution/gradient fallback, asset budget metadata.

- `stages/audio.py`  
  **Owner:** Stage 4b audio manifest generation.  
  **Responsibility:** silence-based clip segmentation, OGG encoding, deduped base64 SFX manifest.

- `stages/codegen.py`  
  **Owner:** Stage 5 playable generator.  
  **Responsibility:** compose prompt+skills+examples+spec payload, call Claude Opus, enforce `/*ASSETS_INJECTION*/`, inject base64 assets/audio constants into HTML.

- `stages/verify.py`  
  **Owner:** Stage 6 quality gate loop.  
  **Responsibility:** Playwright screenshots, vision critique (Claude/Gemini), iterative fix attempts via codegen, degraded/fail/pass verdict handling.

### Prompt contracts (versioned)

- `prompts/v1/semantic.md`  
  **Owner:** semantic extraction contract.  
  **Responsibility:** defines required semantic fidelity and output behavior for Stage 2.

- `prompts/v1/technical.md`  
  **Owner:** technical derivation contract.  
  **Responsibility:** defines how `SemanticSpec` becomes `TechnicalSpec`.

- `prompts/v1/codegen.md`  
  **Owner:** playable generation contract.  
  **Responsibility:** runtime constraints (single-file, no external libs, portrait layout, injection sentinel, dev panel + variant flow expectations).

- `prompts/v1/variant.md`  
  **Owner:** variant override contract.  
  **Responsibility:** maps short "brief" text to bounded tunable overrides.

### Skill library for codegen behavior

Each skill is a behavioral policy layer injected by `stages/codegen.py`.

- `skills/physics-canvas-2d/SKILL.md` -> Canvas 2D physics/game loop discipline.
- `skills/juice-and-feel/SKILL.md` -> game feel, feedback, polish heuristics.
- `skills/applovin-compliance/SKILL.md` -> AppLovin/MRAID constraints and CTA lifecycle.
- `skills/portrait-mobile-layout/SKILL.md` -> portrait viewport and mobile scaling rules.
- `skills/playable-ad-narrative/SKILL.md` -> ad flow rhythm and scene progression.
- `skills/variant-tuning/SKILL.md` -> tuning philosophy for variants.
- `skills/sprite-extraction/SKILL.md` -> extraction strategy guidance (informational in current pipeline).
- `skills/dynamic-camera/SKILL.md` -> dynamic camera/zoom/shake behavior guidance.

### Variants and variant tooling

- `variants/easy.json`  
- `variants/hard.json`  
- `variants/chaos.json`  
- `variants/short.json`  
- `variants/wholesome.json`  
  **Owner:** preset variant definitions.  
  **Responsibility:** role-based multipliers and human-readable brief for `pipeline.py variant`.

- `scripts/variant_server.py`  
  **Owner:** local dev-only variant generation API.  
  **Responsibility:** HTTP endpoint (`127.0.0.1:7744/variant`) for in-playable "AI Variant" button; not required for core `pipeline.py run`.

### Data, artifacts, and reference material

- `assets/`  
  **Owner:** user-provided local asset packs.  
  **Responsibility:** optional source of entity/background sprites consumed by `stages/assets.py`.

- `examples/`  
  **Owner:** optional few-shot playable HTML references.  
  **Responsibility:** structural examples loaded by `stages/codegen.py` when present.

- `docs/sensortower-api.md`  
  **Owner:** external API reference notes.  
  **Responsibility:** Sensor Tower endpoint documentation/context; not on the critical runtime path.

- `cache/`  
  **Owner:** generated stage cache store.  
  **Responsibility:** stores per-stage JSON outputs by video hash.

- `out/`  
  **Owner:** generated playable outputs.  
  **Responsibility:** final HTML artifacts from `run` / `variant`.

- `uv.lock`  
  **Owner:** dependency lockfile (tooling-managed).  
  **Responsibility:** reproducible dependency resolution snapshot.

- `voodoo_playable.egg-info/`  
  **Owner:** packaging build metadata (generated).  
  **Responsibility:** setuptools artifact metadata.

## Operational notes

- Verify stage currently runs in `run` with semantic-only inputs unless extended plumbing is passed in.
- Current technical/codegen contracts are portrait-first and tuned for mobile playable ads.
- Asset fallback is resilient: missing assets degrade to placeholders/gradients rather than pipeline failure.

## Expected environment variables

- `ANTHROPIC_API_KEY` (required for technical/codegen/variant paths)
- `GEMINI_API_KEY` (required for semantic extraction, optional verify provider)
- `SENSORTOWER_API_KEY` (documented for research/docs use)
- `SCENARIO_API_KEY` (reserved for future/extended asset provider paths)
