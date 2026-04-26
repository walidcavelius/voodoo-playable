"""Stage 5 — Codegen: Claude Opus emits the single self-contained HTML file.

One Opus session. System: the codegen prompt (cached). User content: skills + examples
(cached as one block) + the dynamic specs/manifests (uncached). Output is the HTML
with a `/*ASSETS_INJECTION*/` sentinel that we substitute with the real base64 maps —
this keeps Claude's output cost focused on game logic, not on emitting megabytes of base64.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import anthropic

PROMPT_PATH = Path("prompts/v1/codegen.md")
SKILLS_DIR = Path("skills")
EXAMPLES_DIR = Path("examples")

MODEL = "claude-opus-4-7"
MAX_TOKENS = 50000   # high-fidelity playables run 30–50K tokens; truncation = broken HTML

# Skills loaded into the codegen session (sprite-extraction is for stage 4 only;
# variant-tuning is for the variant generator, not codegen).
CODEGEN_SKILLS = [
    "physics-canvas-2d",
    "juice-and-feel",
    "applovin-compliance",
    "portrait-mobile-layout",
    "playable-ad-narrative",
    "dynamic-camera",
    "tutorial",
]

INJECTION_SENTINEL = "/*ASSETS_INJECTION*/"


def _client() -> anthropic.Anthropic:
    """Pin base_url to api.anthropic.com.

    Bypasses any ANTHROPIC_BASE_URL override (e.g. Datadog's internal AI gateway)
    so the hackathon-credit key hits Anthropic directly.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    return anthropic.Anthropic(base_url="https://api.anthropic.com")


def _read_skills() -> str:
    chunks = []
    for name in CODEGEN_SKILLS:
        path = SKILLS_DIR / name / "SKILL.md"
        if path.exists():
            chunks.append(f"### Skill: {name}\n\n{path.read_text()}")
    return "\n\n---\n\n".join(chunks)


EXAMPLE_BUDGET_CHARS = 20_000  # per example; head + body open + start of script


def _strip_data_uris(html: str) -> str:
    """Replace base64 payloads in `data:` URIs with a placeholder."""
    html = re.sub(
        r'data:image/[\w.+-]+;base64,[A-Za-z0-9+/=]+',
        'data:image/png;base64,<OMITTED>',
        html,
    )
    html = re.sub(
        r'data:audio/[\w.+-]+;base64,[A-Za-z0-9+/=]+',
        'data:audio/ogg;base64,<OMITTED>',
        html,
    )
    return html


def _summarize_example(html: str) -> str:
    """Strip data URIs, then truncate to ~EXAMPLE_BUDGET_CHARS.

    Real Voodoo playables embed a multi-MB minified VSDK plus game code; that is
    not what we want Claude to mimic. The structural shell — meta tags, body
    skeleton, script entry, end-card pattern — sits in the first ~20 KB.
    """
    stripped = _strip_data_uris(html)
    if len(stripped) <= EXAMPLE_BUDGET_CHARS:
        return stripped
    omitted = len(stripped) - EXAMPLE_BUDGET_CHARS
    return (
        stripped[:EXAMPLE_BUDGET_CHARS]
        + f"\n\n<!-- ... [{omitted} chars omitted: minified VSDK + game logic + assets] ... -->\n"
        "</body>\n</html>"
    )


def _read_examples() -> str:
    htmls = sorted(EXAMPLES_DIR.rglob("*.html"))[:2]
    if not htmls:
        return "(no example playables provided yet — fall back on the structure described in the prompt)"
    chunks = []
    for p in htmls:
        chunks.append(f"### Example: {p.name}\n\n```html\n{_summarize_example(p.read_text())}\n```")
    return "\n\n---\n\n".join(chunks)


def _build_assets_injection(asset_manifest: dict, audio_manifest: dict) -> str:
    """Build the JS snippet that becomes ASSETS and SOUNDS at runtime."""
    assets: dict[str, str] = {}
    for name, e in asset_manifest.get("entities", {}).items():
        assets[name] = f"data:image/png;base64,{e['png_b64']}"
        for i, ds in enumerate(e.get("damage_states", [])):
            assets[f"{name}__damage_{i}"] = f"data:image/png;base64,{ds['png_b64']}"
    if "background" in asset_manifest:
        assets["background"] = f"data:image/png;base64,{asset_manifest['background']['png_b64']}"

    sounds: dict[str, str] = {}
    for clip in audio_manifest.get("clips", []):
        sounds[clip["name"]] = f"data:audio/ogg;base64,{clip['ogg_b64']}"

    # SOUNDS uses a Proxy so missing keys return a silent stub — playable code
    # commonly does `SOUNDS["x"].play()` and would crash if extraction missed
    # a clip the codegen referenced.
    silent_stub = (
        "{play:()=>Promise.resolve(),pause:()=>{},cloneNode:function(){return this;},"
        "currentTime:0,volume:1,muted:false,loop:false}"
    )
    return (
        "const ASSETS = Object.fromEntries(Object.entries("
        + json.dumps(assets)
        + ").map(([k,v])=>{const i=new Image();i.src=v;return [k,i];}));\n"
        "const __SOUND_MAP = Object.fromEntries(Object.entries("
        + json.dumps(sounds)
        + ").map(([k,v])=>[k,new Audio(v)]));\n"
        "const __SILENT_STUB = "
        + silent_stub
        + ";\n"
        "const SOUNDS = new Proxy(__SOUND_MAP, { get(t, k){ return t[k] || __SILENT_STUB; } });"
    )


def _strip_fences(html: str) -> str:
    """Defensively strip ```html ... ``` fences if Claude emits them despite the prompt."""
    s = html.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\n", "", s)
        s = re.sub(r"\n```\s*$", "", s)
    return s


def generate(
    *,
    semantic_spec: dict,
    technical_spec: dict,
    asset_manifest: dict,
    audio_manifest: dict,
    fix_issues: list[str] | None = None,
    grounding_hints: dict | None = None,
) -> str:
    """Generate the complete HTML for the playable.

    All assets/audio are inlined via the post-call injection, so Claude's output stays small.
    fix_issues: QA issues from a previous verify pass; Claude will address them.
    Returns the HTML source as a string.
    """
    if not PROMPT_PATH.exists():
        raise FileNotFoundError(f"prompt missing: {PROMPT_PATH}")

    system = PROMPT_PATH.read_text()
    skills = _read_skills()
    examples = _read_examples()

    asset_keys = {
        name: {"damage_states": len(e.get("damage_states", []))}
        for name, e in asset_manifest.get("entities", {}).items()
    }
    if "background" in asset_manifest:
        asset_keys["background"] = {"damage_states": 0}
    sound_keys = [c["name"] for c in audio_manifest.get("clips", [])]

    static_block = "## SKILLS\n\n" + skills + "\n\n## EXAMPLES\n\n" + examples

    fix_block = ""
    if fix_issues:
        fix_block = (
            "\n\n## QA_FIX_REQUIRED\n"
            "The previous generation had these verified issues. "
            "You MUST address every one of them in this new output:\n"
            + "\n".join(f"- {issue}" for issue in fix_issues)
        )

    grounding_block = ""
    if grounding_hints and grounding_hints.get("summary_text"):
        grounding_block = (
            "\n\n## GROUNDING_HINTS\n"
            "Pixel-accurate object positions from GroundingDINO. "
            "Use these to position UI overlays and buttons at their real on-screen locations. "
            "Do not invent positions that contradict these coordinates.\n\n"
            + grounding_hints["summary_text"]
        )

    dynamic_block = (
        "## SEMANTIC_SPEC\n```json\n"
        + json.dumps(semantic_spec, indent=2)
        + "\n```\n\n"
        "## TECHNICAL_SPEC\n```json\n"
        + json.dumps(technical_spec, indent=2)
        + "\n```\n\n"
        "## ASSET_KEYS\n"
        + json.dumps(asset_keys)
        + "\n\n## SOUND_KEYS\n"
        + json.dumps(sound_keys)
        + fix_block
        + grounding_block
        + "\n\nNow emit the playable HTML. Begin with `<!DOCTYPE html>`. "
        "Remember: include the literal `/*ASSETS_INJECTION*/` sentinel as the first line "
        "inside `<script>`."
    )

    client = _client()
    with client.messages.stream(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": static_block,
                        "cache_control": {"type": "ephemeral"},
                    },
                    {"type": "text", "text": dynamic_block},
                ],
            }
        ],
    ) as stream:
        for _ in stream.text_stream:
            pass  # drain; assembled response retrieved below
        response = stream.get_final_message()

    if response.stop_reason == "max_tokens":
        raise RuntimeError(
            f"codegen output truncated at MAX_TOKENS={MAX_TOKENS}; "
            "bump the limit. truncated HTML is unsafe to ship"
        )
    text_blocks = [b.text for b in response.content if b.type == "text"]
    if not text_blocks:
        raise RuntimeError("codegen response had no text content")
    html = _strip_fences(text_blocks[0])

    if INJECTION_SENTINEL not in html:
        raise RuntimeError(
            f"codegen output missing required sentinel {INJECTION_SENTINEL!r}; "
            "Claude did not follow the asset injection convention"
        )
    if "</html>" not in html.lower():
        raise RuntimeError(
            "codegen output is missing </html> closing tag; HTML appears truncated"
        )

    injection = _build_assets_injection(asset_manifest, audio_manifest)
    html = html.replace(INJECTION_SENTINEL, injection, 1)
    return html
