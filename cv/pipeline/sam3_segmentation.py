"""
sam3_segmentation.py  —  YOLO-World (text prompts) + ByteTrack
---------------------------------------------------------------
Sorties :
  outputs/<stem>_segmented.mp4   — vidéo annotée
  outputs/<stem>_frames.json     — données frame par frame

Usage :
    python video_understanding/sam3_segmentation.py --video videos/B01.mp4
    python video_understanding/sam3_segmentation.py --video videos/B01.mp4 \
        --prompts "ball" "platform" "finger"
"""

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np

MODEL_WEIGHTS = str(Path(__file__).parent.parent / "models" / "yolov8s-worldv2.pt")

DEFAULT_PROMPTS = [
    "rocket",
    "castle",
    "finger",
    "character"
]

PALETTE = [
    (56,  182, 255),
    (99,  255,  99),
    (255,  99,  99),
    (255, 220,  50),
    (180,  80, 255),
    (50,  220, 255),
    (255, 130, 200),
    (80,  230, 200),
]


def color_for_id(obj_id: int) -> tuple:
    return PALETTE[int(obj_id) % len(PALETTE)]


def draw_frame(frame: np.ndarray, objects: list) -> np.ndarray:
    overlay = frame.copy()
    for obj in objects:
        oid   = obj["object_id"]
        color = color_for_id(oid)
        bb    = obj.get("bbox")

        if bb:
            x, y, w, h = bb["x"], bb["y"], bb["w"], bb["h"]
            # filled rect overlay
            roi = overlay[y:y+h, x:x+w]
            colored = np.full_like(roi, color, dtype=np.uint8)
            cv2.addWeighted(colored, 0.35, roi, 0.65, 0, roi)
            overlay[y:y+h, x:x+w] = roi
            cv2.rectangle(overlay, (x, y), (x + w, y + h), color, 2)
            tag = f"#{oid} {obj.get('prompt', '')}  {obj.get('score', 0):.2f}"
            (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
            cv2.rectangle(overlay, (x, y - th - 6), (x + tw + 4, y), color, -1)
            cv2.putText(overlay, tag, (x + 2, y - 4),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)

        c = obj.get("centroid")
        if c:
            cv2.circle(overlay, (int(c["x"]), int(c["y"])), 5, color, -1)

    return overlay


def pick_device() -> str:
    import torch
    if torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def run(video_path: str, prompts: list[str], output_dir: str = "outputs",
        conf: float = 0.10, iou: float = 0.45, imgsz: int = 416,
        model_weights: str = MODEL_WEIGHTS, skip: int = 2):
    from ultralytics import YOLOWorld

    video_path = Path(video_path)
    out_dir    = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem      = video_path.stem
    out_video = out_dir / f"{stem}_segmented.mp4"
    out_json  = out_dir / f"{stem}_frames.json"

    # --- video info ---
    cap      = cv2.VideoCapture(str(video_path))
    fps      = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width    = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height   = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    print(f"[YOLO] {video_path.name}  {width}x{height} @ {fps:.1f}fps  ({n_frames} frames)")

    # --- load model ---
    device = pick_device()
    print(f"[YOLO] Device : {device}  |  imgsz : {imgsz}  |  skip : {skip}")
    print(f"[YOLO] Chargement du modèle {model_weights} ...")
    model = YOLOWorld(model_weights)
    model.set_classes(prompts)
    print(f"[YOLO] Classes : {prompts}")

    # effective fps written to output video
    out_fps = fps / skip if skip > 1 else fps

    # --- stream inference frame by frame ---
    print("[YOLO] Inférence + tracking ...")
    t0 = time.time()
    results_gen = model.track(
        source=str(video_path),
        tracker="bytetrack.yaml",
        conf=conf,
        iou=iou,
        imgsz=imgsz,
        device=device,
        stream=True,
        verbose=False,
        vid_stride=skip,
    )

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(out_video), fourcc, out_fps, (width, height))

    json_frames = []
    fidx = 0

    for result in results_gen:
        frame = result.orig_img  # BGR

        boxes   = result.boxes
        objects = []

        if boxes is not None and len(boxes):
            xyxys  = boxes.xyxy.cpu().numpy()   # (N, 4)
            confs  = boxes.conf.cpu().numpy()   # (N,)
            clsids = boxes.cls.cpu().numpy().astype(int)   # (N,)
            ids    = boxes.id.cpu().numpy().astype(int) if boxes.id is not None else np.arange(len(boxes))

            for oid, xyxy, score, cid in zip(ids, xyxys, confs, clsids):
                x1, y1, x2, y2 = int(xyxy[0]), int(xyxy[1]), int(xyxy[2]), int(xyxy[3])
                w, h_ = x2 - x1, y2 - y1
                objects.append({
                    "object_id": int(oid),
                    "prompt":    prompts[cid] if cid < len(prompts) else "",
                    "score":     round(float(score), 4),
                    "bbox":      {"x": x1, "y": y1, "w": w, "h": h_},
                    "centroid":  {"x": round((x1 + x2) / 2, 2), "y": round((y1 + y2) / 2, 2)},
                    "area_px":   w * h_,
                })

        annotated = draw_frame(frame, objects)
        writer.write(annotated)

        json_frames.append({
            "frame_id":     fidx,
            "timestamp_ms": round(fidx / fps * 1000, 2),
            "object_count": len(objects),
            "objects":      objects,
        })

        if fidx % 300 == 0:
            pct = fidx / n_frames * 100 if n_frames else 0
            print(f"  frame {fidx}  ({pct:.0f}%)  {time.time()-t0:.1f}s")
        fidx += 1

    writer.release()

    output_data = {
        "source":       str(video_path),
        "fps":          fps,
        "resolution":   {"width": width, "height": height},
        "prompts":      prompts,
        "total_frames": fidx,
        "frames":       json_frames,
    }
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(output_data, f, indent=2, ensure_ascii=False)

    print(f"\n[YOLO] ✓ Vidéo  → {out_video}")
    print(f"[YOLO] ✓ JSON   → {out_json}")
    print(f"[YOLO] Temps total : {time.time()-t0:.1f}s")
    return str(out_video), str(out_json)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--video",      default="videos/B01.mp4")
    parser.add_argument("--prompts",    nargs="+", default=DEFAULT_PROMPTS)
    parser.add_argument("--output-dir", default="outputs")
    parser.add_argument("--conf",   type=float, default=0.10,
                        help="Seuil de confiance (défaut 0.10)")
    parser.add_argument("--iou",    type=float, default=0.45,
                        help="Seuil IoU NMS (défaut 0.45)")
    parser.add_argument("--imgsz",  type=int, default=416,
                        help="Taille d'entrée YOLO (défaut 416, réduire pour aller plus vite)")
    parser.add_argument("--model",  default=MODEL_WEIGHTS,
                        help="Poids YOLO-World (ex: yolov8s-worldv2.pt pour aller plus vite)")
    parser.add_argument("--skip",   type=int, default=2,
                        help="Traiter 1 frame sur N (défaut 2 = toutes les 2, adapté au 60fps)")
    args = parser.parse_args()

    run(
        video_path=args.video,
        prompts=args.prompts,
        output_dir=args.output_dir,
        conf=args.conf,
        iou=args.iou,
        imgsz=args.imgsz,
        model_weights=args.model,
        skip=args.skip,
    )
