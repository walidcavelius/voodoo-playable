"""Replace the `enemy_castle` data URI in out/playable.html with a new PNG.

(In this playable the player renders with the `enemy_castle` asset key — see
the comment in drawCastle. So swapping `enemy_castle` swaps the player castle.)
"""
from __future__ import annotations

import base64
import re
import sys
from pathlib import Path


def main(image_path: Path, html_path: Path, key: str = "enemy_castle") -> None:
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    new_uri = f"data:image/png;base64,{b64}"

    html = html_path.read_text()
    pattern = re.compile(rf'("{re.escape(key)}"\s*:\s*")data:image/[^"]+(")')
    new_html, n = pattern.subn(rf'\g<1>{new_uri}\g<2>', html)
    if n == 0:
        print(f"key {key!r} not found in {html_path}", file=sys.stderr)
        sys.exit(1)
    html_path.write_text(new_html)
    print(f"replaced {n} occurrence(s) of {key!r}")
    print(f"new size: {html_path.stat().st_size / 1024 / 1024:.2f} MB")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("usage: python tools/swap_castle_sprite.py <image_path> <html_path> [key]", file=sys.stderr)
        sys.exit(1)
    img = Path(sys.argv[1])
    html = Path(sys.argv[2])
    key = sys.argv[3] if len(sys.argv) > 3 else "enemy_castle"
    if not img.exists():
        print(f"image not found: {img}", file=sys.stderr); sys.exit(1)
    if not html.exists():
        print(f"html not found: {html}", file=sys.stderr); sys.exit(1)
    main(img, html, key)
