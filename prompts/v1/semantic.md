# SemanticSpec — Gemini prompt v2

You will be shown a short gameplay/ad video. Produce a single JSON object describing **the gameplay in enough detail that a developer could faithfully reproduce it without ever watching the video**. This is the ground truth for downstream code generation.

**Bias toward specificity over brevity.** The game name and genre alone are not enough — there are hundreds of "lane defense" games and they play very differently. Capture what makes *this* game *this* game.

## Output schema

Return JSON matching this schema. No prose before or after. No markdown fences.

```json
{
  "title": "<short title or working name; '<unknown>' if unclear>",
  "genre": "lane-defense | runner | shooter | merge | puzzle | tower | idle | clicker | rpg | platformer | other",

  "elevator_pitch": "<2–3 sentences: what the player does, what they're trying to achieve, what makes it satisfying>",

  "primary_input": {
    "verb": "throw | drag-and-release | tap | hold | swipe | drag | tilt | flick | slide | pinch",
    "what_player_directly_controls": "<the single thing the player's finger is moving in the moment of action — e.g. 'a projectile aim line', 'the player character's position', 'a slingshot pullback'>",
    "what_happens_on_release_or_tap": "<the in-game effect at the moment input completes — e.g. 'a projectile launches along the dragged trajectory and arcs toward the target'>",
    "literal_motion_description": "<narrate it as if for a blindfolded person: 'the player's finger touches inside their castle, drags upward toward the enemy, releases, and a projectile flies along that path'. One sentence, all motion, no game-world abstractions like 'deploys' or 'spawns'.>"
  },

  "core_loop": "<4–8 sentences. The smallest repeated unit of gameplay, end-to-end. Be concrete: 'player taps a unit icon at the bottom; the selected unit appears on a platform inside the player's castle; the unit auto-fires rockets at the enemy castle which is rolling toward them; player must keep deploying units faster than the cooldown to apply continuous damage; when the enemy castle's HP bar empties, the player wins.' Mention costs, cooldowns, resources, feedback.>",

  "arena": {
    "layout": "<e.g. 'vertical lane: player at bottom half, enemy at top half, castles converge along the vertical axis'>",
    "camera": "static | scrolling-vertical | scrolling-horizontal | follows-player | zooms-on-action",
    "regions": [
      "<each named region of the screen and its purpose, e.g. 'top quarter: enemy castle and approach lane', 'bottom quarter: unit selection bar with 3 unit icons + cooldown timers'>"
    ],
    "convergence": "player-static-enemy-approaches | both-converge | player-approaches-enemy-static | none"
  },

  "entities": [
    {
      "name": "<snake_case>",
      "role": "player_unit | enemy | projectile | resource | obstacle | ui | background | environment",
      "appearance": "<concrete: silhouette, dominant colors, era, distinguishing features. e.g. 'small green humanoid with red horns, holding a curved sword, ~50px tall'>",
      "behavior": "<2–4 sentences. movement pattern, what triggers it, what it interacts with, how it dies/disappears, special abilities>",
      "spawn": "<where and when it appears: 'appears on a platform inside the player castle when the player taps its icon and the cooldown is ready' or 'enters from top of screen every 6s'>",
      "approx_count_visible": "<integer or range, e.g. '3–6 at once' or '1' or 'unlimited until destroyed'>"
    }
  ],

  "interactions": [
    {
      "trigger": "<concrete user action: 'tap unit icon in bottom bar', 'drag from castle toward enemy', 'tap anywhere on screen'>",
      "effect": "<what happens in the game world: 'spawns one of that unit type on a free platform inside the player castle'>",
      "cost": "<resource/cooldown spent, or 'none'>",
      "feedback": "<what the player sees and hears immediately: 'icon flashes white, unit pops in with a small puff of smoke, deploy SFX'>"
    }
  ],

  "progression": "<3–5 sentences on how the game escalates over the course of the ad. New units? Faster spawns? Bigger enemies? Specific moments at ~5s, ~15s, ~25s.>",

  "climax_moment": "<one paragraph describing the peak/turning point of the ad — the moment most likely to make a viewer want to install. e.g. 'around the 18s mark, the enemy castle reaches close range and starts dealing rapid damage; the player has just unlocked a third unit type which fires explosive rounds; deploying three of them in a row finishes the enemy castle in a satisfying explosion with screen shake.'>",

  "win_condition": "<concrete: 'reduce enemy castle HP from 100 to 0 by accumulating projectile damage'>",
  "lose_condition": "<concrete: 'player castle HP reaches 0 from continuous enemy projectile damage'>",
  "expected_win_time_s": "<integer estimate: how many seconds of competent play to win>",

  "signature_details": [
    "<each item is something that, if missing, would make the recreation feel like a different game. things that override genre defaults. e.g. 'castles ROLL toward each other on tank treads — neither is stationary', 'units fire from inside the castle, not from a fixed lane', 'projectiles arc rather than fly straight'>"
  ],

  "ad_specific": {
    "first_frame": "<what the very first frame shows: 'player castle already mid-combat with one unit deployed, finger icon hovering over a unit button'>",
    "first_interaction_at_s": "<float — when the user is first prompted/expected to tap. <3s for a good ad>",
    "tap_hint": "<how the ad signals where to tap: 'pulsing finger icon over the bottommost unit button'>",
    "end_card": "<what plays at the end: 'win screen with castle confetti, then a Play Now button below the title logo'>"
  },

  "art": {
    "style": "<cartoon | pixel | low-poly-3D | vector | painterly | photoreal | other>",
    "palette": "<concrete dominant colors, e.g. 'sandy browns and teal sky with bright accent reds'>",
    "mood": "<comedic | tense | epic | cozy | chaotic>",
    "scale_feel": "<chibi/exaggerated proportions vs realistic | small intimate scale vs sweeping scale>"
  },

  "audio": {
    "music": "<style and energy, or 'none observed'>",
    "sfx_notes": [
      "<distinct SFX with what triggers it: 'soft pop on unit deploy', 'sharp metallic impact on projectile hit', 'low rumble during castle damage'>"
    ]
  },

  "specific_moments": [
    {
      "t_s": "<float: timestamp in the video>",
      "what": "<1 sentence: what is happening on screen>",
      "why_it_matters": "<1 sentence: what this tells us about the gameplay design>"
    }
  ],

  "difficulty": "easy | medium | hard"
}
```

## Rules

1. **Bias toward specificity.** "Player taps to spawn" is what 100 games do. "Player taps a unit icon at the bottom of the screen, which spawns the selected unit on the next free platform inside their *moving* castle, consuming a per-unit cooldown" is what *this* game does. Always prefer the second.

2. **`primary_input` is the most important field. Get this right or nothing else matters.** Identify the *single core action* the player repeats — the literal finger motion they perform over and over. UI scaffolding (menus, selection bars, score displays) is NOT the primary input. If the game shows a selection bar AND a throw motion, the primary input is the throw, not the selection. The selection is preparatory UI.

3. **Each `interactions[]` entry must correspond to one continuous touch event.** A drag-from-A-to-B-and-release is ONE interaction, not three. Only split into multiple entries when the player's finger lifts between them. If you find yourself describing a sequence like "tap → then drag → then release", that is one interaction.

4. **`signature_details` must contain at least 3 items.** If you can't name three things that distinguish this game from a generic example of its genre, you haven't watched closely enough. At least one of them should describe the player's literal physical action (the verb they perform). Examples:
   - "the player's finger drags from inside their castle outward and releases — projectiles arc along the dragged path, like a slingshot"
   - "tower stack: blocks must align horizontally or get sliced off — misalignment compounds and the tower narrows over time"
   - "merge runner: characters merge by walking onto the same lane, not by tapping"

5. **`specific_moments` must have at least 3 entries.** Anchor your description in concrete frames at concrete timestamps. This grounds the rest of the spec.

6. **Use snake_case** for entity names so downstream stages can reference them as keys.

7. **`genre` must be from the listed values.** Add `"other"` if nothing fits and let `core_loop` / `signature_details` carry the load.

8. **Distinguish gameplay from ad framing.** `ad_specific` is the only place to describe ad scaffolding (logos, end-card, "Download Now"). Everywhere else, describe the game underneath the ad.

9. **No marketing language.** Describe what's on screen, not what the ad is selling. "Action-packed gameplay!" is useless. "Enemy castles spawn from the top edge every 6 seconds and march downward at constant speed" is useful.

## Failure modes to avoid

- Returning markdown fences around the JSON
- Adding fields not in the schema
- Treating UI buttons as gameplay entities (use `role: "ui"` only if they affect game state via interaction)
- Generic genre descriptions when the game has clear distinguishing mechanics
- Skipping `signature_details` because "the genre is enough" — it never is
- Glossing over the climax moment — that's what the ad is selling
- Estimating numbers you can't see; say "unknown" instead of guessing
- **Confusing UI flow with gameplay**: if a video shows "tap weapon icon → drag to throw", the gameplay is the *throw*. The weapon select is UI navigation. The primary_input.verb should be `throw`, not `tap`. The finger motion the player repeats hundreds of times in real play is the primary_input — the icon-tap happens once per weapon-switch.
- **Inferring complexity that isn't there**: if the player's finger never lifts between two motions, those motions are one interaction. Don't decompose continuous gestures into sequences just because they have multiple in-game effects.
