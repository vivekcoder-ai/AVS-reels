---
description: Permanent workspace rules for building @avs_alfaaz HTML scenes, extracting audio, syncing captions, and pushing safely to GitHub in avs-reels-pipeline.
---

# AVS Reels Pipeline — Always-On Rules (`@avs_alfaaz`)

Follow [AVS_SCENE_GUIDE.md](./AVS_SCENE_GUIDE.md) strictly on every scene request in this repository.

## Core Non-Negotiables

1. **File Pairing & Canvas Contract:**
   - Exact stem match: `audio_bank/<name>.mp3` (or `.wav`) → `scenes/<name>.html`.
   - Fixed vertical `1080×1920` @ 30 FPS (`<canvas id="c" width="1080" height="1920"></canvas>`).
   - Zero external CDNs (100% offline-safe self-contained HTML).
   - Expose pure deterministic `window.renderFrame(t)`, `window.seekTo(t)`, and `window.getDuration()` returning exact audio duration in seconds. Never use `Math.random()`, `requestAnimationFrame`, `setTimeout`, or `setInterval`.

2. **Visual Storytelling & Style:**
   - **Reference images apply to character style only** (tall minimalist rounded-coat bodies, warm shaded faces, expressive eyes) unless the user explicitly asks to copy the background/frame. Always build **full-bleed (`1080×1920`)** living environments — no dark matte window-box borders by default.
   - **Continuous animation over static slides:** Animate characters and worlds continuously (walking, blinking, writing, swinging doors, shattering objects, scattering coins/shards, flipping pages, shifting skies, drifting petals/steam) instead of image-by-image crossfades.
   - **Location continuity:** When the lyric describes someone entering the current place, animate them entering that same scene rather than hard-cutting away.
   - **Diegetic `AVS` watermarks:** Embed 2–3 subtle `AVS` / `A V S` marks physically inside real scene objects (glass etch, coin/ring/medallion engraving, book spine, chalkboard, doorway plate, water reflection). Never add a plain floating corner overlay.
   - **Mood truth & organic shapes:** Match palette/lighting to the shayari's actual emotion and use layered organic forms (bezier steam, feathered shafts, billowing clouds, curved water shimmer, tapered hair strands).

3. **Exact Caption Timing:**
   - Lock `DURATION` strictly to exact `ffprobe` audio length.
   - Sync every word/line to Groq Whisper timestamps **cross-checked with 0.25s RMS energy** (to catch repeated couplets Whisper can skip and exact breath/silence pauses).
   - Keep silence, instrumental, and audience-reaction gaps completely free of lyric text, and keep all typography inside the Instagram Reels safe zone.

4. **Secrets & Low-Lag Workflow:**
   - Read `GROQ_API_KEY`, `AVS_AUDIO_API_URL`, and `AVS_AUDIO_API_KEY` from gitignored `config/.env`. **Never** print, hardcode, or commit API keys or OAuth codes.
   - **Do NOT render final MP4 videos locally** (and avoid heavy local Blender Cycles renders) unless explicitly asked.
   - Default to **zero-lag instant Python static audits**; only run lightweight `540×960` Playwright snapshots when explicitly needed.

5. **Safe GitHub Pushes:**
   - Stage **only** intended paired files (`scenes/<name>.html`, `audio_bank/<name>.mp3`, doc/rule updates). Never stage `config/.env`, large `output/*.mp4` files, or unrelated local deletions.
   - Always `git pull --rebase --autostash origin main` before `git push origin main` when remote is ahead.
