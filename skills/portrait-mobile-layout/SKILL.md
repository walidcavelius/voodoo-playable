---
name: portrait-mobile-layout
description: Portrait-orientation Canvas layout for mobile playables — logical-resolution scaling, safe areas, touch input, no double-tap zoom.
---

# Portrait mobile layout

All Voodoo playables target portrait mobile viewports. The ad runs inside a fullscreen WebView; the playable must fill the viewport without scrolling.

## Logical resolution + scaling

Render against a fixed logical resolution (default `720 × 1280`). Scale to `100vw × 100vh` with letterbox bands.

```js
const LOGICAL_W = 720, LOGICAL_H = 1280;
const canvas = document.getElementById("game");
const ctx = canvas.getContext("2d");

function resize() {
  const dpr = window.devicePixelRatio || 1;
  const vw = window.innerWidth, vh = window.innerHeight;
  const scale = Math.min(vw / LOGICAL_W, vh / LOGICAL_H);
  canvas.style.width  = (LOGICAL_W * scale) + "px";
  canvas.style.height = (LOGICAL_H * scale) + "px";
  canvas.width  = LOGICAL_W * dpr;
  canvas.height = LOGICAL_H * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}
window.addEventListener("resize", resize);
resize();
```

Body styles: black background (letterbox bands), centered canvas.

```css
html, body { margin: 0; padding: 0; height: 100%; background: #000;
             overflow: hidden; touch-action: none; user-select: none;
             -webkit-tap-highlight-color: transparent; }
body { display: flex; align-items: center; justify-content: center; }
canvas { display: block; touch-action: none; }
```

## Touch input — coords in logical space

```js
function logicalCoords(evt) {
  const r = canvas.getBoundingClientRect();
  const x = (evt.clientX - r.left) / r.width  * LOGICAL_W;
  const y = (evt.clientY - r.top)  / r.height * LOGICAL_H;
  return { x, y };
}
canvas.addEventListener("pointerdown", e => { const p = logicalCoords(e); onTap(p); });
```

Don't bind `click` (300 ms delay on some WebViews). Don't bind `touchstart` if you've bound `pointerdown` — pointer events are unified.

## Safe area

iOS notch / Android cutout: leave 60 px padding at top, 100 px at bottom for primary UI. The center column (avoiding edges by ~40 px) is always safe.

## Orientation

Lock to portrait by laying out for portrait only — do not implement landscape branches. If the device is landscape, the letterbox is acceptable.

## Forbidden

- `position: fixed` with `vh` units (broken on iOS Safari WebView)
- CSS pixel coordinates in game logic — always convert to logical space
- Listening to multiple input event families (mouse + touch + pointer) — pick pointer
