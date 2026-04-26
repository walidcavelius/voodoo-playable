"""Convert near-white pixels to transparent. Outputs a new RGBA PNG."""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image


def whiten_to_alpha(src: Path, dst: Path, threshold: int = 240) -> None:
    img = Image.open(src).convert("RGBA")
    px = img.load()
    w, h = img.size
    cleared = 0
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if r >= threshold and g >= threshold and b >= threshold:
                px[x, y] = (r, g, b, 0)
                cleared += 1
    img.save(dst)
    print(f"cleared {cleared} pixels ({cleared / (w * h) * 100:.1f}%) → {dst}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("usage: python tools/whiten_to_alpha.py <src> <dst> [threshold=240]", file=sys.stderr)
        sys.exit(1)
    src = Path(sys.argv[1]); dst = Path(sys.argv[2])
    th = int(sys.argv[3]) if len(sys.argv) > 3 else 240
    whiten_to_alpha(src, dst, th)
