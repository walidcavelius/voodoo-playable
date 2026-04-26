"""
full_pipeline.py — Gemini + YOLO-World + SAM2 + RAFT
------------------------------------------------------
Étape 1 : Gemini 2.5 Pro (vidéo entière uploadée)
          → compréhension du jeu, vocabulaire DINO optimisé, timeline
Étape 2 : YOLO-World + ByteTrack
          → détection guidée par les labels Gemini + tracking
Étape 3 : SAM2-tiny
          → segmentation pixel sur les bboxes YOLO
Étape 4 : RAFT-small
          → optical flow dense (mouvement de scène + objets)

Sorties :
  outputs/<stem>_full.mp4        — vidéo annotée (masks + bboxes + flow arrows)
  outputs/<stem>_full.json       — données frame par frame enrichies
  outputs/<stem>_1_gemini_vocab.json — analyse Gemini complète (réutilisable)

Usage :
    export GEMINI_API_KEY="..."
    python video_understanding/full_pipeline.py --video videos/B01.mp4

    # Bypass Gemini si vocab déjà calculé :
    python video_understanding/full_pipeline.py --video videos/B01.mp4 \\
        --vocab "moving castle" "enemy rocket" "player finger"

    # Sans SAM2 ni RAFT (juste YOLO + Gemini) :
    python video_understanding/full_pipeline.py --video videos/B01.mp4 \\
        --no-sam --no-raft
"""

import argparse
import json
import os
import sys
import time
import warnings
from pathlib import Path

try:
    from dotenv import load_dotenv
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

warnings.filterwarnings("ignore")

from pathlib import Path as _Path
_ROOT      = _Path(__file__).parent.parent
MODEL_YOLO = str(_ROOT / "models" / "yolov8s-worldv2.pt")
MODEL_SAM2 = str(_ROOT / "models" / "sam2_t.pt")
FLOW_SCALE     = 0.25      # RAFT runs at this fraction of original resolution
FLOW_THRESH    = 2.0       # min flow magnitude (px) to draw an arrow

PALETTE = [
    (56, 182, 255), (99, 255, 99), (255, 99, 99), (255, 220, 50),
    (180, 80, 255), (50, 220, 255), (255, 130, 200), (80, 230, 200),
    (255, 160, 50), (50, 255, 200), (200, 50, 255), (255, 255, 80),
]


def pick_device() -> str:
    if torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def color_for(idx: int) -> tuple:
    return PALETTE[int(idx) % len(PALETTE)]


# ---------------------------------------------------------------------------
# RAFT helpers
# ---------------------------------------------------------------------------

def _pad8(h: int, w: int):
    """Return (h_pad, w_pad) padded to next multiple of 8."""
    return (h + 7) // 8 * 8, (w + 7) // 8 * 8


def frame_to_flow_tensor(frame_bgr: np.ndarray, h_pad: int, w_pad: int) -> torch.Tensor:
    rgb  = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    rgb  = cv2.resize(rgb, (w_pad, h_pad))
    t    = torch.from_numpy(rgb).permute(2, 0, 1).float() / 127.5 - 1.0
    return t.unsqueeze(0)   # (1, 3, H, W)


def flow_stats_for_bbox(flow: np.ndarray, x: int, y: int, w: int, h: int,
                        scale: float, orig_h: int, orig_w: int) -> dict:
    """Extract flow magnitude/direction within a scaled bbox."""
    sx = int(x * scale * flow.shape[1] / orig_w)
    sy = int(y * scale * flow.shape[0] / orig_h)
    sw = max(1, int(w * scale * flow.shape[1] / orig_w))
    sh = max(1, int(h * scale * flow.shape[0] / orig_h))
    sx2, sy2 = min(sx + sw, flow.shape[1]), min(sy + sh, flow.shape[0])
    roi = flow[sy:sy2, sx:sx2]
    if roi.size == 0:
        return {"magnitude": 0.0, "direction_deg": 0.0, "dx": 0.0, "dy": 0.0}
    mag = np.sqrt(roi[..., 0]**2 + roi[..., 1]**2)
    mean_dx = float(roi[..., 0].mean())
    mean_dy = float(roi[..., 1].mean())
    return {
        "magnitude":     round(float(mag.mean()), 2),
        "direction_deg": round(float(np.degrees(np.arctan2(-mean_dy, mean_dx))), 1),
        "dx":            round(mean_dx, 2),
        "dy":            round(mean_dy, 2),
    }


# ---------------------------------------------------------------------------
# SAM2 helpers
# ---------------------------------------------------------------------------

def run_sam2(sam_model, frame_bgr: np.ndarray, bboxes: list[list]) -> list | None:
    """Return list of (H,W) bool masks, one per bbox. None if SAM2 unavailable."""
    if sam_model is None or not bboxes:
        return None
    result = sam_model.predict(frame_bgr, bboxes=bboxes, verbose=False)
    if result[0].masks is None:
        return None
    return [m.cpu().numpy().astype(bool) for m in result[0].masks.data]


# ---------------------------------------------------------------------------
# Visualisation
# ---------------------------------------------------------------------------

def draw_mask(frame: np.ndarray, mask: np.ndarray, color: tuple, alpha: float = 0.45):
    overlay = frame.copy()
    overlay[mask] = (
        int(color[0] * alpha + frame[mask][:, 0].mean() * (1 - alpha)),
        int(color[1] * alpha + frame[mask][:, 1].mean() * (1 - alpha)),
        int(color[2] * alpha + frame[mask][:, 2].mean() * (1 - alpha)),
    )
    cv2.addWeighted(overlay, alpha, frame, 1 - alpha, 0, frame)
    # contour
    mask_u8 = mask.astype(np.uint8) * 255
    cnts, _ = cv2.findContours(mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(frame, cnts, -1, color, 2)


def draw_flow_arrow(frame: np.ndarray, cx: int, cy: int, dx: float, dy: float, color: tuple):
    mag = (dx**2 + dy**2) ** 0.5
    if mag < FLOW_THRESH:
        return
    scale = min(30.0, max(8.0, mag * 2))
    ex = int(cx + dx / mag * scale)
    ey = int(cy + dy / mag * scale)
    cv2.arrowedLine(frame, (cx, cy), (ex, ey), color, 2, tipLength=0.35)


def draw_bbox(frame: np.ndarray, obj: dict, color: tuple):
    bb = obj["bbox"]
    x, y, w, h = bb["x"], bb["y"], bb["w"], bb["h"]
    cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
    tag = f"#{obj['object_id']} {obj['prompt']}  {obj['score']:.2f}"
    if obj.get("flow"):
        tag += f"  v={obj['flow']['magnitude']:.1f}px"
    (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.42, 1)
    cv2.rectangle(frame, (x, y - th - 6), (x + tw + 4, y), color, -1)
    cv2.putText(frame, tag, (x + 2, y - 4),
                cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1, cv2.LINE_AA)
    c = obj["centroid"]
    cv2.circle(frame, (int(c["x"]), int(c["y"])), 4, color, -1)


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def run(video_path: str,
        vocab_override: list[str] | None = None,
        output_dir: str     = "outputs",
        conf: float         = 0.10,
        iou: float          = 0.45,
        imgsz: int          = 416,
        model_weights: str  = MODEL_YOLO,
        skip: int           = 2,
        sam_every: int      = 6,
        flow_every: int     = 4,
        no_sam: bool        = False,
        no_raft: bool       = False,
        gemini_frame_step: float = 0.5,
        no_gemini_frames: bool   = False,
        gemini_json: str | None  = None):  # chemin vers un JSON Gemini existant à réutiliser

    import os
    import sys
    from ultralytics import YOLOWorld, SAM

    # Importer les fonctions Gemini depuis gemini_grounding.py (même dossier)
    sys.path.insert(0, str(Path(__file__).parent))
    from gemini_grounding import analyze_game_with_video, analyze_frames_batch, save_json

    video_path = Path(video_path)
    out_dir    = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem      = video_path.stem
    out_video = out_dir / f"{stem}_full.mp4"
    out_json  = out_dir / f"{stem}_full.json"
    out_gemini_json = out_dir / f"{stem}_1_gemini_vocab.json"

    cap      = cv2.VideoCapture(str(video_path))
    fps      = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width    = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height   = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    print(f"[PIPELINE] {video_path.name}  {width}x{height} @ {fps:.1f}fps  ({n_frames} frames)")

    # ------------------------------------------------------------------
    # ÉTAPE 1 — Gemini : compréhension sémantique
    # ------------------------------------------------------------------
    print("\n" + "=" * 60)
    print("ÉTAPE 1 — Gemini : analyse sémantique (vidéo entière)")
    print("=" * 60)

    gemini_data = {}
    if vocab_override:
        prompts = vocab_override
        print(f"[GEMINI] Vocabulaire manuel : {prompts}")
    elif gemini_json or out_gemini_json.exists():
        src = Path(gemini_json) if gemini_json else out_gemini_json
        with open(src) as f:
            gemini_data = json.load(f)
        prompts = gemini_data.get("labels", [])
        print(f"[GEMINI] Analyse existante chargée depuis {src}")
        print(f"[GEMINI] {len(prompts)} labels : {prompts}")
    else:
        api_key = _require_api_key()
        t_gem = time.time()
        gemini_data = analyze_game_with_video(api_key, str(video_path))
        vocab   = gemini_data["vocab"]

        # Labels DINO : primary + meilleur alias pour objets prioritaires
        dino_terms = []
        for v in vocab:
            if len(dino_terms) >= 18:
                break
            dino_terms.append(v["label"])
            aliases = v.get("aliases", [])
            if aliases and v.get("priority", 3) <= 2 and len(dino_terms) < 17:
                dino_terms.append(aliases[0])
        prompts = dino_terms

        gemini_output = {
            "source": str(video_path), "vocab": vocab,
            "labels": prompts,
            "game_analysis":     gemini_data.get("game_analysis", {}),
            "temporal":          gemini_data.get("temporal", {}),
            "key_frame_indices": gemini_data.get("key_frame_indices", []),
        }
        save_json(out_gemini_json, gemini_output)
        print(f"[GEMINI] Analyse terminée en {time.time()-t_gem:.1f}s")

    print(f"\n[GEMINI] {len(prompts)} prompts YOLO : {prompts}")

    # Affiche le résumé du jeu si disponible
    game_meta = gemini_data.get("game_analysis", {}).get("game_meta", {})
    if game_meta:
        print(f"[GEMINI] Jeu : {game_meta.get('genre','?')}  |  {game_meta.get('core_mechanic','')[:80]}")

    # ------------------------------------------------------------------
    # ÉTAPE 1.5 — Gemini : analyse sémantique frame par frame
    # ------------------------------------------------------------------
    gemini_frame_annotations = {}   # frame_index → dict
    out_gemini_frames_json = out_dir / f"{stem}_1b_gemini_frames.json"

    if not no_gemini_frames:
        if out_gemini_frames_json.exists():
            print(f"\n[GEMINI-FRAMES] Annotations existantes chargées depuis {out_gemini_frames_json.name}")
            with open(out_gemini_frames_json) as f:
                frame_list = json.load(f)
        else:
            print("\n" + "=" * 60)
            print(f"ÉTAPE 1.5 — Gemini : sémantique frame par frame (step={gemini_frame_step}s)")
            print("=" * 60)
            api_key    = _require_api_key()
            vocab_list = gemini_data.get("vocab") if not vocab_override else None
            t_gf = time.time()
            frame_list = analyze_frames_batch(
                api_key, str(video_path),
                frame_step_sec=gemini_frame_step,
                batch_size=8,
                vocab=vocab_list,
            )
            save_json(out_gemini_frames_json, frame_list)
            print(f"[GEMINI-FRAMES] {len(frame_list)} frames annotées en {time.time()-t_gf:.1f}s")

        # Indexer par frame_index pour lookup O(1)
        for ann in frame_list:
            gemini_frame_annotations[ann["frame_index"]] = ann
        print(f"[GEMINI-FRAMES] {len(gemini_frame_annotations)} annotations indexées")

    device = pick_device()
    print(f"\n[PIPELINE] Device: {device}  |  skip={skip}  sam_every={sam_every}  flow_every={flow_every}")

    # --- Charger YOLO ---
    print(f"\n[YOLO] Chargement {model_weights} ...")
    yolo = YOLOWorld(model_weights)
    yolo.set_classes(prompts)
    print(f"[YOLO] Classes: {prompts}")

    # --- Charger SAM2 ---
    sam2 = None
    if not no_sam:
        print(f"[SAM2] Chargement {MODEL_SAM2} ...")
        sam2 = SAM(MODEL_SAM2)
        print("[SAM2] Prêt.")

    # --- Charger RAFT ---
    raft_model = None
    h_pad = w_pad = 0
    if not no_raft:
        from torchvision.models.optical_flow import raft_small, Raft_Small_Weights
        print("[RAFT] Chargement raft_small ...")
        raft_model = raft_small(weights=Raft_Small_Weights.DEFAULT, progress=False)
        raft_model.eval()
        # Raft runs on CPU (MPS peut avoir des limitations sur certains ops)
        h_scaled = int(height * FLOW_SCALE)
        w_scaled = int(width  * FLOW_SCALE)
        h_pad, w_pad = _pad8(h_scaled, w_scaled)
        print(f"[RAFT] Résolution flow: {w_pad}x{h_pad} (FLOW_SCALE={FLOW_SCALE})")

    # --- Setup video writer ---
    out_fps = fps / skip if skip > 1 else fps
    fourcc  = cv2.VideoWriter_fourcc(*"mp4v")
    writer  = cv2.VideoWriter(str(out_video), fourcc, out_fps, (width, height))

    total_to_process = (n_frames + skip - 1) // skip
    json_frames      = []
    t0               = time.time()

    # Streaming YOLO
    results_gen = yolo.track(
        source=str(video_path),
        tracker="bytetrack.yaml",
        conf=conf, iou=iou, imgsz=imgsz,
        device=device, stream=True, verbose=False,
        vid_stride=skip,
    )

    prev_flow_tensor = None
    processed_idx    = 0   # counts processed (post-skip) frames

    print(f"\n[PIPELINE] Traitement de {total_to_process} frames ...")
    for result in results_gen:
        frame = result.orig_img.copy()
        fidx  = processed_idx * skip   # original frame index (approx)

        # ---- YOLO détections ----
        boxes   = result.boxes
        objects = []
        bboxes_xyxy = []

        if boxes is not None and len(boxes):
            xyxys  = boxes.xyxy.cpu().numpy()
            confs  = boxes.conf.cpu().numpy()
            clsids = boxes.cls.cpu().numpy().astype(int)
            ids    = (boxes.id.cpu().numpy().astype(int)
                      if boxes.id is not None else np.arange(len(boxes)))

            for oid, xyxy, score, cid in zip(ids, xyxys, confs, clsids):
                x1, y1, x2, y2 = int(xyxy[0]), int(xyxy[1]), int(xyxy[2]), int(xyxy[3])
                w_, h_ = x2 - x1, y2 - y1
                objects.append({
                    "object_id": int(oid),
                    "prompt":    prompts[cid] if cid < len(prompts) else "",
                    "score":     round(float(score), 4),
                    "bbox":      {"x": x1, "y": y1, "w": w_, "h": h_},
                    "centroid":  {"x": round((x1 + x2) / 2, 2), "y": round((y1 + y2) / 2, 2)},
                    "area_px":   w_ * h_,
                    "mask":      None,
                    "flow":      None,
                })
                bboxes_xyxy.append([x1, y1, x2, y2])

        # ---- SAM2 segmentation (tous les sam_every frames traités) ----
        has_masks = False
        if sam2 is not None and bboxes_xyxy and processed_idx % sam_every == 0:
            masks = run_sam2(sam2, frame, bboxes_xyxy)
            if masks is not None:
                has_masks = True
                for obj, mask in zip(objects, masks):
                    mask_area = int(mask.sum())
                    bbox_area = obj["area_px"]
                    obj["mask"] = {
                        "area_px":      mask_area,
                        "coverage":     round(mask_area / bbox_area, 3) if bbox_area > 0 else 0,
                    }

        # ---- RAFT optical flow (tous les flow_every frames traités) ----
        has_flow = False
        flow_np  = None
        if raft_model is not None and processed_idx % flow_every == 0:
            curr_tensor = frame_to_flow_tensor(frame, h_pad, w_pad)
            if prev_flow_tensor is not None:
                with torch.no_grad():
                    flow_pred = raft_model(prev_flow_tensor, curr_tensor, num_flow_updates=4)
                flow_np  = flow_pred[-1].squeeze(0).permute(1, 2, 0).numpy()  # (H,W,2)
                has_flow = True
                for obj in objects:
                    bb = obj["bbox"]
                    obj["flow"] = flow_stats_for_bbox(
                        flow_np, bb["x"], bb["y"], bb["w"], bb["h"],
                        FLOW_SCALE, height, width
                    )
            prev_flow_tensor = curr_tensor

        # ---- Visualisation ----
        # 1. Masques SAM2 (dessinés sous les bboxes)
        if has_masks:
            for i, obj in enumerate(objects):
                if obj["mask"] is not None:
                    mask_full = masks[i]  # (H, W) bool
                    draw_mask(frame, mask_full, color_for(obj["object_id"]))

        # 2. Bboxes YOLO + labels
        for obj in objects:
            draw_bbox(frame, obj, color_for(obj["object_id"]))

        # 3. Flow arrows (sur centroïdes)
        if has_flow:
            for obj in objects:
                if obj["flow"] and obj["flow"]["magnitude"] > FLOW_THRESH:
                    c = obj["centroid"]
                    draw_flow_arrow(frame, int(c["x"]), int(c["y"]),
                                    obj["flow"]["dx"], obj["flow"]["dy"],
                                    color_for(obj["object_id"]))

        writer.write(frame)

        # ---- JSON ----
        scene_flow = None
        if flow_np is not None:
            mag = np.sqrt(flow_np[..., 0]**2 + flow_np[..., 1]**2)
            scene_flow = round(float(mag.mean()), 2)

        # Trouver l'annotation Gemini la plus proche dans le temps
        gemini_ann = None
        if gemini_frame_annotations:
            closest = min(gemini_frame_annotations.keys(), key=lambda k: abs(k - fidx))
            if abs(closest - fidx) <= skip * 2:
                gemini_ann = gemini_frame_annotations[closest]

        json_frames.append({
            "frame_id":             fidx,
            "timestamp_ms":         round(fidx / fps * 1000, 2),
            "object_count":         len(objects),
            "has_masks":            has_masks,
            "has_flow":             has_flow,
            "scene_flow_magnitude": scene_flow,
            "objects":              objects,
            "gemini":               gemini_ann,
        })

        # ---- Debug ----
        processed_idx += 1
        if processed_idx % 50 == 0 or processed_idx == 1:
            elapsed  = time.time() - t0
            fps_proc = processed_idx / elapsed if elapsed > 0 else 0
            eta      = (total_to_process - processed_idx) / fps_proc if fps_proc > 0 else 0
            flags    = ("M" if has_masks else ".") + ("F" if has_flow else ".")
            print(f"  [{processed_idx:4d}/{total_to_process}] {fidx/n_frames*100:5.1f}%  "
                  f"{fps_proc:.2f}fps  ETA={eta:.0f}s  objs={len(objects)}  [{flags}]")

    writer.release()

    output_data = {
        "source":       str(video_path),
        "fps":          fps,
        "resolution":   {"width": width, "height": height},
        "prompts":      prompts,
        "total_frames": processed_idx,
        "config":       {"skip": skip, "sam_every": sam_every,
                         "flow_every": flow_every, "imgsz": imgsz},
        "frames":       json_frames,
    }
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(output_data, f, indent=2, ensure_ascii=False)

    elapsed = time.time() - t0
    print(f"\n[PIPELINE] ✓ Vidéo  → {out_video}")
    print(f"[PIPELINE] ✓ JSON   → {out_json}")
    print(f"[PIPELINE] Temps total : {elapsed:.1f}s  ({processed_idx/elapsed:.2f} fps moyen)")
    return str(out_video), str(out_json)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--video",       default="videos/B01.mp4")
    parser.add_argument("--vocab",       nargs="+", default=None,
                        help="Bypass Gemini avec ce vocabulaire manuel")
    parser.add_argument("--output-dir",  default="outputs")
    parser.add_argument("--conf",        type=float, default=0.10)
    parser.add_argument("--iou",         type=float, default=0.45)
    parser.add_argument("--imgsz",       type=int,   default=416)
    parser.add_argument("--model",       default=MODEL_YOLO)
    parser.add_argument("--skip",        type=int,   default=2,
                        help="YOLO: 1 frame sur N (défaut 2)")
    parser.add_argument("--sam-every",   type=int,   default=6,
                        help="SAM2 toutes les N frames traitées (défaut 6)")
    parser.add_argument("--flow-every",  type=int,   default=4,
                        help="RAFT toutes les N frames traitées (défaut 4)")
    parser.add_argument("--no-sam",           action="store_true", help="Désactiver SAM2")
    parser.add_argument("--no-raft",          action="store_true", help="Désactiver RAFT")
    parser.add_argument("--no-gemini-frames", action="store_true",
                        help="Désactiver l'analyse Gemini frame par frame")
    parser.add_argument("--gemini-frame-step", type=float, default=0.5,
                        help="Intervalle en secondes entre frames Gemini (défaut 0.5s)")
    parser.add_argument("--gemini-json", default=None,
                        help="Chemin vers un fichier JSON Gemini existant à réutiliser (bypass appel API)")
    args = parser.parse_args()

    run(
        video_path         = args.video,
        vocab_override     = args.vocab,
        output_dir         = args.output_dir,
        conf               = args.conf,
        iou                = args.iou,
        imgsz              = args.imgsz,
        model_weights      = args.model,
        skip               = args.skip,
        sam_every          = args.sam_every,
        flow_every         = args.flow_every,
        no_sam             = args.no_sam,
        no_raft            = args.no_raft,
        gemini_frame_step  = args.gemini_frame_step,
        no_gemini_frames   = args.no_gemini_frames,
        gemini_json        = args.gemini_json,
    )
