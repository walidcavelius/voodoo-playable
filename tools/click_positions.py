"""Load an image and capture 3 click positions (bottom-middle anchors of character sprites).

Usage:
    python tools/click_positions.py <image_path>

Click 3 times on the image. Each click prints its pixel and normalized (0-1) coordinates.
After 3 clicks the window closes and a JSON summary is printed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.image import imread

NUM_CLICKS = 3


def main(image_path: Path) -> None:
    img = imread(str(image_path))
    h, w = img.shape[:2]

    fig, ax = plt.subplots(figsize=(8, 12))
    ax.imshow(img)
    ax.set_title(f"Click {NUM_CLICKS} bottom-middle positions (top → middle → bottom)")
    ax.set_xlabel(f"image: {w} x {h} px")

    print(f"Image size: {w} x {h}")
    print(f"Click {NUM_CLICKS} positions on the image…")

    points = plt.ginput(NUM_CLICKS, timeout=0)
    plt.close(fig)

    results = []
    for i, (x, y) in enumerate(points):
        nx, ny = x / w, y / h
        results.append({
            "index": i,
            "px": [round(x), round(y)],
            "normalized": [round(nx, 4), round(ny, 4)],
        })
        print(f"  point {i}: px=({round(x)}, {round(y)})  norm=({round(nx, 4)}, {round(ny, 4)})")

    print()
    print(json.dumps({
        "image": str(image_path),
        "size": {"w": w, "h": h},
        "points": results,
    }, indent=2))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: python tools/click_positions.py <image_path>", file=sys.stderr)
        sys.exit(1)
    p = Path(sys.argv[1])
    if not p.exists():
        print(f"file not found: {p}", file=sys.stderr)
        sys.exit(1)
    main(p)
