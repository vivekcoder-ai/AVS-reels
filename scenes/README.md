# AVS Hand-Crafted Scenes

Pair each audio file in `audio_bank/` with a matching HTML file here:

- `audio_bank/<name>.mp3` (or `.wav`)
- `scenes/<name>.html`

## Recommended HTML Contract
- Root `<canvas id="c" width="1080" height="1920"></canvas>`
- Expose `window.renderFrame = function(t) { ... }` where `t` is seconds (`0.0` → audio duration).
- Optional: expose `window.getDuration()` or let the renderer detect audio duration via FFmpeg/ffprobe.
