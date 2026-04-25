---
name: physics-canvas-2d
description: Lightweight 2D physics for Canvas-based playable ads — fixed-timestep loop, AABB collision, easing curves. No external libraries.
---

# Physics for Canvas 2D playables

When implementing movement, collision, or projectile behavior in a single-file Canvas 2D playable, follow these patterns. Keep it minimal — playable ads do not need a real physics engine.

## Game loop — fixed timestep with interpolation

Use `requestAnimationFrame` driving a fixed-timestep simulator with render interpolation. Do not run physics on the variable RAF dt.

```js
const STEP_MS = 1000 / 60;
let acc = 0, last = performance.now();
function frame(now) {
  acc += now - last; last = now;
  while (acc >= STEP_MS) { update(STEP_MS / 1000); acc -= STEP_MS; }
  render(acc / STEP_MS);
  requestAnimationFrame(frame);
}
```

## Collision — AABB only

Axis-aligned bounding box overlap is sufficient for ~99% of playable ad collision needs. Do not implement SAT, swept volumes, or rotated boxes.

```js
const overlap = (a, b) => a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
```

## Easing — small library, in code

```js
const easeOutQuad  = t => 1 - (1 - t) * (1 - t);
const easeInOutCub = t => t < .5 ? 4*t*t*t : 1 - Math.pow(-2*t+2, 3) / 2;
const easeOutBack  = t => { const c1=1.7,c3=c1+1; return 1 + c3*Math.pow(t-1,3) + c1*Math.pow(t-1,2); };
```

## Forbidden

- Box2D, Matter.js, planck-js — bloat past 5 MB once assets are inlined
- Verlet integration, springs, soft-body — overkill
- Collision response with mass, restitution, friction — use direct position correction
- Sub-stepping for tunnelling — bound velocities instead
