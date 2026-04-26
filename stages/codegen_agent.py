"""Stage 5 (agentic) — Codegen: Claude builds the playable section by section via tool calls.

Multi-turn loop where Claude:
  1. Calls write_section() to lay down named JS/HTML chunks
  2. Calls read_section() to review and revise what it wrote
  3. Calls get_asset_info() to query sprite dimensions and damage states on demand
  4. Calls finalize_html() when all sections are ready — we assemble the final file

This produces better coherence than one-shot generation: Claude reasons about each
section before writing the next, can self-correct within the same context window,
and never has to hold the full output in one completion.

Assets are still injected post-call via the /*ASSETS_INJECTION*/ sentinel to keep
Claude's token usage focused on game logic, not base64 blobs.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import anthropic

PROMPT_PATH = Path("prompts/v1/codegen.md")
SKILLS_DIR = Path("skills")
EXAMPLES_DIR = Path("examples")

MODEL = "claude-opus-4-7"
MAX_TOKENS = 16000   # per turn; total output is spread across many turns
MAX_TURNS = 30       # safety ceiling on the agentic loop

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

SECTION_ORDER = [
    "config",
    "state",
    "input",
    "renderer",
    "game_loop",
    "scene_manager",
    "ui",
    "dev_panel",
    "bootstrap",
]


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "write_section",
        "description": (
            "Write or overwrite a named section of the game. Sections are assembled in a fixed order "
            "into the final <script> block. Call this for each logical chunk: config, state, input, "
            "renderer, game_loop, scene_manager, ui, dev_panel, bootstrap. "
            "You may also use arbitrary names for helper modules."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Section identifier, e.g. 'config', 'renderer'"},
                "code": {"type": "string", "description": "The JavaScript source for this section"},
            },
            "required": ["name", "code"],
        },
    },
    {
        "name": "read_section",
        "description": "Read back a section you previously wrote. Use this to review before building dependent sections.",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Section identifier to read"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "list_sections",
        "description": "List all section names written so far, in assembly order.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_asset_info",
        "description": (
            "Get metadata for a named asset: pixel dimensions and number of damage states. "
            "Use this to size sprites correctly in the renderer without guessing. "
            "Do NOT call this expecting base64 — assets are injected post-generation."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "entity_name": {"type": "string", "description": "Entity name as it appears in ASSET_KEYS"},
            },
            "required": ["entity_name"],
        },
    },
    {
        "name": "list_assets",
        "description": "List all available entity asset keys with their pixel dimensions and damage state counts.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "finalize_html",
        "description": (
            "Signal that all sections are written. Provide the outer HTML shell "
            "(everything outside <script>: DOCTYPE, head, style, body with canvas). "
            "The pipeline assembles sections into the script block and injects assets. "
            "The shell must contain exactly one <script> tag with /*ASSETS_INJECTION*/ as its first line."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "html_shell": {
                    "type": "string",
                    "description": (
                        "Full HTML from <!DOCTYPE html> through </html>, with a <script> block "
                        "containing only /*ASSETS_INJECTION*/ as a placeholder. "
                        "Section code will be injected after the sentinel."
                    ),
                },
            },
            "required": ["html_shell"],
        },
    },
]


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------

class AgentState:
    def __init__(self, asset_manifest: dict):
        self.sections: dict[str, str] = {}
        self.asset_manifest = asset_manifest
        self.html_shell: str | None = None

    def handle(self, tool_name: str, tool_input: dict) -> Any:
        if tool_name == "write_section":
            self.sections[tool_input["name"]] = tool_input["code"]
            return {"ok": True, "name": tool_input["name"], "chars": len(tool_input["code"])}

        if tool_name == "read_section":
            name = tool_input["name"]
            code = self.sections.get(name)
            if code is None:
                return {"error": f"section '{name}' not found", "available": list(self.sections)}
            return {"name": name, "code": code}

        if tool_name == "list_sections":
            known = [s for s in SECTION_ORDER if s in self.sections]
            extra = [s for s in self.sections if s not in SECTION_ORDER]
            return {"sections": known + extra}

        if tool_name == "get_asset_info":
            name = tool_input["entity_name"]
            entities = self.asset_manifest.get("entities", {})
            if name == "background":
                bg = self.asset_manifest.get("background", {})
                return {"entity": "background", "w": bg.get("w"), "h": bg.get("h"), "damage_states": 0}
            if name not in entities:
                return {"error": f"asset '{name}' not found", "available": list(entities)}
            e = entities[name]
            return {
                "entity": name,
                "w": e["w"],
                "h": e["h"],
                "damage_states": len(e.get("damage_states", [])),
            }

        if tool_name == "list_assets":
            result = {}
            for name, e in self.asset_manifest.get("entities", {}).items():
                result[name] = {"w": e["w"], "h": e["h"], "damage_states": len(e.get("damage_states", []))}
            bg = self.asset_manifest.get("background", {})
            if bg:
                result["background"] = {"w": bg.get("w"), "h": bg.get("h"), "damage_states": 0}
            return result

        if tool_name == "finalize_html":
            self.html_shell = tool_input["html_shell"]
            return {"ok": True, "sections_available": list(self.sections)}

        return {"error": f"unknown tool: {tool_name}"}


# ---------------------------------------------------------------------------
# Helpers (reused from codegen.py)
# ---------------------------------------------------------------------------

def _client() -> anthropic.Anthropic:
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


EXAMPLE_BUDGET_CHARS = 20_000


def _strip_data_uris(html: str) -> str:
    html = re.sub(r'data:image/[\w.+-]+;base64,[A-Za-z0-9+/=]+', 'data:image/png;base64,<OMITTED>', html)
    html = re.sub(r'data:audio/[\w.+-]+;base64,[A-Za-z0-9+/=]+', 'data:audio/ogg;base64,<OMITTED>', html)
    return html


def _read_examples() -> str:
    htmls = sorted(EXAMPLES_DIR.rglob("*.html"))[:2] if EXAMPLES_DIR.exists() else []
    if not htmls:
        return "(no example playables provided)"
    chunks = []
    for p in htmls:
        stripped = _strip_data_uris(p.read_text())
        if len(stripped) > EXAMPLE_BUDGET_CHARS:
            stripped = stripped[:EXAMPLE_BUDGET_CHARS] + "\n<!-- ... truncated ... -->\n</body>\n</html>"
        chunks.append(f"### Example: {p.name}\n\n```html\n{stripped}\n```")
    return "\n\n---\n\n".join(chunks)


def _build_assets_injection(asset_manifest: dict, audio_manifest: dict) -> str:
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
        f"const __SILENT_STUB = {silent_stub};\n"
        "const SOUNDS = new Proxy(__SOUND_MAP, { get(t, k){ return t[k] || __SILENT_STUB; } });"
    )


def _assemble_html(state: AgentState, asset_manifest: dict, audio_manifest: dict) -> str:
    """Stitch sections into the shell and inject assets."""
    shell = state.html_shell
    if not shell:
        raise RuntimeError("agent never called finalize_html")
    if INJECTION_SENTINEL not in shell:
        raise RuntimeError(f"html_shell is missing {INJECTION_SENTINEL!r}")

    # Assemble sections in order, then any extras
    ordered = [state.sections[s] for s in SECTION_ORDER if s in state.sections]
    extras = [state.sections[s] for s in state.sections if s not in SECTION_ORDER]
    combined_js = "\n\n".join(ordered + extras)

    injection = _build_assets_injection(asset_manifest, audio_manifest)
    # Replace sentinel with injection + all section code
    html = shell.replace(INJECTION_SENTINEL, injection + "\n\n" + combined_js, 1)

    if "</html>" not in html.lower():
        raise RuntimeError("assembled HTML is missing </html>")
    return html


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def generate(
    *,
    semantic_spec: dict,
    technical_spec: dict,
    asset_manifest: dict,
    audio_manifest: dict,
    fix_issues: list[str] | None = None,
) -> str:
    """Run the agentic codegen loop and return the assembled HTML."""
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
            "The previous generation had these verified issues. Address every one:\n"
            + "\n".join(f"- {issue}" for issue in fix_issues)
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
        + "\n\n---\n\n"
        "Use the available tools to build the playable section by section:\n"
        "1. Call `list_assets` first to see exact sprite dimensions.\n"
        "2. Write sections in order: config → state → input → renderer → game_loop → scene_manager → ui → dev_panel → bootstrap.\n"
        "3. Call `read_section` to review a section before writing a dependent one.\n"
        "4. Call `finalize_html` last with the outer HTML shell (head + style + body skeleton). "
        "The shell's <script> must contain only `/*ASSETS_INJECTION*/` — section code is injected automatically.\n"
        "Damage state assets are available as ASSETS[\"entity_name__damage_0\"], ASSETS[\"entity_name__damage_1\"], etc."
    )

    client = _client()
    state = AgentState(asset_manifest)

    messages: list[dict] = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": static_block, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": dynamic_block},
            ],
        }
    ]

    for turn in range(MAX_TURNS):
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            tools=TOOLS,
            messages=messages,
        )

        # Append assistant turn
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "end_turn":
            # Claude stopped without calling finalize_html — check if shell is set
            if state.html_shell:
                break
            raise RuntimeError("agent stopped before calling finalize_html")

        if response.stop_reason == "max_tokens":
            raise RuntimeError(f"agent turn {turn} hit max_tokens — section too large")

        if response.stop_reason != "tool_use":
            raise RuntimeError(f"unexpected stop_reason: {response.stop_reason}")

        # Process all tool calls in this turn
        tool_results = []
        finalized = False
        for block in response.content:
            if block.type != "tool_use":
                continue
            result = state.handle(block.name, block.input)
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": json.dumps(result),
            })
            section_count = len(state.sections)
            print(f"  agent turn {turn+1}: {block.name}({block.input.get('name', '')}) "
                  f"[{section_count} sections]")
            if block.name == "finalize_html":
                finalized = True

        messages.append({"role": "user", "content": tool_results})

        if finalized:
            break
    else:
        raise RuntimeError(f"agent did not finalize within {MAX_TURNS} turns")

    print(f"  agent done: {len(state.sections)} sections → assembling HTML")
    return _assemble_html(state, asset_manifest, audio_manifest)
