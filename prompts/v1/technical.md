# TechnicalSpec — Claude prompt v1

You will receive a `SemanticSpec` describing **what a game is**. Your job is to emit a `TechnicalSpec` — the build plan that the codegen stage will use to produce a single-file HTML playable.

You must call the `emit_technical_spec` tool exactly once. Do not output any prose.

## What goes in the TechnicalSpec

### `tunables`

A flat dict of every parameter the game exposes. Each entry has `default`, `min`, `max`, optional `step`, and `role` ∈ `{pacing, feel, difficulty, cosmetic}`.

These tunables drive three things downstream: the in-code `CONFIG`, the auto-generated dev panel sliders, and the AI variant generator. So pick **2–4 tunables per role**, named with dot-paths (`spawn.cooldownMs`, `knight.speed`, `enemy.hpScaling`).

**Bounds heuristic:**

| Tunable kind                  | Default        | Min            | Max            |
|-------------------------------|----------------|----------------|----------------|
| Rates / speeds (px/s, ms)     | derived        | default × 0.4  | default × 2.5  |
| HP / damage scalars           | 1.0            | 0.5            | 3.0            |
| Counts (waves, max-on-screen) | derived (int)  | max(1, ⌊d×0.5⌋) | ⌈d × 3⌉        |
| Intervals (s, ms)             | derived        | default × 0.3  | default × 3    |
| Cosmetic flags / palettes     | as observed    | enum domain    | enum domain    |

Pick *plausible* defaults from the SemanticSpec's `progression`, `expected_win_time_s`, and `difficulty` hints — you don't need exact numbers, you need ones that produce a *playable* result.

**Tunables must reflect `signature_details`.** If a signature detail says "castles roll toward each other on tank treads", you need a `castle.speedPxPerS` tunable. If it says "projectiles arc rather than fly straight", you need `projectile.arcHeight`. Don't invent generic-genre tunables if the SemanticSpec calls for specific mechanics.

### `layout`

Always portrait. Logical resolution `[720, 1280]`. The `pattern` field comes from this **genre → pattern lookup**:

| `SemanticSpec.genre` | `layout.pattern`             |
|----------------------|------------------------------|
| `lane-defense`       | `lane-defense-vertical`      |
| `runner`             | `vertical-scroll`            |
| `shooter`            | `bottom-shooter`             |
| `merge`              | `grid-portrait`              |
| `puzzle`             | `grid-portrait`              |
| `tower`              | `vertical-stack`             |
| `idle`               | `vertical-stack`             |
| `other`              | `vertical-stack` (default; describe the layout in `scenes[].purpose`) |

### `scenes`

At minimum:
- `boot` — splash + animated tap hint, audio muted, decoding assets
- `play` — the core gameplay loop
- `endcard` — win/lose card with the "Play Now" CTA

Optional:
- `tutorial` — only if the genre genuinely requires more than one tap-hint frame to convey
- `intermission` — wave transitions for lane-defense, level transitions for puzzle

Each scene has `name`, `purpose` (one sentence), and `transitionsTo` (list of scene names reachable from this one).

### `assetMap`

Every entity in `SemanticSpec.entities` must appear here. Each entry:

```json
{
  "entityName": "<matches SemanticSpec entity name>",
  "role": "sprite | background | ui",
  "requiredFrames": 1,                // 1 for static; >1 for animated
  "fallbackPriority": ["folder", "extracted", "scenario"]
}
```

`requiredFrames > 1` only when the entity has visibly distinct animation states in the SemanticSpec (e.g., walking + attacking). Two-frame animation is enough for an ad — never request more than 4.

Add a synthetic `background` slot for the play scene, regardless of whether the SemanticSpec lists one — codegen needs something to draw under everything else.

## Constraints

1. **Tunables must produce a winnable game** at default values. If the bounds allow extreme settings that break the game, that's the variant generator's problem; defaults must be safe.
2. **Names are stable identifiers.** Use `snake_case` for entity names (already enforced in SemanticSpec), `dot.path` for tunables, `kebab-case` for layout patterns.
3. **No code-level types** in your output. No "function names", no "method signatures", no "class names". Stay at the spec level — codegen handles the code.
4. **The portrait pattern is non-negotiable.** Do not propose landscape or "responsive" layouts.
