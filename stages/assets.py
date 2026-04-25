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
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from psd_tools import PSDImage

from . import scenario

ASSETS_DIR = Path("assets")
SPRITE_MAX = 256          # px on the long edge for sprites
BG_W, BG_H = 720, 1280
ASSET_BUDGET_BYTES = int(3 * 1024 * 1024)  # leaves ~1.5 MB for audio + ~0.5 MB for code

EXTENSIONS = (".png", ".webp", ".jpg", ".jpeg", ".psd", ".psb")
BG_STEMS = ("background", "bg", "play_bg", "scene_bg")

# Tokens that don't on their own make a meaningful match — colors, indices, sizes.
# Without filtering these, "red_monster_unit" matches "Red Castle" via {red}.
MODIFIER_TOKENS = {
    "red", "blue", "green", "yellow", "purple", "white", "black", "gold", "silver",
    "small", "big", "large", "tiny", "left", "right", "top", "bottom", "front", "back",
    "first", "second", "third", "fourth", "fifth", "a", "b", "c", "d",
    *(str(i) for i in range(20)),
}

# When an entity has these tokens but no token-overlap match in the folder, we'll
# look for any unused "character-like" file as a last resort before placeholder.
UNIT_HINT_TOKENS = {"unit", "monster", "enemy", "soldier", "warrior", "creature", "mob"}
CHARACTER_FILE_HINTS = ("character", "char", "hero", "creature", "mob")


# --- folder lookup ---


def _tokens(s: str) -> set[str]:
    """Tokenize on non-alphanumerics, lowercase."""
    return set(re.findall(r"[a-z0-9]+", s.lower()))


def _candidate_files(name: str) -> list[Path]:
    """Find files in ASSETS_DIR matching `name`, ranked by strong-token overlap.

    "Strong" overlap excludes modifier tokens (color, index, size) — so
    "player_mobile_castle" {player,mobile,castle} matches "Red Castle" via {castle}
    (good), but "red_monster_unit" does NOT match "Red Castle" via {red} alone.
    """
    if not ASSETS_DIR.exists():
        return []
    name_tokens = _tokens(name)
    if not name_tokens:
        return []
    for ext in EXTENSIONS:
        p = ASSETS_DIR / (name.lower() + ext)
        if p.exists():
            return [p]
    scored: list[tuple[int, int, str, Path]] = []
    for p in ASSETS_DIR.rglob("*"):
        if p.is_file() and p.suffix.lower() in EXTENSIONS:
            file_tokens = _tokens(p.stem)
            overlap = name_tokens & file_tokens
            strong = overlap - MODIFIER_TOKENS
            if not strong:
                continue
            # neg for descending sort; lex name for stable tiebreak
            scored.append((-len(strong), -len(overlap), p.name.lower(), p))
    scored.sort()
    return [p for _, _, _, p in scored]


def _load_sprite(path: Path) -> Image.Image:
    if path.suffix.lower() in (".psd", ".psb"):
        img = PSDImage.open(str(path)).composite().convert("RGBA")
    else:
        img = Image.open(path).convert("RGBA")
    return _post_process_sprite(img)


def _whitekey_to_transparent(img: Image.Image, threshold: int = 240) -> Image.Image:
    """Make near-white pixels transparent. Scenario outputs on white backgrounds
    per our prompt — this turns them into transparent-edge sprites."""
    img = img.convert("RGBA")
    new_data = []
    for r, g, b, a in img.getdata():
        if r > threshold and g > threshold and b > threshold:
            new_data.append((r, g, b, 0))
        else:
            new_data.append((r, g, b, a))
    img.putdata(new_data)
    return img


def _post_process_sprite(img: Image.Image) -> Image.Image:
    """Trim transparent margins, downscale to SPRITE_MAX. Used for both folder
    sprites and Scenario-generated sprites; the latter are passed through
    `_whitekey_to_transparent` first by the caller."""
    img = img.convert("RGBA")
    bbox = img.getbbox()
    if bbox is not None:
        img = img.crop(bbox)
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
    """Look for a background image anywhere under ASSETS_DIR (recursive)."""
    if ASSETS_DIR.exists():
        for p in ASSETS_DIR.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in EXTENSIONS:
                continue
            stem_norm = re.sub(r"[^a-z0-9]", "", p.stem.lower())
            if stem_norm in BG_STEMS or any(s in stem_norm for s in BG_STEMS):
                if p.suffix.lower() in (".psd", ".psb"):
                    bg = PSDImage.open(str(p)).composite().convert("RGB")
                else:
                    bg = Image.open(p).convert("RGB")
                return _fit_portrait(bg), "folder"
    return _make_background_gradient(palette_text), "gradient"


# --- encoding ---


def _encode_png_b64(img: Image.Image) -> tuple[str, int]:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    raw = buf.getvalue()
    return base64.b64encode(raw).decode("ascii"), len(raw)


# --- main ---


def build(semantic_spec: dict, technical_spec: dict, normalized_video: Path) -> dict:
    """Resolve every entity in technical_spec.assetMap to a sprite, with fallbacks.

    Greedy dedup: each folder file is used at most once across entities. Entities
    are processed in assetMap declaration order; later entities skip already-claimed
    files and fall back to the next ranked candidate, then to placeholder.

    `normalized_video` is unused in v1; reserved for the SAM 2 sprite-extraction spike.
    """
    asset_map: dict = technical_spec.get("assetMap", {})
    palette = semantic_spec.get("art", {}).get("palette", "")

    entities: dict[str, dict] = {}
    total_bytes = 0
    drops: list[str] = []
    used_files: set[Path] = set()

    def _character_fallback() -> Path | None:
        """Any unused character-like file in the asset folder."""
        if not ASSETS_DIR.exists():
            return None
        for p in sorted(ASSETS_DIR.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in EXTENSIONS:
                continue
            if p in used_files:
                continue
            stem = p.stem.lower()
            if any(h in stem for h in CHARACTER_FILE_HINTS):
                return p
        return None

    semantic_entities = {e["name"]: e for e in semantic_spec.get("entities", [])}
    art = semantic_spec.get("art", {})
    art_style = art.get("style", "")
    art_mood = art.get("mood", "")
    use_scenario = scenario.is_configured()
    pending_scenario: list[dict] = []  # filled when an entity falls to placeholder

    for entity_name, slot in asset_map.items():
        if slot.get("role") == "background":
            continue  # backgrounds resolved separately, always

        # 1. Strong-token folder match (real game asset, best fidelity)
        candidate = next(
            (p for p in _candidate_files(entity_name) if p not in used_files),
            None,
        )
        img: Image.Image | None = None
        source = "placeholder"

        if candidate is not None:
            used_files.add(candidate)
            img = _load_sprite(candidate)
            source = "folder"

        # 2. Scenario generation (style-matched via cached reference IDs)
        if img is None and use_scenario:
            sem_entity = semantic_entities.get(entity_name, {})
            scenario_img = scenario.generate_for_entity(
                entity_name=entity_name,
                role=slot.get("role", "obstacle"),
                appearance=sem_entity.get("appearance", ""),
                art_style=art_style,
                art_palette=palette,
                art_mood=art_mood,
                aspect_ratio="1:1",
            )
            if scenario_img is not None:
                img = _post_process_sprite(_whitekey_to_transparent(scenario_img))
                source = "scenario"

        # 3. Character fallback for unit-type entities (loose match, last-resort folder)
        if img is None and _tokens(entity_name) & UNIT_HINT_TOKENS:
            char = _character_fallback()
            if char is not None:
                used_files.add(char)
                img = _load_sprite(char)
                source = "folder"

        # 4. Placeholder + record for the sidecar so an AI session can upgrade it later
        if img is None:
            img = _make_placeholder(entity_name)
            source = "placeholder"
            sem_entity = semantic_entities.get(entity_name, {})
            pending_scenario.append(
                {
                    "entity_name": entity_name,
                    "role": slot.get("role", "obstacle"),
                    "appearance": sem_entity.get("appearance", ""),
                    "behavior": sem_entity.get("behavior", ""),
                    "art_style": art_style,
                    "art_palette": palette,
                    "art_mood": art_mood,
                    "save_to": str(ASSETS_DIR / f"Generated_{entity_name}.png"),
                }
            )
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

    # Reference images the sidecar should upload as Scenario style refs.
    references: list[str] = []
    if ASSETS_DIR.exists():
        for p in sorted(ASSETS_DIR.rglob("*")):
            if p.is_file() and p.suffix.lower() in EXTENSIONS:
                references.append(str(p))

    return {
        "entities": entities,
        "background": background,
        "total_bytes": total_bytes,
        "budget_drops": drops,
        "pending_scenario": {
            "to_generate": pending_scenario,
            "reference_images": references,
        } if pending_scenario else None,
    }
