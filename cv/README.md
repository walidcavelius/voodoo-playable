# CV — Ad Video Understanding

Computer vision pipeline that analyzes a mobile game ad video and extracts structured data:
- Game mechanics, gesture vectors, entity atlas, game rules, tutorial flow
- Per-frame object detections with bounding boxes + optical flow
- Parsimonious insights (gesture sequences, camera cuts, key events)
- Cropped sprites for each detected object

This data is designed to feed the main `voodoo-playable` pipeline as richer grounding input.

## Setup

> Requires Python 3.10+ and a separate virtualenv — heavy CV deps (PyTorch, GroundingDINO) must not pollute the main repo's `.venv`.

```bash
cd cv
python -m venv .venv-cv
source .venv-cv/bin/activate
pip install -r requirements.txt
```

**API key** — the pipeline reads `GEMINI_API_KEY` from:
1. The repo root `.env` (already exists if you set it up for the main pipeline)
2. `cv/.env`
3. Shell environment: `export GEMINI_API_KEY=your_key`

## Model Weights

Download and place in `cv/models/`:

| File | Download |
|---|---|
| `groundingdino_swint_ogc.pth` | [GitHub releases](https://github.com/IDEA-Research/GroundingDINO/releases/download/v0.1.0-alpha/groundingdino_swint_ogc.pth) |
| `GroundingDINO_SwinT_OGC.py` | [config file](https://raw.githubusercontent.com/IDEA-Research/GroundingDINO/main/groundingdino/config/GroundingDINO_SwinT_OGC.py) |
| `yolov8s-worldv2.pt` | `yolo download model=yolov8s-worldv2` |
| `yolov8x-worldv2.pt` | `yolo download model=yolov8x-worldv2` |
| `sam2_t.pt` | auto-downloaded by ultralytics on first run |
| `sam2_b.pt` | auto-downloaded by ultralytics on first run |

```bash
cd cv
mkdir -p models
wget -P models https://github.com/IDEA-Research/GroundingDINO/releases/download/v0.1.0-alpha/groundingdino_swint_ogc.pth
wget -P models https://raw.githubusercontent.com/IDEA-Research/GroundingDINO/main/groundingdino/config/GroundingDINO_SwinT_OGC.py
python -c "from ultralytics import YOLOWorld; YOLOWorld('cv/models/yolov8s-worldv2.pt')"
```

---

## Commands

All commands run from the **repo root**.

### Main pipeline — Gemini + GroundingDINO + RAFT

```bash
# Full run
python cv/pipeline/gemini_grounding.py --video cv/videos/B01.mp4

# Reuse existing Gemini JSON (no API calls)
python cv/pipeline/gemini_grounding.py --video cv/videos/B01.mp4 \
    --gemini-json cv/outputs/B01_1_gemini_vocab.json \
    --no-gemini-frames

# Manual vocabulary (skip Gemini entirely)
python cv/pipeline/gemini_grounding.py --video cv/videos/B01.mp4 \
    --vocab "red rocket" "stone castle" "white ghost hand"

# Without optical flow (faster)
python cv/pipeline/gemini_grounding.py --video cv/videos/B01.mp4 --no-raft
```

### YOLO variant — faster, no GroundingDINO repo needed

```bash
python cv/pipeline/full_pipeline.py --video cv/videos/B01.mp4

python cv/pipeline/full_pipeline.py --video cv/videos/B01.mp4 \
    --gemini-json cv/outputs/B01_1_gemini_vocab.json \
    --no-gemini-frames --no-sam --no-raft
```

### YOLO standalone — no Gemini, no GroundingDINO

```bash
python cv/pipeline/sam3_segmentation.py --video cv/videos/B01.mp4 \
    --prompts "red rocket" "stone castle" "white ghost hand"
```

---

## Outputs

All written to `cv/outputs/<video_stem>/` and `cv/output-assets/<video_stem>/`.

| File | Content |
|---|---|
| `_1_gemini_vocab.json` | Gemini: entity atlas, mechanics, rules, tutorial flow |
| `_1b_gemini_frames.json` | Gemini per-frame: cursor position, camera events, entity states |
| `_2_grounding.mp4` | Annotated video with bboxes and flow arrows |
| `_2_grounding.json` | GroundingDINO detections per frame |
| `_3_insights.json` | **Parsimonious summary — use this as input to the main pipeline** |
| `output-assets/<stem>/*.jpg` | Cropped sprite per detected object (one per track) |

### `_3_insights.json` structure

```json
{
  "gesture_sequences": [
    {
      "gesture_type": "drag",
      "start_time_sec": 2.1,
      "duration_sec": 0.8,
      "start_pos_norm": [0.33, 0.46],
      "end_pos_norm": [0.63, 0.77],
      "delta_norm": [0.30, 0.31],
      "travel_distance_norm": 0.424
    }
  ],
  "camera_events": [
    { "time_sec": 5.1, "type": "cut_or_hard_transition" }
  ],
  "key_events": [
    { "time_sec": 0.0, "event": "first_appearance", "label": "white ghost hand" }
  ],
  "entity_timeline": {
    "stone castle": { "first_sec": 0.0, "last_sec": 28.5, "frame_count": 142 }
  }
}
```

---

## Key options

| Flag | Default | Description |
|---|---|---|
| `--gemini-json` | — | Reuse existing Gemini JSON, skip API calls |
| `--no-gemini-frames` | off | Skip per-frame Gemini analysis |
| `--no-raft` | off | Skip optical flow (faster) |
| `--no-sam` | off | Skip SAM2 segmentation (full_pipeline only) |
| `--skip` | 4 | Process 1 frame out of N |
| `--box-thresh` | 0.30 | GroundingDINO detection threshold |
| `--vocab` | — | Manual labels, bypasses Gemini entirely |
