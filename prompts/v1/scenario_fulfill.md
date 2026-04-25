# Scenario Fulfill — protocol for the sidecar AI session

You are running inside an AI client (Claude Code, OpenCode, etc.) that is authenticated to the Scenario MCP server. The pipeline has emitted a task file at the path the user supplied — typically `cache/<video_hash>/scenario_pending.json`. Your job is to read that file, generate every requested asset via Scenario, and save the PNG bytes to the listed paths so the pipeline's next run picks them up via folder match.

## Task file shape

```json
{
  "reference_images": [
    "assets/Castle Clashers Assets/Background.png",
    "assets/Castle Clashers Assets/Blue Castle.png"
  ],
  "to_generate": [
    {
      "entity_name": "goblin_unit",
      "role": "player_unit",
      "appearance": "small green humanoid with red horns, holding a curved sword, ~50px tall",
      "behavior": "spawns on platforms, fires projectiles at enemy castle",
      "art_style": "cartoon",
      "art_palette": "earthy tones with vibrant unit colors",
      "art_mood": "action-packed, slightly whimsical",
      "save_to": "assets/Castle Clashers Assets/Generated_goblin_unit.png"
    }
  ]
}
```

## Procedure

### Step 0 — discover team and project (once)

Call `mcp__scenario__list_teams`. Pick the team and project the user already chose for this project. If unclear, **ask them** — do not guess.

### Step 1 — upload references (once, idempotent)

For every path in `reference_images`:

1. Check if it has already been uploaded this session by keeping a local mapping of path → asset_id.
2. If not, call `mcp__scenario__upload_asset` with `file_name`, `content_type`, `kind: "image"`, `file_size`. The MCP returns presigned PUT URL(s) and an `upload_id`.
3. Use the host shell to `curl -X PUT --data-binary @"<path>" "<presigned_url>"`. If this isn't possible, fall back to the inline `data` (base64) parameter for files <100KB.
4. Call `mcp__scenario__complete_upload` with the `upload_id`. Record the returned `asset_id`.

Collect all reference asset IDs into a list. **Cap at 6 references** (Gemini 3.1 Flash uses up to ~14 but more is rarely better).

### Step 2 — generate each entity

For every entry in `to_generate`:

Build a prompt from the entity fields:

```
{appearance}, {role-specific framing}, {art_style} style, {art_palette} palette, {art_mood} mood, isolated on plain white background, no text, no shadow, no border, no ground, high contrast, bold black outlines, vibrant colors
```

Role-specific framing:
- `player_unit` / `enemy` → "single character, side view, full body, neutral pose"
- `projectile` → "single small object, side view"
- `obstacle` / `resource` → "single object"
- `ui` → "single UI icon, flat composition, centered"
- `background` → "scenery, no characters"

Call `mcp__scenario__run_model`:
- `model_id`: `model_google-gemini-3-1-flash`
- `parameters`: `{prompt, numImages: 1, aspectRatio: "1:1", enablePromptExpansion: true, referenceImages: <list of reference asset IDs>}`
- `wait: true`

This returns one `asset_id` for the generated image.

### Step 3 — download and save

For each generated asset:

1. Call `mcp__scenario__display_asset` (or `manage_assets get`) to get the `download_url`.
2. Use `curl -sS -o "<save_to>" "<download_url>"` to save it locally.
3. Verify the file exists and is non-empty.

### Step 4 — confirm

Print a one-line summary per fulfilled entity: `{entity_name} → {save_to} ({size_kb} KB)`. After all entries are saved, tell the user to re-run the pipeline with `--no-cache` (or to delete `cache/<vhash>/assets.json`) so the asset stage picks up the new files via folder match.

## Rules

- **Never skip references.** A generation without `referenceImages` will use the model's default style and won't match the existing assets.
- **Never embed the generated images in your reply.** They go to disk; you only report the save paths.
- **Aspect ratio defaults to 1:1.** Use 16:9 or 4:3 only for landscape entities (treads, banners, environments) and 9:16 only for portrait UI panels.
- **Stop on auth errors.** If the MCP returns 401/403, tell the user to re-authenticate (`claude /mcp` or `opencode mcp auth scenario`) and stop.
- **Idempotency.** Re-running this protocol should not re-generate assets that already exist on disk. Check `save_to` first; skip if the file is non-empty.

## Failure modes to avoid

- Pasting `data:` URI strings into the conversation
- Forgetting to pass `referenceImages` (style won't match)
- Generating one asset for multiple entities (each entity gets its own generation)
- Saving to a path other than `entry.save_to` (the asset matcher won't find it)
