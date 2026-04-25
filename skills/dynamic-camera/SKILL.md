# Skill: dynamic-camera

## Purpose

Make the canvas feel alive and large by acting as a "Director": zoom out to show scale, zoom in on impact, shake on collision. Do NOT move game objects — transform the canvas context instead.

## Camera object

Add to CONFIG (with TUNABLES_META entries, role="feel"):

```js
const CONFIG = {
  // ... other tunables ...
  camera: {
    zoomMin:    0.5,   // widest zoom (many entities on screen)
    zoomMax:    1.5,   // tightest zoom (just the player)
    zoomSpeed:  0.05,  // LERP factor per frame
    panSpeed:   0.05,
    padding:    80,    // logical px padding around bounding box
    shakeDuration: 100, // ms
    shakeMagnitude: 8,  // logical px
  },
};
```

Declare the camera state object at the top of the script, outside any function:

```js
const camera = { x: 360, y: 640, zoom: 1, targetZoom: 1, shakeUntil: 0 };
```

## Bounding-box logic (called every frame)

```js
function cameraUpdate(dt) {
  // Collect only alive, on-screen entities that drive the action.
  // Exclude dead entities and anything off-screen to prevent wild zoom-outs.
  const active = entities.filter(e => e.alive && e.y > -200 && e.y < LOGICAL_H + 200);
  if (active.length === 0) return;

  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const e of active) {
    minX = Math.min(minX, e.x); maxX = Math.max(maxX, e.x);
    minY = Math.min(minY, e.y); maxY = Math.max(maxY, e.y);
  }

  const bw = maxX - minX + CONFIG.camera.padding * 2;
  const bh = maxY - minY + CONFIG.camera.padding * 2;

  // Target zoom: fit the bounding box into the logical viewport
  const zoomByW = LOGICAL_W / Math.max(bw, 1);
  const zoomByH = LOGICAL_H / Math.max(bh, 1);
  camera.targetZoom = Math.min(zoomByW, zoomByH, CONFIG.camera.zoomMax);
  camera.targetZoom = Math.max(camera.targetZoom, CONFIG.camera.zoomMin);

  // Target pan: center of the bounding box
  const targetX = (minX + maxX) / 2;
  const targetY = (minY + maxY) / 2;

  // LERP
  camera.zoom += (camera.targetZoom - camera.zoom) * CONFIG.camera.zoomSpeed;
  camera.x    += (targetX - camera.x) * CONFIG.camera.panSpeed;
  camera.y    += (targetY - camera.y) * CONFIG.camera.panSpeed;
}
```

## Screen shake

Trigger on major collision (castle hit, player death, big explosion):

```js
function cameraShake() {
  camera.shakeUntil = performance.now() + CONFIG.camera.shakeDuration;
}
```

## Canvas transformation — wrap the entire draw world in this

```js
function drawWorld() {
  ctx.save();

  // Apply shake offset if active
  let shakeX = 0, shakeY = 0;
  if (performance.now() < camera.shakeUntil) {
    shakeX = (Math.random() - 0.5) * 2 * CONFIG.camera.shakeMagnitude;
    shakeY = (Math.random() - 0.5) * 2 * CONFIG.camera.shakeMagnitude;
  }

  ctx.translate(LOGICAL_W / 2 + shakeX, LOGICAL_H / 2 + shakeY);
  ctx.scale(camera.zoom, camera.zoom);
  ctx.translate(-camera.x, -camera.y);

  // ---- draw background, entities, projectiles, UI anchored to world ----
  drawBackground();
  drawEntities();
  drawProjectiles();

  ctx.restore();

  // HUD elements (health bars, score) are drawn AFTER restore so they stay fixed
  drawHUD();
}
```

## Integration checklist

- [ ] Call `cameraUpdate(dt)` once per game tick, inside the play scene only (not boot or endcard).
- [ ] Call `drawWorld()` instead of drawing directly on ctx.
- [ ] Add `camera.x`, `camera.y`, `camera.zoom` to CONFIG/TUNABLES_META with `role: "feel"`.
- [ ] Trigger `cameraShake()` from collision/hit handlers.
- [ ] On scene reset, snap camera without LERP: `camera.x = ...; camera.zoom = 1;` before re-enabling LERP.

## Notes

- LERP factor 0.05 ≈ 60 fps smooth. If using a fixed-step loop at a different rate, scale accordingly: `LERP = 1 - Math.pow(1 - 0.05, dt / (1000/60))`.
- Never let `camera.zoom` go below `CONFIG.camera.zoomMin` or the bounding-box edges will clip.
- The 9:16 aspect ratio is maintained automatically because the canvas logical size stays 720×1280 — only the view origin and scale change.
- For the endcard scene, snap camera back to `{x: 360, y: 640, zoom: 1}` instantly so the CTA button is always centered.
