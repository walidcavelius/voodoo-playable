"""Tiny local server for the in-page AI variant button.

Usage:
    python scripts/variant_server.py          # listens on localhost:7744

The dev panel in the generated playable POSTs to /variant:
    { "tunables": { ... TUNABLES_META ... }, "brief": "rage mode" }

Returns:
    { "name": "...", "summary": "...", "overrides": { "key": value, ... } }

Requires ANTHROPIC_API_KEY in environment (or .env at repo root).
"""
from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

# Allow running from repo root or scripts/
repo_root = Path(__file__).parent.parent
sys.path.insert(0, str(repo_root))

from dotenv import load_dotenv
load_dotenv(repo_root / ".env")

import anthropic

PROMPT_PATH = repo_root / "prompts" / "v1" / "variant.md"
PORT = 7744
MODEL = "claude-sonnet-4-6"


def generate_variant(tunables: dict, brief: str) -> dict:
    if not PROMPT_PATH.exists():
        raise FileNotFoundError(f"variant prompt missing: {PROMPT_PATH}")
    prompt = PROMPT_PATH.read_text()

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY not set")
    client = anthropic.Anthropic(api_key=key)

    user_content = (
        "## tunables\n```json\n"
        + json.dumps(tunables, indent=2)
        + "\n```\n\n## brief\n"
        + brief
    )

    response = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        system=prompt,
        tools=[
            {
                "name": "emit_variant",
                "description": "Emit the variant overrides for this game.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "summary": {"type": "string"},
                        "overrides": {
                            "type": "object",
                            "additionalProperties": {"type": "number"},
                        },
                    },
                    "required": ["name", "summary", "overrides"],
                },
            }
        ],
        tool_choice={"type": "tool", "name": "emit_variant"},
        messages=[{"role": "user", "content": user_content}],
    )

    tool_uses = [b for b in response.content if b.type == "tool_use"]
    if not tool_uses:
        raise RuntimeError("no tool_use block in Claude response")
    return tool_uses[0].input


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[variant-server] {fmt % args}")

    def _send_json(self, status: int, body: dict):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(payload)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_POST(self):
        if self.path != "/variant":
            self._send_json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length))
        except json.JSONDecodeError as e:
            self._send_json(400, {"error": f"bad JSON: {e}"})
            return

        tunables = body.get("tunables", {})
        brief = body.get("brief", "").strip()
        if not brief:
            self._send_json(400, {"error": "brief is required"})
            return

        try:
            result = generate_variant(tunables, brief)
            self._send_json(200, result)
        except Exception as e:
            self._send_json(500, {"error": str(e)})


if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", PORT), Handler)
    print(f"variant-server listening on http://127.0.0.1:{PORT}")
    print("Open the playable with ?dev=1 and use the ⚡ AI Variant button.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")
