"""Stage 4 — Asset pipeline: provided folder → sprite extraction → Scenario fallback.

V1 implements: folder match (exact + fuzzy substring) → PIL-generated colored placeholder.
Sprite extraction (SAM 2 / Florence-2) and Scenario.com generation are documented in the
plan as additional fallbacks; they are not wired in v1 — the placeholder fallback keeps
the pipeline producing a working playable for any input.

Backgrounds: folder match for "background"/"bg"/"play_bg" → palette-derived 2-stop
vertical gradient sized to the portrait viewport.

Soft 5 MB budget check: warns via `budget_drops` but does not auto-drop in v1.
The deterministic priority drop order from the plan is a stub for later.
"""
from __future__ import annotations

import base64
import hashlib
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ASSETS_DIR = Path("assets")
SPRITE_MAX = 256          # px on the long edge for sprites
BG_W, BG_H = 720, 1280
ASSET_BUDGET_BYTES = int(3 * 1024 * 1024)  # leaves ~1.5 MB for audio + ~0.5 MB for code

EXTENSIONS = (".png", ".webp", ".jpg", ".jpeg")
BG_STEMS = ("background", "bg", "play_bg", "scene_bg")


# --- folder lookup ---


def _candidate_files(name: str) -> list[Path]:
    """Find files in ASSETS_DIR matching `name`. Exact match first, then fuzzy substring."""
    if not ASSETS_DIR.exists():
        return []
    name_norm = name.lower().replace("-", "_")
    for ext in EXTENSIONS:
        p = ASSETS_DIR / (name_norm + ext)
        if p.exists():
            return [p]
    out: list[Path] = []
    for p in ASSETS_DIR.rglob("*"):
        if p.is_file() and p.suffix.lower() in EXTENSIONS:
            stem_norm = p.stem.lower().replace("-", "_")
            if name_norm in stem_norm or stem_norm in name_norm:
                out.append(p)
    return out


def _load_sprite(path: Path) -> Image.Image:
    img = Image.open(path).convert("RGBA")
    w, h = img.size
    long_edge = max(w, h)
    if long_edge > SPRITE_MAX:
        scale = SPRITE_MAX / long_edge
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    return img


# --- placeholders ---


def _color_from_name(name: str) -> tuple[int, int, int]:
    """Stable RGB color derived from the entity name."""
    h = hashlib.md5(name.encode()).digest()
    return h[0], h[1], h[2]


def _make_placeholder(name: str) -> Image.Image:
    """Labeled colored square. Used when no folder match exists."""
    size = 96
    color = _color_from_name(name)
    img = Image.new("RGBA", (size, size), (*color, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None
    label = name[:8]
    if font is not None:
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(
            ((size - tw) // 2, (size - th) // 2),
            label,
            fill=(255, 255, 255),
            font=font,
        )
    return img


# --- background ---


def _palette_colors(palette_text: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Map a freeform `art.palette` string to a 2-stop gradient."""
    p = (palette_text or "").lower()
    if any(w in p for w in ("medieval", "knight", "castle")):
        return (66, 50, 30), (180, 145, 90)
    if any(w in p for w in ("neon", "synthwave", "cyber")):
        return (20, 5, 60), (255, 50, 200)
    if any(w in p for w in ("pastel", "wholesome", "soft")):
        return (245, 220, 245), (210, 240, 255)
    if any(w in p for w in ("dark", "horror", "tense")):
        return (10, 10, 18), (45, 30, 50)
    if any(w in p for w in ("bright", "cartoon", "casual")):
        return (95, 180, 255), (255, 220, 130)
    if any(w in p for w in ("space", "sci-fi", "scifi")):
        return (4, 6, 30), (90, 140, 220)
    return (40, 60, 100), (180, 200, 240)


def _make_background_gradient(palette_text: str) -> Image.Image:
    """Vertical 2-stop gradient at portrait resolution (fast: 1xH then horizontal stretch)."""
    top, bottom = _palette_colors(palette_text)
    column = Image.new("RGB", (1, BG_H))
    px = column.load()
    for y in range(BG_H):
        t = y / (BG_H - 1)
        px[0, y] = (
            int(top[0] * (1 - t) + bottom[0] * t),
            int(top[1] * (1 - t) + bottom[1] * t),
            int(top[2] * (1 - t) + bottom[2] * t),
        )
    return column.resize((BG_W, BG_H), Image.NEAREST)


def _fit_portrait(img: Image.Image) -> Image.Image:
    """Cover-fit `img` to BG_W × BG_H (resize + crop, preserves aspect)."""
    w, h = img.size
    target = BG_W / BG_H
    src = w / h
    if src > target:
        new_w = int(h * target)
        left = (w - new_w) // 2
        img = img.crop((left, 0, left + new_w, h))
    elif src < target:
        new_h = int(w / target)
        top = (h - new_h) // 2
        img = img.crop((0, top, w, top + new_h))
    return img.resize((BG_W, BG_H), Image.LANCZOS)


def _resolve_background(palette_text: str) -> tuple[Image.Image, str]:
    for stem in BG_STEMS:
        for ext in EXTENSIONS:
            p = ASSETS_DIR / (stem + ext)
            if p.exists():
                return _fit_portrait(Image.open(p).convert("RGB")), "folder"
    return _make_background_gradient(palette_text), "gradient"


# --- encoding ---


def _encode_png_b64(img: Image.Image) -> tuple[str, int]:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    raw = buf.getvalue()
    return base64.b64encode(raw).decode("ascii"), len(raw)


# --- main ---


def _resolve_entity(name: str) -> tuple[Image.Image, str]:
    candidates = _candidate_files(name)
    if candidates:
        return _load_sprite(candidates[0]), "folder"
    return _make_placeholder(name), "placeholder"


def build(semantic_spec: dict, technical_spec: dict, normalized_video: Path) -> dict:
    """Resolve every entity in technical_spec.assetMap to a sprite, with fallbacks.

    `normalized_video` is unused in v1; reserved for the SAM 2 sprite-extraction spike.
    """
    asset_map: dict = technical_spec.get("assetMap", {})
    palette = semantic_spec.get("art", {}).get("palette", "")

    entities: dict[str, dict] = {}
    total_bytes = 0
    drops: list[str] = []

    for entity_name, slot in asset_map.items():
        if slot.get("role") == "background":
            continue  # backgrounds resolved separately, always
        img, source = _resolve_entity(entity_name)
        b64, raw_bytes = _encode_png_b64(img)
        entities[entity_name] = {
            "png_b64": b64,
            "w": img.width,
            "h": img.height,
            "source": source,
        }
        total_bytes += raw_bytes

    bg_img, bg_source = _resolve_background(palette)
    bg_b64, bg_bytes = _encode_png_b64(bg_img)
    background = {
        "png_b64": bg_b64,
        "w": bg_img.width,
        "h": bg_img.height,
        "source": bg_source,
    }
    total_bytes += bg_bytes

    if total_bytes > ASSET_BUDGET_BYTES:
        drops.append(f"over_budget:{total_bytes}>{ASSET_BUDGET_BYTES}")

    return {
        "entities": entities,
        "background": background,
        "total_bytes": total_bytes,
        "budget_drops": drops,
    }
