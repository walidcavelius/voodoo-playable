---
name: sprite-extraction
description: SAM 2 + Florence-2 grounded sprite extraction from gameplay video frames. Time-boxed at 6h in the project plan — fall back to provided assets / Scenario per-entity if confidence is low.
---

# Sprite extraction (time-boxed spike)

Extract clean, transparent-background sprites for each entity in the SemanticSpec from the source video. Used to make the playable visually faithful when no asset folder is available — central to the generalization story for the demo.

## Pipeline

1. **Frame sampling.** Decode video at 4 fps. Drop near-duplicate frames (perceptual hash, threshold 5).
2. **Grounding** with Florence-2 `<CAPTION_TO_PHRASE_GROUNDING>`. Input: an entity's `name` + `visualDescription` from the SemanticSpec. Output: bounding boxes per frame with confidence scores.
3. **Mask refinement** with SAM 2 video-mode. Input: top-K boxes from Florence-2. Output: per-frame masks tracked across the clip.
4. **Best-frame pick.** Score frames by mask area / aspect ratio sanity / box confidence; pick the top frame per entity.
5. **Cutout.** Apply mask, alpha-feather edges (1 px Gaussian), trim transparent margins.
6. **Atlas pack.** Pillow.

## Confidence thresholds

- Florence-2 grounding score must be > 0.5
- SAM 2 mask must cover ≥ 0.5% and ≤ 30% of the frame (filters noise + backgrounds-as-objects)
- Aspect ratio must be in `[0.3, 3.0]` (filters letterboxes and slivers)
- If no frame for an entity passes all thresholds → **skip extraction, mark for fallback**

## Fallback chain (per entity)

1. Provided asset folder (folder match by entity name)
2. Scenario.com generation, prompted from `name + visualDescription + art.style`
3. Skip the entity if it's `role: ui` or `role: background`; fail loudly otherwise

## Time-box discipline

This skill is on a **hard 6 h cap**. If extraction is producing > 50% halos / wrong objects after 3 hours, abandon and rely on fallbacks. The generalization story is preserved as long as the *fallback* still produces a working playable for an unknown game.

## Forbidden

- Running SAM 2 on the full video without sampling — wastes 10× the GPU time
- Using SAM 1 / Grounded SAM 1 — superseded; tracking quality is much worse
- Manually tuning thresholds per video — defeats the generalization purpose
