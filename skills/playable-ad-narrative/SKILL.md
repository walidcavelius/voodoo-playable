---
name: playable-ad-narrative
description: Pacing rules for the playable arc — instant onboarding without a tutorial, escalation, win/lose end-card. Optimized for the 5–15 second attention window of an ad.
---

# Playable ad narrative

A playable ad is **not a game demo**. It's a 10–30 second arc with one teachable moment, one peak, and a CTA. The user did not choose to play — assume they will close the tab if the first 2 seconds are unclear.

## The arc (target durations)

| Phase            | Target time | Goal                                                          |
|------------------|-------------|---------------------------------------------------------------|
| First frame      | 0 s         | Hint the action visually — finger icon, glowing tap target    |
| First interaction| < 3 s       | User has tapped; something visibly satisfying happens         |
| Onboarding       | 3–8 s       | Core loop is clear without text. One enemy. One success.      |
| Escalation       | 8–20 s      | Difficulty rises; player faces a real challenge               |
| Resolution       | 20–30 s     | Win or lose; transition to end-card                           |
| End-card         | —           | "Play Now" CTA, dominant button, no other distractions        |

## Onboarding without text

- Animated hand-tap icon shows where to tap, **looping** until the user taps
- First spawn / first hit must be visually disproportionate — extra particles, big shake
- Difficulty starts artificially low: first enemy has 1 HP, first wave is 1 unit
- No text instructions. If the visual doesn't communicate it, redesign the visual.

## Escalation

- Increase pressure on **one** axis only — usually spawn rate. Don't simultaneously raise enemy HP and speed and count.
- A "boss moment" or visual climax around the 60–70% mark of the arc creates memorability.

## Win condition

- Both a win path and a lose path must exist. **Always allow the player to win** within ~30 s if they tap competently.
- Losing must also feel fair — the end-card framing handles "you almost had it, install to keep playing."

## End-card

- Single dominant CTA. Button text: "Play Now" or "Install" or "Continue Playing"
- One line of context above: "Reach Level 50 in the full game" / "Build your kingdom"
- No multiple options, no "no thanks" link
- Triggers `mraid.open()` (see applovin-compliance)

## Forbidden

- Splash screens, logos, "loading..." text on the first frame (use a pre-rendered hint instead)
- Tutorials with text overlays
- Multiple different mechanics — pick one, polish it
- Fail states the user can't escape — always offer a tap to retry or proceed to end-card
