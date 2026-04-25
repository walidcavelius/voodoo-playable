---
name: juice-and-feel
description: Visual polish recipes for playable ads — screen shake, hit-pause, particle bursts, easing on UI numbers. Cheap effects that make a 5-minute prototype feel like a real game.
---

# Juice and feel

Playable ads live or die on the first 5 seconds. Every meaningful event needs a tiny payoff: a shake, a burst, a number popping. These recipes are deliberately simple.

## Screen shake

```js
let shakeMs = 0, shakeMag = 0;
const shake = (ms, mag) => { shakeMs = Math.max(shakeMs, ms); shakeMag = Math.max(shakeMag, mag); };
function applyShake(ctx) {
  if (shakeMs <= 0) return;
  const t = shakeMs / 200;            // decays from 1 to 0
  ctx.translate((Math.random() - .5) * shakeMag * t, (Math.random() - .5) * shakeMag * t);
  shakeMs -= 16;
}
```
Call `applyShake(ctx)` once per frame after `ctx.save()`. Trigger with `shake(200, 6)` on hit, `shake(400, 12)` on big events.

## Hit-pause (impact frames)

Freeze the simulation for 30–80 ms on important impacts. Massive perceived weight gain.

```js
let pauseMs = 0;
function update(dt) {
  if (pauseMs > 0) { pauseMs -= dt * 1000; return; }
  /* ... */
}
const hitPause = ms => { pauseMs = Math.max(pauseMs, ms); };
```

## Particle bursts

```js
const particles = [];
const burst = (x, y, n, color) => {
  for (let i = 0; i < n; i++) {
    const a = Math.random() * Math.PI * 2, s = 60 + Math.random() * 120;
    particles.push({ x, y, vx: Math.cos(a)*s, vy: Math.sin(a)*s, life: 1, color });
  }
};
function updateParticles(dt) {
  for (let i = particles.length - 1; i >= 0; i--) {
    const p = particles[i]; p.x += p.vx*dt; p.y += p.vy*dt; p.vy += 200*dt; p.life -= dt*2;
    if (p.life <= 0) particles.splice(i, 1);
  }
}
```

## Number tweens (score, HP)

When a number changes, animate it over 300 ms with `easeOutQuad`. Don't show raw values jumping.

## Audio cues

Every significant event (tap, hit, win, lose) needs a sound. Use the SFX clips extracted in stage 4. If silent, the playable feels broken.

## Forbidden

- Pixel-perfect spritesheets — too expensive in the timeline
- Tween libraries (gsap, anime.js) — DIY tweens are 10 lines
- Realistic lighting, normal maps — playable ads are flat 2D
