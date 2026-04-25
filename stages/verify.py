"""Stage 6 — Verify: Playwright loads the HTML, simulates taps, vision model critiques.

Claude Sonnet (default) or Gemini (provider="gemini") for the vision critique.
Up to 2 iterations. Hard timeout — fall back to the last working HTML on non-convergence.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
from pathlib import Path
from typing import List

import anthropic
from pydantic import BaseModel

DEFAULT_MAX_ITERATIONS = 2
HARD_TIMEOUT_S = 180
CLAUDE_VISION_MODEL = "claude-sonnet-4-6"
GEMINI_VISION_MODEL = "gemini-3.1-pro-preview"


# --- clients ---


def _claude_client() -> anthropic.Anthropic:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    return anthropic.Anthropic(base_url="https://api.anthropic.com")


def _gemini_client():
    from google import genai
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    return genai.Client(api_key=key)


# --- Playwright capture ---


def _take_screenshots(html_path: Path) -> list[bytes]:
    """Load HTML headlessly, simulate taps, return screenshots at t=0, t=5s, t=15s."""
    from playwright.sync_api import sync_playwright

    screenshots = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 720, "height": 1280})
        page.goto(html_path.resolve().as_uri())
        page.wait_for_timeout(500)

        screenshots.append(page.screenshot())  # t=0

        tap_x, tap_y = 360, 900  # portrait center-bottom — common interaction zone
        for _ in range(5):
            page.mouse.click(tap_x, tap_y)
            page.wait_for_timeout(1000)
        screenshots.append(page.screenshot())  # t=5s

        for _ in range(10):
            page.mouse.click(tap_x, tap_y)
            page.wait_for_timeout(1000)
        screenshots.append(page.screenshot())  # t=15s

        browser.close()
    return screenshots


# --- critique helpers ---


def _build_critique_prompt(semantic_spec: dict, prior_issues: list[str]) -> str:
    spec_summary = json.dumps(
        {
            "genre": semantic_spec.get("genre"),
            "coreLoop": semantic_spec.get("coreLoop"),
            "winCondition": semantic_spec.get("winCondition"),
            "loseCondition": semantic_spec.get("loseCondition"),
            "playerEntity": semantic_spec.get("playerEntity"),
            "controls": semantic_spec.get("controls"),
            "entities": [e.get("name") for e in semantic_spec.get("entities", [])],
        },
        indent=2,
    )
    prior_ctx = ""
    if prior_issues:
        prior_ctx = (
            "\n\nPrior issues already reported (focus on what persists or is new):\n"
            + json.dumps(prior_issues)
        )
    return (
        "You are QA-reviewing a playable mobile ad canvas game against its spec.\n\n"
        f"SemanticSpec:\n{spec_summary}{prior_ctx}\n\n"
        "Evaluate the three screenshots (t=0s, t=5s, t=15s) and answer:\n"
        "1. Is the game rendering (not blank/black)?\n"
        "2. Does t=5s show visible game entities?\n"
        "3. Does the visual communicate the core loop without text?\n"
        "4. Did taps produce visible state changes between t=0 and t=15s?\n"
        "5. Any crashes, frozen frames, or broken layouts?\n\n"
        'Return ONLY a JSON object: {"pass": <bool>, "issues": [<actionable strings>]}\n'
        "pass=true means the playable meets the bar. issues must be empty if pass=true."
    )


def _critique_claude(screenshots: list[bytes], semantic_spec: dict, prior_issues: list[str]) -> list[str]:
    client = _claude_client()
    content: list[dict] = []
    for i, shot in enumerate(screenshots):
        t = [0, 5, 15][i]
        content.append({"type": "text", "text": f"Screenshot at t={t}s:"})
        content.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/png",
                "data": base64.standard_b64encode(shot).decode(),
            },
        })
    content.append({"type": "text", "text": _build_critique_prompt(semantic_spec, prior_issues)})

    response = client.messages.create(
        model=CLAUDE_VISION_MODEL,
        max_tokens=1024,
        messages=[{"role": "user", "content": content}],
    )
    text = response.content[0].text.strip()
    text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
    text = re.sub(r"\n?```\s*$", "", text)
    result = json.loads(text)
    if result.get("pass"):
        return []
    return result.get("issues") or ["visual critique failed — no specific issues returned"]


class _CritiqueResult(BaseModel):
    pass_: bool = False
    issues: List[str] = []

    class Config:
        populate_by_name = True
        fields = {"pass_": {"alias": "pass"}}


def _critique_gemini(screenshots: list[bytes], semantic_spec: dict, prior_issues: list[str]) -> list[str]:
    from google.genai import types
    client = _gemini_client()

    parts: list = []
    for i, shot in enumerate(screenshots):
        t = [0, 5, 15][i]
        parts.append(f"Screenshot at t={t}s:")
        parts.append(types.Part.from_bytes(data=shot, mime_type="image/png"))
    parts.append(_build_critique_prompt(semantic_spec, prior_issues))

    response = client.models.generate_content(
        model=GEMINI_VISION_MODEL,
        contents=parts,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )
    text = response.text.strip()
    text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
    text = re.sub(r"\n?```\s*$", "", text)
    result = json.loads(text)
    if result.get("pass"):
        return []
    return result.get("issues") or ["visual critique failed — no specific issues returned"]


def _critique(
    screenshots: list[bytes],
    semantic_spec: dict,
    prior_issues: list[str],
    provider: str,
) -> list[str]:
    if provider == "gemini":
        return _critique_gemini(screenshots, semantic_spec, prior_issues)
    return _critique_claude(screenshots, semantic_spec, prior_issues)


# --- main entry point ---


def run(
    html_path: Path,
    semantic_spec: dict,
    *,
    technical_spec: dict | None = None,
    asset_manifest: dict | None = None,
    audio_manifest: dict | None = None,
    provider: str = "claude",
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
) -> dict:
    """Headless Playwright + vision critique against semantic_spec.

    provider: "claude" (default) or "gemini"
    max_iterations: number of codegen fix attempts before giving up (default 2)
    Returns: {"status": "pass"|"fail"|"degraded", "iterations": int, "issues": [str, ...]}
    """
    deadline = time.time() + HARD_TIMEOUT_S
    all_issues: list[str] = []
    html_snapshot: str | None = None

    can_fix = all([technical_spec, asset_manifest, audio_manifest])

    for iteration in range(max_iterations + 1):
        if time.time() > deadline:
            if html_snapshot is not None:
                html_path.write_text(html_snapshot)
            return {"status": "degraded", "iterations": iteration, "issues": all_issues}

        try:
            screenshots = _take_screenshots(html_path)
        except Exception as exc:
            all_issues.append(f"playwright error: {exc}")
            if html_snapshot is not None:
                html_path.write_text(html_snapshot)
            return {"status": "fail", "iterations": iteration, "issues": all_issues}

        issues = _critique(screenshots, semantic_spec, all_issues, provider)

        if not issues:
            return {"status": "pass", "iterations": iteration, "issues": []}

        for issue in issues:
            if issue not in all_issues:
                all_issues.append(issue)

        if iteration >= max_iterations or not can_fix:
            break

        if time.time() > deadline:
            if html_snapshot is not None:
                html_path.write_text(html_snapshot)
            return {"status": "degraded", "iterations": iteration, "issues": all_issues}

        html_snapshot = html_path.read_text()

        try:
            from stages import codegen as _codegen

            fixed_html = _codegen.generate(
                semantic_spec=semantic_spec,
                technical_spec=technical_spec,
                asset_manifest=asset_manifest,
                audio_manifest=audio_manifest,
                fix_issues=all_issues,
                provider=provider,
            )
            html_path.write_text(fixed_html)
        except Exception as exc:
            all_issues.append(f"codegen fix error: {exc}")
            html_path.write_text(html_snapshot)
            return {"status": "degraded", "iterations": iteration + 1, "issues": all_issues}

    if html_snapshot is not None:
        html_path.write_text(html_snapshot)
        return {"status": "degraded", "iterations": max_iterations, "issues": all_issues}

    return {"status": "fail", "iterations": max_iterations, "issues": all_issues}
