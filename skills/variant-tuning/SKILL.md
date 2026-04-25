---
name: variant-tuning
description: Heuristics for the AI variant generator — how to translate a one-line vibe ("rage mode", "wholesome", "8-second dash") into concrete tunable shifts within bounds.
---

# Variant tuning

When asked to generate a named variant from the `tunables` schema, the goal is a **playable** variant that *feels* like the brief. Not extreme, not random — purposeful within the declared bounds.

## Inputs

- `tunables`: each has `default`, `min`, `max`, `role` (one of `pacing` | `feel` | `difficulty` | `cosmetic`)
- A brief: a few words describing the desired vibe

## Output

JSON with a `name`, a one-line `summary`, and an `overrides` map (subset of tunables, with values within bounds). Values not in `overrides` keep their default.

## Recipes

| Brief            | Pattern                                                                 |
|------------------|-------------------------------------------------------------------------|
| `easy`           | `difficulty` × 0.7, `pacing` × 0.8, `feel` unchanged                    |
| `hard`           | `difficulty` × 1.5, `pacing` × 1.3, `feel` unchanged                    |
| `chaos`          | `pacing` near max, `difficulty` × 1.2, `feel` toward extremes           |
| `short` (8 s)    | `pacing` × 2.5, win condition reachable in ~8 s of competent play       |
| `wholesome`      | `cosmetic`-only changes (palette, mood); gameplay near defaults         |
| `boss-rush`      | One large enemy variant with high HP, slow spawn rate                   |
| `glass-cannon`   | Player damage × 2, player HP × 0.4                                      |

## Rules

1. **Always within bounds.** Clamp every output value to `[min, max]`.
2. **Stay playable.** If the brief implies "very hard", err toward the lower end of "very hard" — a variant that's literally unwinnable is worthless.
3. **Tweak few knobs, not all.** A good variant changes 2–4 tunables. Touching everything muddies the identity.
4. **Round meaningfully.** Integer counts stay integer; decimals to 1 or 2 places.
5. **Name it.** A short, memorable name is part of the output.

## Anti-patterns

- Setting every value to max ("chaos" doesn't mean random)
- Touching `cosmetic` for difficulty briefs (palette doesn't change difficulty)
- Generating 5 variants that are essentially the same — diversify across the recipe space
