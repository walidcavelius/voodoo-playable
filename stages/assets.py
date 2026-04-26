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
import json
import os
import re
from pathlib import Path

import anthropic
from google import genai
from google.genai import types
from PIL import Image, ImageDraw, ImageFont
from psd_tools import PSDImage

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
    # Trim transparent margins so sprites render at their true size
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


# --- AI asset matching ---

GEMINI_MODEL = "gemini-2.5-flash"


class GeminiAnalysis:
    """Result of Gemini's visual analysis of the asset folder."""
    def __init__(self, descriptions: dict[str, str], damage_groups: list[dict]):
        # {filename: one-sentence visual description}
        self.descriptions = descriptions
        # [{subject: str, base: filename, damage_states: [filename, ...] ordered light→heavy}]
        self.damage_groups = damage_groups


def _analyze_assets_gemini(image_files: list[Path]) -> GeminiAnalysis:
    """Single Gemini call: describe every file AND group damage state sequences visually.

    Gemini sees the actual pixels so it can reliably order destruction stages
    (light cracks → heavy damage → near-destroyed) without relying on filenames.
    Returns descriptions for Claude to use in entity matching, plus pre-built
    damage groups so Claude doesn't have to guess ordering from text alone.
    """
    key = os.environ.get("GEMINI_API_KEY")
    if not key or not image_files:
        return GeminiAnalysis({}, [])
    client = genai.Client(api_key=key)
    contents: list = []
    loaded: list[Path] = []
    for p in image_files:
        try:
            if p.suffix.lower() in (".psd", ".psb"):
                img = PSDImage.open(str(p)).composite().convert("RGBA")
            else:
                img = Image.open(p).convert("RGBA")
        except Exception:
            continue
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        contents.append(f"File: {p.name}")
        contents.append(types.Part.from_bytes(data=buf.getvalue(), mime_type="image/png"))
        loaded.append(p)
    if not contents:
        return GeminiAnalysis({}, [])

    contents.append(
        "You are analyzing game sprite assets. For each image (identified by its 'File:' label) above:\n\n"
        "1. Write a concise one-sentence visual description: subject, style, colors, and — critically — "
        "note any visible damage such as cracks, scorch marks, missing sections, or structural destruction.\n\n"
        "2. Group files that show the SAME subject at different destruction levels into damage sequences. "
        "A damage sequence is a set of images of identical subject where each variant shows progressively "
        "more physical damage. Order them from least damaged (base/healthy) to most destroyed. "
        "Only group files you are visually certain are the same subject at different damage levels.\n\n"
        "Reply as JSON with exactly this shape:\n"
        "{\n"
        '  "descriptions": {"filename.png": "one sentence description", ...},\n'
        '  "damage_groups": [\n'
        '    {"subject": "short subject label", "base": "healthy_file.png", '
        '"damage_states": ["light_damage.png", "medium_damage.png", "heavy_damage.png"]}\n'
        "  ]\n"
        "}\n"
        "damage_groups may be an empty array if no damage sequences are present. "
        "A file can only appear in one group (either as base or in damage_states)."
    )

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )
    try:
        data = json.loads(response.text)
        return GeminiAnalysis(
            descriptions=data.get("descriptions", {}),
            damage_groups=data.get("damage_groups", []),
        )
    except Exception:
        return GeminiAnalysis({}, [])


def _match_entities_claude(
    entity_names: list[str],
    analysis: "GeminiAnalysis",
) -> dict[str, dict]:
    """Ask Claude to assign entities to Gemini's pre-analysed asset groups.

    Gemini already did the hard visual work: it described every file and grouped
    damage sequences in the correct order. Claude's only job here is semantic
    matching — which game entity name corresponds to which visual subject.

    Returns {entity: {base: filename|null, damage_states: [filename, ...]}}
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key or not analysis.descriptions:
        return {}
    client = anthropic.Anthropic(base_url="https://api.anthropic.com", api_key=api_key)
    tool_schema = {
        "type": "object",
        "properties": {
            "matches": {
                "type": "object",
                "description": "Map of entity name to its asset assignment.",
                "additionalProperties": {
                    "type": "object",
                    "properties": {
                        "base": {
                            "type": ["string", "null"],
                            "description": "Filename of the base (undamaged) sprite, or null if no good match.",
                        },
                        "damage_states": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": (
                                "Ordered damage state filenames (light → heavy) taken directly from "
                                "Gemini's damage_groups. Copy the exact order Gemini provided — do not reorder."
                            ),
                        },
                    },
                    "required": ["base", "damage_states"],
                },
            }
        },
        "required": ["matches"],
    }

    asset_list = "\n".join(f"- {name}: {desc}" for name, desc in analysis.descriptions.items())
    entities_list = "\n".join(f"- {e}" for e in entity_names)

    if analysis.damage_groups:
        groups_text = json.dumps(analysis.damage_groups, indent=2)
        damage_section = (
            f"\n\nGemini has already identified these damage sequences by visual inspection "
            f"(ordered light → heavy damage):\n```json\n{groups_text}\n```\n"
            "When an entity matches a damage group's subject, use that group's `base` as the base file "
            "and copy its `damage_states` list exactly as-is — do not reorder or guess."
        )
    else:
        damage_section = "\n\nNo damage sequences were detected in the assets."

    prompt = (
        f"You are matching game entity names to sprite assets.\n\n"
        f"Available assets (filename: visual description):\n{asset_list}"
        f"{damage_section}\n\n"
        f"Game entities to match:\n{entities_list}\n\n"
        "For each entity, pick the best matching base sprite. "
        "If the entity matches a damage group, attach its damage_states from that group. "
        "Use null base if no asset is a reasonable match. Each file may only be used once."
    )
    response = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=1024,
        tools=[{"name": "emit_matches", "description": "Emit entity-to-asset matches", "input_schema": tool_schema}],
        tool_choice={"type": "tool", "name": "emit_matches"},
        messages=[{"role": "user", "content": prompt}],
    )
    tool_uses = [b for b in response.content if b.type == "tool_use"]
    if not tool_uses:
        return {}
    return tool_uses[0].input.get("matches", {})


class _AIMatch:
    def __init__(self, base: Path | None, damage_states: list[Path]):
        self.base = base
        self.damage_states = damage_states


def _ai_resolve_assets(asset_map: dict) -> dict[str, _AIMatch]:
    """Run Gemini vision + Claude matching. Returns {entity_name: _AIMatch}."""
    if not ASSETS_DIR.exists():
        return {}
    image_files = [
        p for p in ASSETS_DIR.rglob("*")
        if p.is_file() and p.suffix.lower() in EXTENSIONS
    ]
    if not image_files:
        return {}
    entities = [
        name for name, slot in asset_map.items()
        if slot.get("role") != "background"
    ]
    if not entities:
        return {}
    print(f"  ai-assets: analysing {len(image_files)} files via Gemini (descriptions + damage groups)…")
    analysis = _analyze_assets_gemini(image_files)
    if not analysis.descriptions:
        return {}
    print(f"  ai-assets: Gemini descriptions:\n{json.dumps(analysis.descriptions, indent=2)}")
    print(f"  ai-assets: Gemini damage groups:\n{json.dumps(analysis.damage_groups, indent=2)}")
    print(f"  ai-assets: matching {len(entities)} entities via Claude…")
    name_to_path = {p.name: p for p in image_files}
    raw_matches = _match_entities_claude(entities, analysis)
    print(f"  ai-assets: Claude matches:\n{json.dumps(raw_matches, indent=2)}")
    used: set[str] = set()
    result: dict[str, _AIMatch] = {}
    for entity in entities:
        entry = raw_matches.get(entity, {})
        base_name = entry.get("base") if isinstance(entry, dict) else entry
        damage_names = entry.get("damage_states", []) if isinstance(entry, dict) else []
        base_path = name_to_path[base_name] if base_name and base_name in name_to_path and base_name not in used else None
        if base_path:
            used.add(base_name)
        damage_paths = []
        for fname in damage_names:
            if fname and fname in name_to_path and fname not in used:
                damage_paths.append(name_to_path[fname])
                used.add(fname)
        result[entity] = _AIMatch(base=base_path, damage_states=damage_paths)
    return result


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

    # AI-first resolution: Gemini describes files, Claude picks best match per entity
    ai_matches = _ai_resolve_assets(asset_map)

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

    for entity_name, slot in asset_map.items():
        if slot.get("role") == "background":
            continue  # backgrounds resolved separately, always
        ai_match = ai_matches.get(entity_name)
        # 1. AI base match
        candidate = ai_match.base if ai_match else None
        if candidate in used_files:
            candidate = None
        # 2. Token-overlap fallback
        if candidate is None:
            candidate = next(
                (p for p in _candidate_files(entity_name) if p not in used_files),
                None,
            )
        # 3. Last-resort: unit-type entity → any unused character file
        if candidate is None and _tokens(entity_name) & UNIT_HINT_TOKENS:
            candidate = _character_fallback()
        if candidate is not None:
            used_files.add(candidate)
            img = _load_sprite(candidate)
            source = "ai" if ai_match and ai_match.base == candidate else "folder"
        else:
            img = _make_placeholder(entity_name)
            source = "placeholder"
        b64, raw_bytes = _encode_png_b64(img)
        total_bytes += raw_bytes
        # Encode damage state variants
        damage_states = []
        for dmg_path in (ai_match.damage_states if ai_match else []):
            if dmg_path not in used_files:
                used_files.add(dmg_path)
                dmg_img = _load_sprite(dmg_path)
                dmg_b64, dmg_bytes = _encode_png_b64(dmg_img)
                damage_states.append({"png_b64": dmg_b64, "w": dmg_img.width, "h": dmg_img.height})
                total_bytes += dmg_bytes
        entities[entity_name] = {
            "png_b64": b64,
            "w": img.width,
            "h": img.height,
            "source": source,
            "damage_states": damage_states,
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
