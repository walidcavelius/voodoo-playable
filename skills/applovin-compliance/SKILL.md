---
name: applovin-compliance
description: AppLovin / MRAID rules for playable ads — single file, mraid.open() CTA, mute-by-default, no scroll, fast-tap, end-card. Failing any of these means the ad won't ship.
---

# AppLovin / MRAID compliance

Playable ads run inside a `WebView` orchestrated by an ad SDK that exposes a global `mraid` object. Violating these rules either breaks distribution or gets the ad rejected during review.

## Single file, no external requests

- All HTML, CSS, JS, images, audio in **one HTML file**
- No `<link rel="stylesheet">` to a CDN, no `<script src="https://...">`, no `<iframe>`
- All assets inlined as `data:` URIs (base64) or generated at runtime via Canvas
- No `fetch()` / `XMLHttpRequest` to anything

## CTA — call-to-action

The playable must end with a tap target that opens the app store. Use `mraid.open(URL)` if available, fall back to `window.open`.

```js
function openStore() {
  const url = "https://example.com/app-store-link";  // replaced at codegen time
  if (typeof mraid !== "undefined" && mraid.open) {
    mraid.open(url);
  } else {
    window.open(url, "_blank");
  }
}
```

The end-card with this CTA must appear on win, on lose, and after N seconds of inactivity.

## Audio

- Start **muted**. Unmute on first user interaction (tap or pointerdown).
- Respect `mraid.isViewable()` — pause audio when the ad is not visible.

## Input

- Suppress page scroll, pinch-zoom, double-tap zoom on the playable container.
- `touch-action: none; user-select: none;` on the canvas.
- Use `pointerdown` for fast tap; do not rely on `click` (300 ms delay on some webviews).

## Viewport

- `<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover">`
- Canvas sized `100vw × 100vh` with letterbox bands.

## MRAID lifecycle

If `mraid` is defined, listen for `ready`, `viewableChange`, `stateChange`. Pause the loop when not viewable; resume on viewable.

```js
function onMraidReady() {
  mraid.addEventListener("viewableChange", v => v ? resume() : pause());
}
if (typeof mraid !== "undefined") {
  if (mraid.getState() === "loading") mraid.addEventListener("ready", onMraidReady);
  else onMraidReady();
}
```

## Forbidden

- Any tracking pixel, analytics, third-party SDK
- Auto-redirect to the store without a user tap
- Fake "X" close buttons that route to the CTA
- Network requests of any kind
