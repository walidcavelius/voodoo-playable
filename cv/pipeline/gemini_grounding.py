"""
gemini_grounding.py  —  Gemini 2.5 Pro → GroundingDINO pipeline
-----------------------------------------------------------------
Étape 1 : Gemini analyse quelques frames clés et identifie les objets du jeu
Étape 2 : GroundingDINO détecte ces objets frame par frame avec leurs bbox

Sorties :
  outputs/<stem>_grounding.mp4   — vidéo annotée
  outputs/<stem>_grounding.json  — données frame par frame + vocabulaire Gemini

Usage :
    export GEMINI_API_KEY="ta_clé"
    python video_understanding/gemini_grounding.py --video videos/B01.mp4

    # Forcer un vocabulaire custom (bypass Gemini) :
    python video_understanding/gemini_grounding.py --video videos/B01.mp4 \
        --vocab "rocket" "castle" "finger" "character"
"""

import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

try:
    from dotenv import load_dotenv
    # cv/pipeline/ → cv/ → repo root
    for _env in (Path(__file__).parent.parent / ".env",
                 Path(__file__).parent.parent.parent / ".env"):
        if _env.exists():
            load_dotenv(_env); break
except ImportError:
    pass


def _require_api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        sys.exit("[ERROR] GEMINI_API_KEY is not set.\n"
                 "  Set it in your environment:  export GEMINI_API_KEY=your_key\n"
                 "  Or create a .env file at the project root.")
    return key

import cv2
import numpy as np
import torch
from PIL import Image
import groundingdino.datasets.transforms as T

# transformers 5.x removed get_head_mask — patch it back for GroundingDINO compatibility
def _patch_bert_compat():
    from transformers import PreTrainedModel
    import torch

    def get_head_mask(self, head_mask, num_hidden_layers, is_attention_chunked=False):
        if head_mask is not None:
            head_mask = head_mask.to(dtype=next(self.parameters()).dtype)
            head_mask = head_mask.view(1, -1, 1, 1, 1).expand(
                num_hidden_layers, -1, -1, -1, -1
            )
            if is_attention_chunked:
                head_mask = head_mask.unsqueeze(-1)
        else:
            head_mask = [None] * num_hidden_layers
        return head_mask

    if not hasattr(PreTrainedModel, "get_head_mask"):
        PreTrainedModel.get_head_mask = get_head_mask

_patch_bert_compat()

_ROOT         = Path(__file__).parent.parent
GDINO_CONFIG  = str(_ROOT / "models" / "GroundingDINO_SwinT_OGC.py")
GDINO_WEIGHTS = str(_ROOT / "models" / "groundingdino_swint_ogc.pth")
GEMINI_MODEL  = "gemini-3.1-pro-preview"

PALETTE = [
    (56,  182, 255), (99,  255,  99), (255,  99,  99), (255, 220,  50),
    (180,  80, 255), (50,  220, 255), (255, 130, 200), (80,  230, 200),
    (255, 160,  50), (50,  255, 200), (200,  50, 255), (255, 255,  80),
]


# ---------------------------------------------------------------------------
# Gemini — analyse sémantique profonde (upload vidéo + 3 appels)
# ---------------------------------------------------------------------------

def _parse_json_response(raw: str) -> any:
    """Parse JSON from Gemini response, strips markdown fences if needed."""
    import re
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r'(\{.*\}|\[.*\])', raw, re.DOTALL)
        if m:
            return json.loads(m.group())
        raise ValueError(f"Response non-parseable:\n{raw[:500]}")


def _upload_video(client, video_path: str) -> any:
    """Upload video to Gemini Files API and wait for processing."""
    import google.genai as genai

    print(f"[GEMINI] Upload de la vidéo ({Path(video_path).stat().st_size // 1_000_000} MB) ...")
    t0 = time.time()
    video_file = client.files.upload(
        file=video_path,
        config={"mime_type": "video/mp4"},
    )
    print(f"[GEMINI] Upload terminé en {time.time()-t0:.1f}s  →  {video_file.name}")

    print("[GEMINI] Attente du traitement vidéo par Gemini ...")
    while True:
        video_file = client.files.get(name=video_file.name)
        state = str(video_file.state)
        if "ACTIVE" in state:
            print(f"[GEMINI] Vidéo prête ({time.time()-t0:.1f}s)")
            break
        if "FAILED" in state:
            raise RuntimeError(f"Gemini file processing failed: {video_file.state}")
        print(f"[GEMINI]   ... encore en traitement ({state}) ...")
        time.sleep(4)
    return video_file


def analyze_game_with_video(api_key: str, video_path: str) -> dict:
    """
    Analyse complète du jeu via 3 appels Gemini avec la vidéo uploadée.
    Retourne un dict avec: game_meta, vocab, temporal_events, key_frame_indices.
    """
    import google.genai as genai
    from google.genai import types

    client = genai.Client(api_key=api_key)

    # --- Upload vidéo une seule fois, réutilisée pour les 3 appels ---
    video_file = _upload_video(client, video_path)
    video_part = types.Part.from_uri(
        file_uri=video_file.uri,
        mime_type="video/mp4",
    )

    # ----------------------------------------------------------------
    # APPEL 1 — Compréhension du jeu
    # ----------------------------------------------------------------
    print("\n[GEMINI] Appel 1/3 : compréhension du jeu ...")
    t1 = time.time()
    prompt_1 = """You are a game reverse-engineering expert. Your output will be used to code a clone of this game from scratch.

Watch this full gameplay advertisement video carefully.

Return a JSON object focused on what matters most for recreating the game. Ignore background art and audio.

{
  "game_meta": {
    "genre": "specific genre (tower defense / physics slingshot / idle / runner / etc.)",
    "core_mechanic": "exact description of the primary player interaction: what gesture, what it triggers, what the goal is",
    "win_condition": "precise win condition visible in the ad",
    "visual_style": "art style in one line: e.g. '2D cartoon, saturated colors, thick black outlines'"
  },
  "interaction_mechanics": {
    "primary_gesture": "tap|drag|swipe|hold|pinch",
    "gesture_description": "step-by-step: where the player touches, direction and duration of movement, what happens on release — include estimated normalized screen coordinates (0.0=left/top, 1.0=right/bottom)",
    "gesture_timing": "typical duration of one interaction in seconds",
    "input_feedback": "what visual feedback confirms the input (trajectory preview, highlight, bounce, etc.)",
    "control_zones": [{"label": "zone name", "region_norm": "x,y,w,h as 0-1 fractions", "role": "what player does here"}]
  },
  "entity_atlas": [
    {
      "name": "unique short name",
      "category": "character|projectile|structure|ui|cursor|effect",
      "visual": "precise: dominant color (hex or name), silhouette shape, outline color, approx size in pixels at 1080p, any animations states (idle/hit/destroyed)",
      "gameplay_role": "exact role in the game loop",
      "destruction_sequence": "if destructible: step-by-step visual states as HP decreases (e.g. 'cracks appear at 70%, turret falls at 50%, wall collapses at 20%'). null if not destructible.",
      "spawn_condition": "when and why it appears",
      "screen_region": "where it lives on screen (normalized region)",
      "is_player_controlled": true
    }
  ],
  "game_rules": {
    "damage_per_hit_estimate": "e.g. '~8% HP per rocket impact'",
    "enemy_fire_rate_sec": "e.g. '~3s between shots'",
    "round_duration_sec": "estimated time to win/lose a round",
    "projectile_physics": "gravity|linear|homing|bounce — describe trajectory shape",
    "difficulty_progression": "what changes as the round progresses"
  },
  "tutorial_flow": [
    {
      "step": 1,
      "time_sec": 0.0,
      "visual_cue": "what appears on screen to guide the player (ghost hand, arrow, highlight, text)",
      "instruction": "what the player is told or shown to do",
      "target_object": "what object the cue points to"
    }
  ]
}

Be precise on coordinates and sizes. Skip background art descriptions entirely.
Respond with ONLY valid JSON, no markdown."""

    resp1 = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=[video_part, types.Part.from_text(text=prompt_1)],
    )
    game_analysis = _parse_json_response(resp1.text)
    print(f"[GEMINI] Appel 1 terminé en {time.time()-t1:.1f}s  "
          f"— {len(game_analysis.get('objects_inventory', []))} objets inventoriés")

    # ----------------------------------------------------------------
    # APPEL 2 — Vocabulaire GroundingDINO optimisé
    # ----------------------------------------------------------------
    print("[GEMINI] Appel 2/3 : vocabulaire GroundingDINO ...")
    t2 = time.time()
    entity_json = json.dumps(game_analysis.get("entity_atlas", []), ensure_ascii=False)
    prompt_2 = f"""You are a computer vision expert specializing in GroundingDINO open-vocabulary detection for mobile game videos.

Entity atlas from this game ad:
{entity_json}

Generate an optimized GroundingDINO detection vocabulary. Priority order:
1. Player cursor / finger / hand (critical for gesture tracking)
2. Main character / player unit
3. Enemies / opponent structures
4. Projectiles
5. UI health bars and progress indicators
6. Everything else

Rules:
- 1-4 words, ideally 2-3
- Color + shape + function: "white ghost hand" > "hand"
- No abstract words, no actions
- ALWAYS include the player cursor/finger as top priority entry

Return a JSON array, max 15 entries:
[
  {{
    "label": "color + shape + role label",
    "aliases": ["alt 1", "alt 2"],
    "visual_description": "what the detector sees: shape, color, texture, contrast with background, approximate screen size",
    "is_cursor": false,
    "priority": 1,
    "detection_difficulty": "easy|medium|hard",
    "expected_screen_region": "region as top-left/center/etc or 'follows_gesture'",
    "appears_in_pct_of_frames": "e.g. '60%'",
    "color_dominant": "color name",
    "shape_dominant": "geometric shape"
  }}
]

Respond with ONLY valid JSON array, no markdown."""

    resp2 = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=[video_part, types.Part.from_text(text=prompt_2)],
    )
    vocab = _parse_json_response(resp2.text)
    print(f"[GEMINI] Appel 2 terminé en {time.time()-t2:.1f}s  — {len(vocab)} labels DINO générés")

    # ----------------------------------------------------------------
    # APPEL 3 — Timeline et moments-clés
    # ----------------------------------------------------------------
    print("[GEMINI] Appel 3/3 : timeline et moments-clés ...")
    t3 = time.time()

    # Get video duration
    cap = cv2.VideoCapture(video_path)
    fps_vid   = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n_frames  = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    duration  = n_frames / fps_vid

    prompt_3 = f"""Watch this video one more time. It is {duration:.1f}s long ({n_frames} frames at {fps_vid:.0f}fps).

Extract precise mechanical and visual events. Focus on what a developer needs to recreate this game.
Ignore background art changes. Ignore audio.

Return a JSON object:
{{
  "gesture_sequences": [
    {{
      "time_sec": 0.0,
      "duration_sec": 0.8,
      "gesture_type": "drag|tap|swipe|hold",
      "start_pos_norm": [0.33, 0.46],
      "end_pos_norm": [0.63, 0.77],
      "triggered_event": "what happened as a result of this gesture",
      "visual_feedback": "trajectory line, ghost arrow, highlight, etc."
    }}
  ],
  "camera_events": [
    {{
      "time_sec": 0.0,
      "type": "cut|zoom_in|zoom_out|pan|shake",
      "duration_sec": 0.3,
      "trigger": "what caused this camera event"
    }}
  ],
  "destruction_sequence": [
    {{
      "object": "castle / enemy name",
      "time_sec": 0.0,
      "hp_pct": 100,
      "visual_state": "what it looks like at this HP level"
    }}
  ],
  "key_moments": [
    {{
      "time_sec": 5.2,
      "frame_index": 312,
      "event_type": "first_gesture|enemy_spawn|projectile_hit|destruction|tutorial_step|level_complete|ad_hook",
      "description": "precise description of what happens mechanically",
      "objects_involved": ["..."]
    }}
  ],
  "game_rhythm": {{
    "avg_interaction_interval_sec": 3.0,
    "projectile_travel_time_sec": 0.5,
    "enemy_spawn_interval_sec": 5.0,
    "round_total_duration_sec": {duration:.1f}
  }}
}}

Aim for all gesture sequences visible, all camera events, and 6-10 key_moments.
Respond with ONLY valid JSON, no markdown."""

    resp3 = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=[video_part, types.Part.from_text(text=prompt_3)],
    )
    temporal = _parse_json_response(resp3.text)
    print(f"[GEMINI] Appel 3 terminé en {time.time()-t3:.1f}s  "
          f"— {len(temporal.get('timeline', []))} events, "
          f"{len(temporal.get('key_moments', []))} moments-clés")

    # Extract key frame indices from moments
    key_frame_indices = [
        int(km.get("frame_index", km.get("time_sec", 0) * fps_vid))
        for km in temporal.get("key_moments", [])
    ]

    # Clean up uploaded file
    try:
        client.files.delete(name=video_file.name)
        print(f"[GEMINI] Fichier uploadé supprimé : {video_file.name}")
    except Exception:
        pass

    return {
        "game_analysis":      game_analysis,
        "vocab":              vocab,
        "temporal":           temporal,
        "key_frame_indices":  key_frame_indices,
    }


def analyze_frames_batch(api_key: str, video_path: str,
                         frame_step_sec: float = 0.5,
                         batch_size: int = 8,
                         vocab: list[dict] | None = None) -> list[dict]:
    """
    Analyse sémantique frame par frame via Gemini.
    Envoie des batches de `batch_size` frames toutes les `frame_step_sec` secondes.
    Retourne une liste de dicts par frame analysée.
    """
    import google.genai as genai
    from google.genai import types

    client  = genai.Client(api_key=api_key)
    cap     = cv2.VideoCapture(video_path)
    fps     = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n_total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    step    = max(1, int(fps * frame_step_sec))

    # Construire la liste des frames à analyser
    indices = list(range(0, n_total, step))
    print(f"[GEMINI-FRAMES] {len(indices)} frames à analyser "
          f"(toutes les {frame_step_sec}s, step={step})")

    # Contexte vocab pour guider Gemini
    vocab_context = ""
    if vocab:
        labels = [v["label"] for v in vocab]
        vocab_context = f"\nKnown objects in this game: {', '.join(labels)}."

    results = []
    t0 = time.time()

    for batch_start in range(0, len(indices), batch_size):
        batch_indices = indices[batch_start: batch_start + batch_size]
        frames_info   = []
        parts         = []

        for idx in batch_indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ret, frame = cap.read()
            if not ret:
                continue
            ts = round(idx / fps, 2)
            frames_info.append({"frame_index": idx, "timestamp_sec": ts})
            _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
            parts.append(types.Part.from_bytes(
                data=buf.tobytes(), mime_type="image/jpeg"
            ))

        if not frames_info:
            continue

        time_list = "\n".join(
            f"Frame {i+1} — t={fi['timestamp_sec']}s (frame #{fi['frame_index']})"
            for i, fi in enumerate(frames_info)
        )
        prompt = f"""You are analyzing frames from a mobile game ad to help a developer recreate this game.{vocab_context}
Focus on mechanics, gestures, and entity states. Ignore background art.

{time_list}

For EACH frame, return one JSON entry:
[
  {{
    "frame_index": 0,
    "timestamp_sec": 0.0,
    "game_state": "tutorial|gameplay|action|transition|result|ad_hook",
    "camera_event": "static|cut|zoom_in|zoom_out|pan|shake — null if static",
    "cursor": {{
      "visible": true,
      "position_norm": [0.33, 0.46],
      "gesture_phase": "idle|drag_start|dragging|drag_release|tap",
      "drag_vector_norm": [0.10, 0.15]
    }},
    "active_entities": [
      {{
        "name": "entity name from vocabulary",
        "position_norm": [0.5, 0.5],
        "health_state": "full|damaged|critical|destroyed — null if not applicable",
        "action": "idle|moving|attacking|spawning|dying|exploding",
        "notable_change": "null or description of a state change in this specific frame"
      }}
    ],
    "ui_visible": ["health bar", "score", "etc. — only what's actually visible"],
    "key_event": null,
    "key_event_desc": null
  }}
]

Rules:
- cursor.visible=false → omit cursor block entirely
- key_event: fill only when something mechanically significant happens (first touch, projectile fires, hit, destruction step, tutorial cue appears)
- Skip inactive entities
- Return ONLY a valid JSON array with exactly {len(frames_info)} entries. No markdown."""

        parts.append(types.Part.from_text(text=prompt))

        try:
            resp  = client.models.generate_content(model=GEMINI_MODEL, contents=parts)
            batch_results = _parse_json_response(resp.text)
            # Patch frame_index/timestamp from our ground truth
            for i, r in enumerate(batch_results):
                if i < len(frames_info):
                    r["frame_index"]   = frames_info[i]["frame_index"]
                    r["timestamp_sec"] = frames_info[i]["timestamp_sec"]
            results.extend(batch_results)
        except Exception as e:
            print(f"[GEMINI-FRAMES] Erreur batch {batch_start//batch_size}: {e}")
            # Fallback: ajouter des entrées vides pour ne pas perdre la synchro
            for fi in frames_info:
                results.append({"frame_index": fi["frame_index"],
                                 "timestamp_sec": fi["timestamp_sec"],
                                 "error": str(e)})

        done = min(batch_start + batch_size, len(indices))
        elapsed = time.time() - t0
        print(f"  [GEMINI-FRAMES] {done}/{len(indices)} frames  "
              f"{elapsed:.0f}s  ({done/elapsed:.1f} frames/s)")

    cap.release()
    results.sort(key=lambda r: r.get("frame_index", 0))
    return results


# ---------------------------------------------------------------------------
# GroundingDINO — détection guidée par texte
# ---------------------------------------------------------------------------

def _make_transform(imgsz: int = 480) -> T.Compose:
    return T.Compose([
        T.RandomResize([imgsz], max_size=imgsz * 4 // 3),
        T.ToTensor(),
        T.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
    ])


def frame_to_tensor(frame_bgr: np.ndarray, transform: T.Compose) -> torch.Tensor:
    pil = Image.fromarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
    tensor, _ = transform(pil, None)
    return tensor


def build_caption(labels: list[str]) -> str:
    """GroundingDINO attend 'label1 . label2 . label3 .'"""
    return " . ".join(labels) + " ."


def pick_device() -> str:
    if torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def detect_frame(model, tensor: torch.Tensor, caption: str,
                 box_thresh: float, text_thresh: float, device: str,
                 orig_w: int, orig_h: int) -> list[dict]:
    """Retourne une liste d'objets détectés pour cette frame."""
    from groundingdino.util.inference import predict

    boxes, logits, phrases = predict(
        model=model,
        image=tensor,
        caption=caption,
        box_threshold=box_thresh,
        text_threshold=text_thresh,
        device=device,
    )

    objects = []
    if len(boxes) == 0:
        return objects

    # boxes sont en (cx, cy, w, h) normalisées [0,1]
    boxes_np = boxes.cpu().numpy()
    scores   = logits.cpu().numpy()

    for i, (box, score, phrase) in enumerate(zip(boxes_np, scores, phrases)):
        cx, cy, bw, bh = box
        x1 = int((cx - bw / 2) * orig_w)
        y1 = int((cy - bh / 2) * orig_h)
        x2 = int((cx + bw / 2) * orig_w)
        y2 = int((cy + bh / 2) * orig_h)
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(orig_w, x2), min(orig_h, y2)
        w_, h_ = x2 - x1, y2 - y1
        if w_ < 2 or h_ < 2:
            continue
        objects.append({
            "object_id": i,
            "prompt":    phrase,
            "score":     round(float(score), 4),
            "bbox":      {"x": x1, "y": y1, "w": w_, "h": h_},
            "centroid":  {"x": round((x1 + x2) / 2, 2), "y": round((y1 + y2) / 2, 2)},
            "area_px":   w_ * h_,
        })

    return objects


# ---------------------------------------------------------------------------
# Visualisation
# ---------------------------------------------------------------------------

def color_for_phrase(phrase: str, phrase_to_color: dict) -> tuple:
    if phrase not in phrase_to_color:
        idx = len(phrase_to_color) % len(PALETTE)
        phrase_to_color[phrase] = PALETTE[idx]
    return phrase_to_color[phrase]


def draw_frame(frame: np.ndarray, objects: list, phrase_to_color: dict) -> np.ndarray:
    overlay = frame.copy()
    for obj in objects:
        color = color_for_phrase(obj["prompt"], phrase_to_color)
        bb = obj["bbox"]
        x, y, w, h = bb["x"], bb["y"], bb["w"], bb["h"]

        roi = overlay[y:y+h, x:x+w]
        if roi.size > 0:
            colored = np.full_like(roi, color, dtype=np.uint8)
            cv2.addWeighted(colored, 0.30, roi, 0.70, 0, roi)
            overlay[y:y+h, x:x+w] = roi

        cv2.rectangle(overlay, (x, y), (x + w, y + h), color, 2)
        tag = f"{obj['prompt']}  {obj['score']:.2f}"
        (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
        cv2.rectangle(overlay, (x, y - th - 6), (x + tw + 4, y), color, -1)
        cv2.putText(overlay, tag, (x + 2, y - 4),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)

        c = obj["centroid"]
        cv2.circle(overlay, (int(c["x"]), int(c["y"])), 5, color, -1)

    return overlay


# ---------------------------------------------------------------------------
# Post-processing : NMS cross-catégorie + filtre de stabilité temporelle
# ---------------------------------------------------------------------------

def iou_bbox(a: dict, b: dict) -> float:
    ax1, ay1 = a["x"], a["y"]
    ax2, ay2 = ax1 + a["w"], ay1 + a["h"]
    bx1, by1 = b["x"], b["y"]
    bx2, by2 = bx1 + b["w"], by1 + b["h"]
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if inter == 0:
        return 0.0
    union = (ax2-ax1)*(ay2-ay1) + (bx2-bx1)*(by2-by1) - inter
    return inter / union if union > 0 else 0.0


def cross_nms(objects: list, iou_thresh: float = 0.50) -> list:
    """Supprime les bboxes qui se chevauchent trop — garde le score le plus élevé."""
    sorted_objs = sorted(objects, key=lambda x: x["score"], reverse=True)
    keep = []
    for obj in sorted_objs:
        if all(iou_bbox(obj["bbox"], k["bbox"]) < iou_thresh for k in keep):
            keep.append(obj)
    return keep


class TemporalTracker:
    """
    Garde uniquement les détections stables sur >= min_frames consécutives.
    Utilise IoU pour faire correspondre les détections entre frames.
    """
    def __init__(self, min_frames: int = 3, iou_thresh: float = 0.30,
                 max_missing: int = 2):
        self.min_frames  = min_frames
        self.iou_thresh  = iou_thresh
        self.max_missing = max_missing
        self._tracks: dict[int, dict] = {}   # track_id → state
        self._next_id = 0

    def update(self, objects: list) -> list:
        """Retourne seulement les détections qui appartiennent à une piste stable."""
        # Marquer toutes les pistes existantes comme non-matchées
        for t in self._tracks.values():
            t["matched"] = False

        # Assigner chaque détection à la piste la plus proche
        for obj in objects:
            best_tid, best_iou = None, self.iou_thresh
            for tid, t in self._tracks.items():
                if t["matched"]:
                    continue
                iou = iou_bbox(obj["bbox"], t["last_bbox"])
                if iou > best_iou:
                    best_iou, best_tid = iou, tid

            if best_tid is not None:
                t = self._tracks[best_tid]
                t["count"]     += 1
                t["missing"]    = 0
                t["matched"]    = True
                t["last_bbox"]  = obj["bbox"]
                obj["track_id"] = best_tid
                obj["track_age"]= t["count"]
            else:
                # Nouvelle piste
                tid = self._next_id; self._next_id += 1
                self._tracks[tid] = {
                    "count": 1, "missing": 0, "matched": True,
                    "last_bbox": obj["bbox"],
                }
                obj["track_id"]  = tid
                obj["track_age"] = 1

        # Incrémenter les pistes non-matchées ou les supprimer
        dead = [tid for tid, t in self._tracks.items()
                if not t["matched"] and t["missing"] >= self.max_missing]
        for tid in dead:
            del self._tracks[tid]
        for t in self._tracks.values():
            if not t["matched"]:
                t["missing"] += 1

        # Ne retourner que les pistes suffisamment stables
        return [o for o in objects if o.get("track_age", 0) >= self.min_frames]


# ---------------------------------------------------------------------------
# Pipeline principal
# ---------------------------------------------------------------------------

def save_json(path: Path, data: dict | list):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print(f"  → JSON sauvegardé : {path}")


def save_sample_frames(frames_bgr: list[np.ndarray], out_dir: Path, stem: str):
    """Sauvegarde les frames clés envoyées à Gemini en JPEG pour inspection."""
    frames_dir = out_dir / f"{stem}_gemini_frames"
    frames_dir.mkdir(exist_ok=True)
    for i, f in enumerate(frames_bgr):
        cv2.imwrite(str(frames_dir / f"frame_{i:02d}.jpg"), f)
    print(f"  → {len(frames_bgr)} frames clés Gemini → {frames_dir}/")


_CURSOR_KEYWORDS = {"finger", "hand", "cursor", "tap", "pointer", "ghost", "drag"}


def _is_cursor(prompt: str) -> bool:
    p = prompt.lower()
    return any(kw in p for kw in _CURSOR_KEYWORDS)


def _extract_insights(json_frames: list, fps: float, width: int, height: int) -> dict:
    """
    Post-processing parcimonieux sur les frames DINO :
    - Gesture sequences  : trajectoire curseur → vecteurs drag
    - Camera events      : transitions détectées via scene_flow
    - Key events         : apparitions/disparitions significatives, spikes de flow
    - Entity timeline    : première/dernière frame par label
    """
    FLOW_SPIKE   = 8.0   # scene_flow above this → camera event candidate
    FLOW_CUT     = 20.0  # scene_flow above this → hard cut
    CURSOR_GAP   = 8     # max frame gap to keep a cursor sequence continuous

    # ---- 1. Cursor gesture sequences ----
    cursor_tracks: dict[int, list] = {}  # track_id → [{"ts", "cx_n", "cy_n"}]

    for f in json_frames:
        ts = f["timestamp_ms"] / 1000.0
        for obj in f.get("objects", []):
            if not _is_cursor(obj["prompt"]):
                continue
            tid = obj.get("track_id", obj["object_id"])
            cx_n = round(obj["centroid"]["x"] / width, 3)
            cy_n = round(obj["centroid"]["y"] / height, 3)
            cursor_tracks.setdefault(tid, []).append({
                "frame_id": f["frame_id"], "ts": ts,
                "cx_n": cx_n, "cy_n": cy_n,
            })

    gesture_sequences = []
    for tid, pts in cursor_tracks.items():
        if len(pts) < 2:
            continue
        # Split into continuous segments (gap > CURSOR_GAP frames)
        segments, seg = [], [pts[0]]
        for p in pts[1:]:
            if p["frame_id"] - seg[-1]["frame_id"] > CURSOR_GAP:
                segments.append(seg); seg = []
            seg.append(p)
        segments.append(seg)

        for seg in segments:
            if len(seg) < 2:
                continue
            start, end = seg[0], seg[-1]
            dx = round(end["cx_n"] - start["cx_n"], 3)
            dy = round(end["cy_n"] - start["cy_n"], 3)
            dist = round((dx**2 + dy**2) ** 0.5, 3)
            gesture_type = "tap" if dist < 0.03 else "drag"
            gesture_sequences.append({
                "track_id":       tid,
                "start_time_sec": round(start["ts"], 2),
                "end_time_sec":   round(end["ts"], 2),
                "duration_sec":   round(end["ts"] - start["ts"], 2),
                "gesture_type":   gesture_type,
                "start_pos_norm": [start["cx_n"], start["cy_n"]],
                "end_pos_norm":   [end["cx_n"], end["cy_n"]],
                "delta_norm":     [dx, dy],
                "travel_distance_norm": dist,
                "point_count":    len(seg),
            })

    # ---- 2. Camera events (scene_flow spikes) ----
    camera_events = []
    prev_flow = None
    for f in json_frames:
        sf = f.get("scene_flow_magnitude")
        if sf is None:
            prev_flow = sf; continue
        ts = f["timestamp_ms"] / 1000.0
        if sf > FLOW_CUT:
            camera_events.append({"time_sec": round(ts, 2), "type": "cut_or_hard_transition", "flow_magnitude": sf})
        elif sf > FLOW_SPIKE and (prev_flow is None or prev_flow < FLOW_SPIKE):
            camera_events.append({"time_sec": round(ts, 2), "type": "motion_spike", "flow_magnitude": sf})
        prev_flow = sf

    # ---- 3. Key events : object appearances / disappearances ----
    seen_labels: set  = set()
    last_seen: dict   = {}  # label → last frame_id
    key_events = []

    for f in json_frames:
        active = {obj["prompt"] for obj in f.get("objects", [])}
        ts = f["timestamp_ms"] / 1000.0

        for label in active - seen_labels:
            key_events.append({
                "time_sec": round(ts, 2), "frame_id": f["frame_id"],
                "event": "first_appearance", "label": label,
            })
            seen_labels.add(label)

        for label in last_seen:
            if label not in active and f["frame_id"] - last_seen[label] <= 4:
                key_events.append({
                    "time_sec": round(ts, 2), "frame_id": f["frame_id"],
                    "event": "disappearance", "label": label,
                })

        for label in active:
            last_seen[label] = f["frame_id"]

    # ---- 4. Entity timeline ----
    entity_timeline: dict = {}
    for f in json_frames:
        ts = f["timestamp_ms"] / 1000.0
        for obj in f.get("objects", []):
            lbl = obj["prompt"]
            if lbl not in entity_timeline:
                entity_timeline[lbl] = {"first_sec": round(ts, 2), "last_sec": round(ts, 2), "frame_count": 0}
            entity_timeline[lbl]["last_sec"]    = round(ts, 2)
            entity_timeline[lbl]["frame_count"] += 1

    return {
        "gesture_sequences": sorted(gesture_sequences, key=lambda x: x["start_time_sec"]),
        "camera_events":     sorted(camera_events,     key=lambda x: x["time_sec"]),
        "key_events":        sorted(key_events,        key=lambda x: x["time_sec"]),
        "entity_timeline":   entity_timeline,
    }


def run(video_path: str, output_dir: str = "outputs",
        vocab_override: list[str] | None = None,
        box_thresh: float = 0.45,
        text_thresh: float = 0.40,
        skip: int = 4,
        imgsz: int = 480,
        gemini_frame_step: float = 0.5,
        no_gemini_frames: bool = False,
        no_raft: bool = False,
        nms_iou: float = 0.50,
        min_track_frames: int = 3,
        gemini_json: str | None = None):

    from groundingdino.util.inference import load_model

    video_path = Path(video_path)
    out_dir    = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = video_path.stem

    # output paths — one per stage
    out_gemini_json  = out_dir / f"{stem}_1_gemini_vocab.json"
    out_dino_video   = out_dir / f"{stem}_2_grounding.mp4"
    out_dino_json    = out_dir / f"{stem}_2_grounding.json"
    assets_dir       = Path("output-assets") / stem
    assets_dir.mkdir(parents=True, exist_ok=True)
    print(f"[ASSETS] Crops sauvegardés dans : {assets_dir}/")
    _saved_tracks: set = set()  # (prompt, track_id) déjà sauvegardés

    cap      = cv2.VideoCapture(str(video_path))
    fps      = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width    = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height   = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    print(f"[PIPELINE] {video_path.name}  {width}x{height} @ {fps:.1f}fps  ({n_frames} frames)")
    print(f"[PIPELINE] Sorties dans : {out_dir}/\n")

    # ------------------------------------------------------------------
    # ÉTAPE 1 — Gemini : analyse sémantique profonde
    # ------------------------------------------------------------------
    print("=" * 60)
    print("ÉTAPE 1 — Gemini : analyse sémantique profonde (vidéo entière)")
    print("=" * 60)

    if vocab_override:
        vocab = [{"label": v, "aliases": [], "priority": 1, "visual_description": ""} for v in vocab_override]
        gemini_full = {"vocab": vocab, "game_analysis": {}, "temporal": {}, "key_frame_indices": []}
        print(f"[GEMINI] Vocabulaire fourni manuellement : {vocab_override}")
    elif gemini_json or out_gemini_json.exists():
        src = Path(gemini_json) if gemini_json else out_gemini_json
        with open(src) as f:
            gemini_full = json.load(f)
        vocab = gemini_full.get("vocab", [])
        print(f"[GEMINI] JSON existant chargé depuis {src}  ({len(vocab)} labels, aucun appel API)")
    else:
        api_key = _require_api_key()
        t_gem = time.time()
        gemini_full = analyze_game_with_video(api_key, str(video_path))
        vocab = gemini_full["vocab"]
        print(f"\n[GEMINI] Analyse complète terminée en {time.time()-t_gem:.1f}s")

    print(f"\n[GEMINI] {len(vocab)} labels DINO générés :")
    for v in vocab:
        aliases = v.get("aliases", [])
        diff    = v.get("detection_difficulty", "?")
        pct     = v.get("appears_in_pct_of_frames", "?")
        print(f"  • [p{v.get('priority','-')}|{diff}|{pct}frames] {v['label']!r}"
              f"  aliases={aliases}  — {v.get('visual_description','')[:70]}")

    # Sauvegarde enrichie
    gemini_output = {
        "model":              GEMINI_MODEL,
        "source":             str(video_path),
        "vocab":              vocab,
        "labels":             [v["label"] for v in vocab],
        "game_analysis":      gemini_full.get("game_analysis", {}),
        "temporal":           gemini_full.get("temporal", {}),
        "key_frame_indices":  gemini_full.get("key_frame_indices", []),
    }
    save_json(out_gemini_json, gemini_output)

    # Build DINO caption: primary label + best alias for priority 1-2 objects
    # GroundingDINO handles ~15-20 terms well; beyond that precision drops
    dino_terms = []
    for v in vocab:
        if len(dino_terms) >= 18:
            break
        dino_terms.append(v["label"])
        aliases = v.get("aliases", [])
        if aliases and v.get("priority", 3) <= 2 and len(dino_terms) < 17:
            dino_terms.append(aliases[0])

    caption = build_caption(dino_terms)
    print(f"\n[DINO] Caption construite ({len(dino_terms)} termes) : {caption!r}")

    # ------------------------------------------------------------------
    # ÉTAPE 1.5 — Gemini : sémantique frame par frame
    # ------------------------------------------------------------------
    out_gemini_frames_json = out_dir / f"{stem}_1b_gemini_frames.json"
    gemini_frame_index: dict = {}   # frame_index → annotation

    if not no_gemini_frames and not vocab_override:
        if out_gemini_frames_json.exists():
            print(f"\n[GEMINI-FRAMES] Annotations existantes : {out_gemini_frames_json.name}")
            with open(out_gemini_frames_json) as f:
                frame_list = json.load(f)
        else:
            print("\n" + "=" * 60)
            print(f"ÉTAPE 1.5 — Gemini : sémantique frame par frame (step={gemini_frame_step}s)")
            print("=" * 60)
            t_gf = time.time()
            frame_list = analyze_frames_batch(
                api_key if not vocab_override else _require_api_key(),
                str(video_path),
                frame_step_sec=gemini_frame_step,
                batch_size=8,
                vocab=vocab,
            )
            save_json(out_gemini_frames_json, frame_list)
            print(f"[GEMINI-FRAMES] {len(frame_list)} frames annotées en {time.time()-t_gf:.1f}s")
        for ann in frame_list:
            gemini_frame_index[ann["frame_index"]] = ann
        print(f"[GEMINI-FRAMES] {len(gemini_frame_index)} annotations chargées")

    # ------------------------------------------------------------------
    # ÉTAPE 2 — GroundingDINO : détection frame par frame
    # ------------------------------------------------------------------
    print("\n" + "=" * 60)
    print("ÉTAPE 2 — GroundingDINO : détection guidée par texte")
    print("=" * 60)

    device = pick_device()
    transform = _make_transform(imgsz)
    print(f"[DINO] Device : {device}  |  box_thresh : {box_thresh}  |  skip : {skip}  |  imgsz : {imgsz}")
    print("[DINO] Chargement du modèle ...")
    model = load_model(GDINO_CONFIG, GDINO_WEIGHTS, device=device)
    model.eval()
    print("[DINO] Modèle chargé.")

    # ------------------------------------------------------------------
    # ÉTAPE 3 — RAFT : optical flow
    # ------------------------------------------------------------------
    raft_model = None
    raft_h = raft_w = 0
    FLOW_SCALE = 0.25

    if not no_raft:
        from torchvision.models.optical_flow import raft_small, Raft_Small_Weights
        print("[RAFT] Chargement raft_small ...")
        raft_model = raft_small(weights=Raft_Small_Weights.DEFAULT, progress=False)
        raft_model.eval()
        rh = int(height * FLOW_SCALE)
        rw = int(width  * FLOW_SCALE)
        raft_h = (rh + 7) // 8 * 8
        raft_w = (rw + 7) // 8 * 8
        print(f"[RAFT] Résolution flow : {raft_w}x{raft_h}")

    def _frame_to_raft_tensor(f):
        rgb = cv2.cvtColor(f, cv2.COLOR_BGR2RGB)
        rgb = cv2.resize(rgb, (raft_w, raft_h))
        t = torch.from_numpy(rgb).permute(2, 0, 1).float() / 127.5 - 1.0
        return t.unsqueeze(0)

    def _flow_for_bbox(flow_np, x, y, w_, h_):
        sx = int(x * raft_w / width);   sw = max(1, int(w_ * raft_w / width))
        sy = int(y * raft_h / height);  sh = max(1, int(h_ * raft_h / height))
        roi = flow_np[sy:sy+sh, sx:sx+sw]
        if roi.size == 0:
            return {"magnitude": 0.0, "direction_deg": 0.0, "dx": 0.0, "dy": 0.0}
        mag = float(np.sqrt(roi[..., 0]**2 + roi[..., 1]**2).mean())
        dx, dy = float(roi[..., 0].mean()), float(roi[..., 1].mean())
        return {"magnitude": round(mag, 2),
                "direction_deg": round(float(np.degrees(np.arctan2(-dy, dx))), 1),
                "dx": round(dx, 2), "dy": round(dy, 2)}

    out_fps = fps / skip if skip > 1 else fps
    fourcc  = cv2.VideoWriter_fourcc(*"mp4v")
    writer  = cv2.VideoWriter(str(out_dino_video), fourcc, out_fps, (width, height))

    phrase_to_color: dict = {}
    json_frames = []
    t0 = time.time()
    total_to_process = (n_frames + skip - 1) // skip
    prev_raft_tensor = None

    cap = cv2.VideoCapture(str(video_path))
    fidx = 0
    frame_written = 0

    print(f"[DINO] Inférence : {total_to_process} frames (skip={skip}) ...")
    with torch.no_grad():
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            if fidx % skip != 0:
                fidx += 1
                continue

            # ---- GroundingDINO ----
            tensor  = frame_to_tensor(frame, transform)
            objects = detect_frame(
                model, tensor, caption, box_thresh, text_thresh,
                device, width, height
            )

            # ---- RAFT optical flow ----
            flow_np  = None
            scene_flow = None
            if raft_model is not None:
                curr_tensor = _frame_to_raft_tensor(frame)
                if prev_raft_tensor is not None:
                    flow_pred = raft_model(prev_raft_tensor, curr_tensor, num_flow_updates=4)
                    flow_np   = flow_pred[-1].squeeze(0).permute(1, 2, 0).numpy()
                    mag_map   = np.sqrt(flow_np[..., 0]**2 + flow_np[..., 1]**2)
                    scene_flow = round(float(mag_map.mean()), 2)
                    for obj in objects:
                        bb = obj["bbox"]
                        obj["flow"] = _flow_for_bbox(flow_np, bb["x"], bb["y"], bb["w"], bb["h"])
                prev_raft_tensor = curr_tensor

            # ---- Sauvegarde des crops dans output-assets ----
            for obj in objects:
                tid = obj.get("track_id", obj["object_id"])
                key = (obj["prompt"], tid)
                if key not in _saved_tracks:
                    _saved_tracks.add(key)
                    bb = obj["bbox"]
                    x, y, w_, h_ = bb["x"], bb["y"], bb["w"], bb["h"]
                    crop = frame[y:y+h_, x:x+w_]
                    if crop.size > 0:
                        label_safe = obj["prompt"].replace(" ", "_")
                        fname = assets_dir / f"{label_safe}_t{tid}_f{fidx}.jpg"
                        cv2.imwrite(str(fname), crop)

            # ---- Annotation vidéo ----
            annotated = draw_frame(frame, objects, phrase_to_color)

            # Dessiner les flèches de flow sur les centroïdes
            if flow_np is not None:
                for obj in objects:
                    f = obj.get("flow")
                    if f and f["magnitude"] > 1.5:
                        c = obj["centroid"]
                        color = phrase_to_color.get(obj["prompt"], (255, 255, 255))
                        mag = (f["dx"]**2 + f["dy"]**2) ** 0.5
                        sc  = min(40.0, max(8.0, mag * 3))
                        ex  = int(c["x"] + f["dx"] / max(mag, 0.01) * sc)
                        ey  = int(c["y"] + f["dy"] / max(mag, 0.01) * sc)
                        cv2.arrowedLine(annotated,
                                        (int(c["x"]), int(c["y"])), (ex, ey),
                                        color, 2, tipLength=0.35)

            writer.write(annotated)

            # ---- Gemini frame annotation la plus proche ----
            gemini_ann = None
            if gemini_frame_index:
                closest = min(gemini_frame_index, key=lambda k: abs(k - fidx))
                if abs(closest - fidx) <= skip * 3:
                    gemini_ann = gemini_frame_index[closest]

            json_frames.append({
                "frame_id":             fidx,
                "timestamp_ms":         round(fidx / fps * 1000, 2),
                "object_count":         len(objects),
                "scene_flow_magnitude": scene_flow,
                "objects":              objects,
                "gemini":               gemini_ann,
            })

            frame_written += 1
            if frame_written % 50 == 0 or frame_written == 1:
                pct      = fidx / n_frames * 100 if n_frames else 0
                elapsed  = time.time() - t0
                fps_proc = frame_written / elapsed if elapsed > 0 else 0
                remaining = (total_to_process - frame_written) / fps_proc if fps_proc > 0 else 0
                obj_labels = list({o["prompt"] for o in objects})[:4]
                flow_str = f"  flow={scene_flow:.1f}" if scene_flow is not None else ""
                print(f"  [{frame_written:4d}/{total_to_process}] {pct:5.1f}%  "
                      f"{fps_proc:.2f} fps  ETA={remaining:.0f}s  "
                      f"objs={len(objects)} {obj_labels}{flow_str}")

            fidx += 1

    cap.release()
    writer.release()

    dino_output = {
        "source":         str(video_path),
        "fps":            fps,
        "resolution":     {"width": width, "height": height},
        "caption":        caption,
        "gemini_vocab":   gemini_output,
        "box_threshold":  box_thresh,
        "text_threshold": text_thresh,
        "skip":           skip,
        "total_frames":   fidx,
        "frames":         json_frames,
    }
    save_json(out_dino_json, dino_output)

    # ---- Post-processing : insights parcimonieux ----
    out_insights_json = out_dir / f"{stem}_3_insights.json"
    insights = _extract_insights(json_frames, fps, width, height)
    save_json(out_insights_json, insights)
    print(f"\n[INSIGHTS] {len(insights['gesture_sequences'])} gestes  "
          f"| {len(insights['camera_events'])} transitions caméra  "
          f"| {len(insights['key_events'])} événements-clés")

    print("\n" + "=" * 60)
    print("RÉSUMÉ DES SORTIES")
    print("=" * 60)
    print(f"  [1]   Gemini vocab JSON      → {out_gemini_json}")
    if not no_gemini_frames and not vocab_override:
        print(f"  [1.5] Gemini frames JSON     → {out_gemini_frames_json}")
    print(f"  [2+3] GroundingDINO+RAFT MP4 → {out_dino_video}")
    print(f"  [2+3] GroundingDINO+RAFT JSON→ {out_dino_json}")
    print(f"  [3]   Insights parcimonieux  → {out_insights_json}")
    game_meta = gemini_full.get("game_analysis", {}).get("game_meta", {})
    if game_meta:
        print(f"\n  Jeu : {game_meta.get('genre','?')}  |  {game_meta.get('core_mechanic','')[:80]}")

    print(f"\n  Temps total : {time.time()-t0:.1f}s")
    return {
        "gemini_json":        str(out_gemini_json),
        "gemini_frames_json": str(out_gemini_frames_json),
        "dino_video":         str(out_dino_video),
        "dino_json":          str(out_dino_json),
        "insights_json":      str(out_insights_json),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--video",         default="videos/B01.mp4")
    parser.add_argument("--output-dir",    default="outputs")
    parser.add_argument("--vocab",         nargs="+", default=None,
                        help="Vocabulaire manuel (bypass Gemini)")
    parser.add_argument("--box-thresh",    type=float, default=0.30,
                        help="Seuil de détection GroundingDINO (défaut 0.30)")
    parser.add_argument("--text-thresh",   type=float, default=0.25)
    parser.add_argument("--skip",               type=int,   default=4,
                        help="Traiter 1 frame sur N (défaut 4, adapté au 60fps)")
    parser.add_argument("--imgsz",              type=int,   default=480,
                        help="Taille d'entrée DINO (défaut 480)")
    parser.add_argument("--no-raft",            action="store_true",
                        help="Désactiver RAFT optical flow")
    parser.add_argument("--no-gemini-frames",   action="store_true",
                        help="Désactiver l'analyse Gemini frame par frame")
    parser.add_argument("--gemini-frame-step",  type=float, default=0.5,
                        help="Intervalle en secondes entre frames Gemini (défaut 0.5s)")
    parser.add_argument("--gemini-json",         default=None,
                        help="Chemin vers un JSON Gemini existant à réutiliser (bypass appel API)")
    args = parser.parse_args()

    run(
        video_path=args.video,
        output_dir=args.output_dir,
        vocab_override=args.vocab,
        box_thresh=args.box_thresh,
        text_thresh=args.text_thresh,
        skip=args.skip,
        imgsz=args.imgsz,
        no_raft=args.no_raft,
        no_gemini_frames=args.no_gemini_frames,
        gemini_frame_step=args.gemini_frame_step,
        gemini_json=args.gemini_json,
    )
