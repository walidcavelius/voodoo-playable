# Next Steps

---

## 1. Turn-based attack flow — pause between attacks

**Details:**
- When the enemy is attacking, all player input is locked (no card selection, no dragging).
- When the player fires, the enemy waits until the projectile resolves (hit or miss) before starting its turn timer.
- Add a visible `CONFIG.turn.pauseAfterHitMs` gap (~800 ms) between any hit and the next turn starting, so the player can read the impact before the next attack begins.
- Display a subtle "ENEMY TURN" / "YOUR TURN" banner fading in/out during transitions.

**Status:** Ready to implement

---

## 2. Enemy attack pacing — pause between volleys

**Details:**
- Replace the current fixed `fireTimer` with a two-phase timer: `CONFIG.enemy.thinkMs` (idle, enemy "decides") + `CONFIG.enemy.windupMs` (brief animation before firing).
- During `thinkMs` show the enemy castle doing a small rocking/charging animation.
- Minimum gap between consecutive enemy shots: `CONFIG.enemy.minGapMs` (~1 200 ms).
- Scales with wave number — later waves have shorter gaps.

**Status:** Ready to implement

---

## 3. Rework intro — attack teaser + full cinematic

**Details:**
- **Pre-game teaser (0 – 1.5 s):** Camera zooms in on the enemy castle; a single auto-fired rocket arcs across the screen and hits the player castle with the full explosion effect. This communicates the core loop before the player touches anything.
- **Full intro (1.5 – 3 s):** Camera pulls back to the wide battlefield view, the VS banner drops from the top, and the character cards slide in from the bottom.
- Use the existing `pre_game` state — just enrich the scripted events inside `simulateGameTick` for those first seconds.
- All timing driven by `CONFIG.intro.*` tunables.

**Status:** Ready to implement

---

## 4. Finger pointer on character — aim indicator

**Details:**
- When the player long-presses a character card, a ghost hand emoji / finger sprite appears in front of the selected character on the castle, pointing in the drag direction.
- The finger rotates to follow the aim vector in real time (same angle as the trajectory arc).
- Fades out on release (projectile fired).
- Finger asset should be a clean isolated hand/finger PNG (no background).

> ⚠️ **NEEDS ASSETS — status: pending**
> We need: `finger_pointer.png` — a hand/finger sprite pointing right (will be rotated in code). Transparent background, ~120×120 px.

---

## 5. Sleep / delay between player attack and enemy turn

**Details:**
- After the player's projectile resolves, insert a `CONFIG.turn.playerToEnemyDelayMs` (~1 000 ms) hold before the enemy fires.
- During this window the camera lingers on the impact point (`impactHoldUntil` already exists — extend its duration).
- No input accepted during this delay. Cards are greyed out visually.

**Status:** Ready to implement

---

## 6. Crazy explosion animations

**Details:**
- Extend the current `explode()` system with an optional `"mega"` tier triggered on castle kills or crits:
  - **Secondary ring burst:** 3 concentric shockwave rings fired 80 ms apart.
  - **Fire columns:** 6–8 vertical streaks of orange/yellow particles shooting upward from the impact point.
  - **Screen shake ramp:** magnitude doubles for 0.3 s then decays.
  - **Color flash sequence:** white → orange → transparent over 0.4 s instead of a single flash.
  - **Debris rain:** 20+ chunks, some with rotation (via `ctx.rotate` per chunk).
- Big hits already call `explode(x, y, color, true)` — add a third argument `"mega"` for this tier.

**Status:** Ready to implement

---

## 7. Characters holding guns — aiming pose

**Details:**
- When a player selects a unit and begins dragging to aim, swap the character sprite to a "holding gun / aiming" variant.
- Sprite should face the direction of aim (flip horizontally if aiming left).
- Revert to idle sprite on fire or cancel.

> ⚠️ **NEEDS ASSETS — status: pending**
> We need per character:
> - `red_cyclops_unit_aiming.png` — Cyclops holding weapon, aiming pose, transparent bg
> - `skeleton_unit_aiming.png` — Skeleton holding weapon, aiming pose, transparent bg
> - `green_goblin_unit_aiming.png` — Goblin holding weapon, aiming pose, transparent bg
>
> Each ~180×180 px, character facing right (code will flip for left-facing shots).

---

## 8. Life bar above each character + level indicator

**Details:**
- Small health bar rendered above every unit on the battlefield (~60 px wide, 8 px tall).
- Bar is green → yellow → red as HP drops (interpolated by `u.hp / u.maxHp`).
- To the left of the bar: a small level badge showing `Lv.{u.level}` starting at 1.
- Level badge is a tiny rounded rect with white text, no external assets needed (drawn with Canvas 2D).
- Castle also gets an upgraded HP bar in the HUD header replacing the current percentage text.

**Status:** Ready to implement

---

## 9. 8-directional crossing bird attack

**Details:**
- New projectile type `"bird_swarm"` — on fire, launches 8 bird projectiles simultaneously in all 8 cardinal/diagonal directions from the unit's position.
- Birds crossing paths visually pass through each other (no collision between same-team projectiles).
- Each bird deals reduced damage (`CONFIG.bird.damageFraction` of base, ~0.4×) but all 8 that hit count.
- Bird sprite faces its travel direction (rotated in code).

> ⚠️ **NEEDS ASSETS — status: pending**
> We need: `projectile_bird.png` — a small bird sprite (~40×24 px), facing right, transparent background. Will be rotated in code for all 8 directions.

---

## 10. Character selection bar — appears only on player turn

**Details:**
- All 3 unit types are available from round 1 (remove the timed unlock system).
- The character card bar at the bottom is **hidden** during the enemy turn and **slides up** when it becomes the player's turn.
- Slide-up animation: `transform: translateY(0)` from `translateY(120px)` over 250 ms ease-out (CSS transition on the overlay div, or manual lerp on canvas).
- Cards cannot be tapped while sliding in.

**Status:** Ready to implement

---

## 11. Red gradient flash when taking damage

**Details:**
- When the player castle takes a hit, the bottom ~30% of the screen flashes a red radial gradient vignette.
- Gradient: `rgba(200, 0, 0, 0.45)` at the bottom edge fading to transparent at ~40% screen height.
- Duration ~0.4 s, fades out with `decay` similar to the existing `flash` system.
- Add a separate `damageVignette` state object alongside `flash`.

**Status:** Ready to implement

---

## 12. Tombstone replaces dead characters

**Details:**
- When a unit's HP reaches 0, instead of splicing it immediately, play a death animation (unit shrinks + fades over 0.3 s), then replace `u.asset` with `"tombstone"` and keep it on the battlefield for 2 s before removing.
- Tombstone is drawn smaller (~40×50 px) at the unit's last position.

> ⚠️ **NEEDS ASSETS — status: pending**
> We need: `tombstone.png` — a simple pixel-art / flat-style gravestone, transparent background, ~80×100 px.

---

## 13. Wave system with special mechanics

**Details:**
- Introduce a `wave` counter. Each wave starts after the previous enemy is defeated.
- **Wave 1 (current):** Standard gameplay.
- **Wave 2:** Enemy fires spread shots (already exists as `fireMode: "spread"`). Introduce a **bonus circle** that appears at the center of the map — if the player's projectile passes through it, damage is doubled. Circle pulses visually (scale oscillation) and disappears after 8 s or one use.
- **Wave 3:** Enemy units spawn on the battlefield walking toward the player castle.
- **Wave 4+:** Combo of all above, increasing enemy HP and speed via `CONFIG.wave.hpMultiplier` and `CONFIG.wave.speedMultiplier`.
- Bonus circle is drawn with Canvas 2D (no asset needed) — glowing ring with rotating dashes.

**Status:** Ready to implement (bonus circle needs no new assets)

---

## 14. Economy system — earn money, upgrade player level

**Details:**
- Player earns gold on each hit: `CONFIG.economy.goldPerHit` (base 10) + bonus for crits/kills.
- Gold counter displayed in the HUD (coin icon + number).
- Between waves, an **upgrade panel** appears with two options:
  - **Upgrade Attack** (costs 50 gold): increases `CONFIG.rocket.damageScaling` by 0.25.
  - **Upgrade Speed** (costs 40 gold): increases projectile speed by 10%.
- Player level increments on each upgrade purchase, shown in the life bar badge (item 8).
- Coin icon drawn with Canvas 2D (yellow circle with `$` or `G`) — no asset needed unless we want a sprite.

> ⚠️ **NEEDS ASSETS — status: pending (optional)**
> Nice to have: `coin_icon.png` — a small gold coin sprite ~32×32 px for the HUD. Can be drawn in code as fallback.

---

## Asset summary — all pending items

| Asset | Used in | Size |
|---|---|---|
| `finger_pointer.png` | #4 Aim indicator | ~120×120 px |
| `red_cyclops_unit_aiming.png` | #7 Aiming pose | ~180×180 px |
| `skeleton_unit_aiming.png` | #7 Aiming pose | ~180×180 px |
| `green_goblin_unit_aiming.png` | #7 Aiming pose | ~180×180 px |
| `projectile_bird.png` | #9 Bird attack | ~40×24 px |
| `tombstone.png` | #12 Death state | ~80×100 px |
| `coin_icon.png` *(optional)* | #14 Economy HUD | ~32×32 px |
