# voodoo-playable

Video → playable HTML ad pipeline. Voodoo hackathon, Track 2.

Plan: `~/.claude/plans/virtual-honking-crown.md`.

## Quickstart

```bash
# Prereqs (one time)
brew install ffmpeg

# Project setup
cd ~/Code/voodoo-playable
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
playwright install chromium

# Env
cp .env.example .env
# fill in ANTHROPIC_API_KEY, GEMINI_API_KEY, SCENARIO_API_KEY

# Run
python pipeline.py run path/to/video.mp4
python pipeline.py run path/to/video.mp4 --out out/playable.html --no-cache
python pipeline.py inspect path/to/video.mp4         # view cached stage outputs
python pipeline.py variant chaos --video path/to/video.mp4
```

## Layout

```
pipeline.py              # CLI orchestrator (Click)
stages/
  ingest.py              # ffmpeg normalize, ffprobe orientation
  semantic.py            # Gemini → SemanticSpec
  technical.py           # Claude → TechnicalSpec (tunables, layout, assetMap)
  assets.py              # folder → sprite-extract → Scenario fallback chain + 5MB enforcement
  audio.py               # ffmpeg silence-split SFX extraction
  codegen.py             # Claude Code → single HTML
  verify.py              # Playwright + Claude vision critique
prompts/v1/              # Versioned prompts (semantic.md, technical.md, codegen.md, variant.md)
skills/                  # SKILL.md library — composable knowledge for codegen
  physics-canvas-2d/
  juice-and-feel/
  applovin-compliance/
  portrait-mobile-layout/
  playable-ad-narrative/
  variant-tuning/
  sprite-extraction/
examples/                # Voodoo's two example playables (few-shot)
baseline/                # Hand-written Castle Clasher SemanticSpec (ground truth)
assets/                  # Provided Castle Clasher asset pack
variants/                # JSON variant overrides (easy.json, chaos.json, ...)
cache/                   # Per-video, per-stage cached outputs
out/                     # Final playable HTML files
```

## Status

Scaffold only. Stages all raise `NotImplementedError`. See plan for what's next.
