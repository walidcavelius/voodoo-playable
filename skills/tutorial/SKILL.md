---
name: tutorial
description: Intro teaser state machine for playable ads — 2-second auto-play cinematic, animated ghost-hand tap hint, then interactive gameplay. Hooks the player in the first 3 seconds.
---

# Intro teaser

Every playable must open with a 3-phase intro before handing control to the player. This maximises retention in the first 3 seconds — the period ad networks measure most closely.

## State machine

Add `"pre_game"` and `"hint"` before `"play"` in your scene/state enum. The full boot flow is:

```
boot → pre_game (2 s auto-play) → hint (hand pulse, 1 s min) → play (first touch)
```

### Phase 1 — `pre_game` (auto-play cinematic, 2 s)

Run the game simulation silently for `CONFIG.intro.autoPlayMs` milliseconds (default 2000). Entities move, attacks happen, damage numbers appear — the game shows its core loop without player input.

```js
// In your game-loop update():
if (state === "pre_game") {
  simulateGameTick(dt);          // same logic as play, but no input processed
  preGameElapsed += dt;
  if (preGameElapsed >= CONFIG.intro.autoPlayMs) {
    state = "hint";
    hintStartMs = performance.now();
  }
}
```

`simulateGameTick` must be the exact same function used during `"play"` — no code duplication.

### Phase 2 — `hint` (ghost hand, until first touch)

Overlay a pulsing hand SVG on the canvas via an absolutely-positioned `<div id="hint-overlay">`. The hand bounces over the primary interaction zone (derived from `SEMANTIC_SPEC.primary_input`).

```html
<!-- Injected by initHintOverlay() — do not put this in the static HTML -->
<div id="hint-overlay" style="
  position:fixed; inset:0; pointer-events:none; z-index:10;
  display:flex; align-items:flex-end; justify-content:center; padding-bottom:30%;
">
  <div id="ghost-hand" style="font-size:72px; user-select:none;">👆</div>
</div>
```

```css
@keyframes finger-tap {
  0%, 100% { transform: scale(1) translateY(0px); }
  50%       { transform: scale(0.9) translateY(10px); }
}
#ghost-hand { animation: finger-tap 0.9s ease-in-out infinite; }
```

Position the hand over the interaction zone:
- **Lane-defense / tap-to-spawn**: bottom-center, above the unit bar
- **Runner / swipe**: center-left (swipe direction arrow variant)
- **Shooter / drag**: center of the cannon/turret
- **Merge / tap-grid**: center of the grid
- Default: bottom-center

Add a `"Tap to Play"` label below the hand in white bold text, 18 px, with a 1 px black text-shadow for contrast.

```js
function initHintOverlay() {
  const overlay = document.createElement("div");
  overlay.id = "hint-overlay";
  overlay.innerHTML = `
    <style>
      @keyframes finger-tap {
        0%,100% { transform:scale(1) translateY(0); }
        50%     { transform:scale(0.9) translateY(10px); }
      }
      #ghost-hand { animation: finger-tap 0.9s ease-in-out infinite; font-size:72px; }
      #hint-label { color:#fff; font:bold 18px/1 sans-serif;
                    text-shadow:0 1px 3px #000; margin-top:8px; text-align:center; }
    </style>
    <div style="display:flex;flex-direction:column;align-items:center;">
      <div id="ghost-hand">👆</div>
      <div id="hint-label">Tap to Play</div>
    </div>`;
  overlay.style.cssText =
    "position:fixed;inset:0;pointer-events:none;z-index:10;" +
    "display:flex;align-items:flex-end;justify-content:center;padding-bottom:28%;";
  document.body.appendChild(overlay);
}

function removeHintOverlay() {
  const el = document.getElementById("hint-overlay");
  if (el) {
    el.style.transition = "opacity 0.25s";
    el.style.opacity = "0";
    setTimeout(() => el.remove(), 260);
  }
}
```

Call `initHintOverlay()` when entering the `"hint"` state. Call `removeHintOverlay()` on the first `pointerdown` that transitions to `"play"`.

### Phase 3 — `play` (interactive)

```js
canvas.addEventListener("pointerdown", e => {
  if (state === "hint") {
    // Enforce minimum hint duration so the hand is always seen
    if (performance.now() - hintStartMs < CONFIG.intro.hintMinMs) return;
    removeHintOverlay();
    state = "play";
    audioCtx && audioCtx.resume();   // unmute on first interaction (MRAID compliance)
  }
  // ... normal play input handling
});
```

## CONFIG entries to add

```js
// Inside CONFIG (projected from TUNABLES_META):
intro: {
  autoPlayMs: 2000,   // duration of the auto-play cinematic
  hintMinMs:  800,    // minimum time the hand is shown before touch is accepted
}
```

Add matching entries to `TUNABLES_META`:
```js
"intro.autoPlayMs": { default:2000, min:500,  max:4000, role:"feel" },
"intro.hintMinMs":  { default:800,  min:200,  max:2000, role:"feel" },
```

## Integration checklist

- [ ] `state` enum includes `"pre_game"` and `"hint"` before `"play"`
- [ ] `simulateGameTick(dt)` is extracted so both `pre_game` and `play` share it
- [ ] `initHintOverlay()` called on `pre_game → hint` transition
- [ ] `removeHintOverlay()` called on first accepted touch in `hint` state
- [ ] `CONFIG.intro.*` tunables present and wired
- [ ] Audio unmute deferred to first `pointerdown` during `"play"` (not during `"hint"`)
- [ ] `pre_game` simulation runs at the same speed as real gameplay (no fast-forward)

## Anti-patterns

- Do NOT show the hint overlay during `pre_game` — the cinematic should play cleanly without UI clutter.
- Do NOT freeze the game simulation during `"hint"` — entities keep moving in the background.
- Do NOT accept input during `pre_game` — the player watches, not plays.
- Do NOT use a `setTimeout` for the `pre_game` duration — use the game loop's `elapsed` counter so it respects frame pauses.
