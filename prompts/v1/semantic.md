# SemanticSpec — Gemini prompt v1

You will be shown a short gameplay video. Produce a single JSON object describing **what the game IS** — its mechanics, entities, and feel. **Do not** describe code, layout, screen positions, or implementation details. Another stage will translate your spec into a build plan.

## Output schema

Return JSON matching this schema exactly. No prose before or after. No markdown fences.

```json
{
  "genre": "lane-defense | runner | shooter | merge | puzzle | tower | idle | other",
  "playerEntity": "<short name of the unit/character the player controls or spawns>",
  "controls": "<one phrase: 'tap to spawn', 'swipe to dodge', 'drag to aim', etc.>",
  "winCondition": "<short phrase>",
  "loseCondition": "<short phrase>",
  "coreLoop": "<one or two sentences naming the smallest repeated action>",
  "entities": [
    {
      "name": "<short identifier, snake_case>",
      "role": "player_unit | enemy | projectile | resource | obstacle | ui | background",
      "behavior": "<one phrase describing what it does>",
      "visualDescription": "<one phrase: color, silhouette, era>"
    }
  ],
  "pacing": "<e.g. 'escalating waves every 10s', 'constant pressure', 'turn-based'>",
  "art": {
    "style": "<e.g. cartoon, pixel, low-poly 3D, vector>",
    "palette": "<e.g. medieval bright, neon synthwave, pastel>",
    "mood": "<e.g. comedic, tense, cozy>"
  },
  "audio": {
    "music": "<e.g. uptempo orchestral, chiptune, none observed>",
    "sfxNotes": ["<short phrase per distinct SFX, e.g. 'sword clang'>"]
  },
  "estimatedDifficulty": "easy | medium | hard"
}
```

## Rules

1. **No code-level detail.** Don't say "knight x-position", "spawn rate 1.2/s", "120px/s". Stay at the level of "knight walks toward enemy and attacks on contact."
2. **Use snake_case** for entity names so downstream stages can reference them as keys.
3. **One entity per distinct visual role.** If two enemies look identical, merge them into one entity.
4. **Entities must be exhaustive enough to play the game** but minimal enough to fit in a 5 MB HTML — typically 3–7 entities.
5. **`genre` must be one of the listed values.** If nothing fits, use `"other"` and write a clear `coreLoop`.
6. **No marketing language.** Describe what's on screen, not what the ad is selling.

## Failure modes to avoid

- Returning markdown fences around the JSON
- Adding fields not in the schema
- Treating UI buttons as gameplay entities (put them under `role: "ui"` only if interactive)
- Describing the *ad framing* (logos, end-cards, "download now" text) rather than the gameplay
