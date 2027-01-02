---
name: avs-scene-builder
description: >-
  End-to-end runbook for creating paired AVS Reels HTML scenes in
  avs-reels-pipeline: extracting audio from social links via the user's
  AVS Save Studio Cloud Run API, transcribing word-level Whisper timestamps
  plus RMS silence detection, building full-bleed continuously animated
  1080x1920 HTML scenes with diegetic AVS watermarks, running zero-lag static
  audits, and pushing paired files safely to GitHub. Use whenever the user
  sends a new reel link, uploads an audio file, or asks to build/update a
  scenes/<name>.html file.
---

# AVS Scene Builder

Run this exact workflow when creating or updating a scene in `avs-reels-pipeline`. Always follow [AGENTS.md](../../../AGENTS.md) and [AVS_SCENE_GUIDE.md](../../../AVS_SCENE_GUIDE.md).

## 1. Acquire Audio into `audio_bank/<name>.mp3`

- **If the user uploads an audio file:** Copy it into `audio_bank/<slug>.mp3` with a clean descriptive stem.
- **If the user sends a video/reel URL:** Load `AVS_AUDIO_API_URL` and `AVS_AUDIO_API_KEY` from gitignored `config/.env` (never print or commit the key):
  - Use the deployed **public Cloud Run URL** (avoid `ais-dev-*.run.app` preview URLs, which return a `"Cookie check"` HTML login page).
  - Send `POST` with header `x-api-key: <AVS_AUDIO_API_KEY>` and JSON body `{"url": "<link>", "format": "mp3"}`.
  - Verify `Content-Type` contains `audio` (or MP3 magic bytes `ID3` / `\xff\xfb`) and save raw bytes to `audio_bank/<slug>.mp3`.
  - If the API returns `401` after a Cloud Run redeploy, ask the user for a fresh key (stateless container reset). If it returns `422` with `spawn /usr/bin/ffmpeg ENOENT`, tell them to install `ffmpeg-static` or `ffmpeg` in the container.

## 2. Measure Exact Duration, Whisper Words & RMS Energy

Before writing any HTML/Canvas code:
1. Measure exact audio length with `ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 audio_bank/<slug>.mp3`.
2. Transcribe with Groq Whisper (`whisper-large-v3-turbo`, `GROQ_API_KEY` from `config/.env`) requesting `verbose_json` with `segment` and `word` timestamp granularities.
3. Compute **0.25s RMS energy buckets** via `ffmpeg -ac 1 -ar 8000 -f s16le -` to detect:
   - exact vocal onset & breath/silence pauses (leave pauses text-free)
   - repeated couplets that Whisper occasionally skips
   - intro music beds before vocals (display requested intro text such as `My heart always says...` ending cleanly before vocal onset)

## 3. Draft Timeline & Build Full-Bleed Animated `scenes/<slug>.html`

- Map every second (`0.000s → exact duration`) before coding.
- **First-1.5s Scroll-Stopper Hook (for YouTube `Stayed to watch` 55–65%+ & IG 3s hold):**
  - **Zero fade-in from black:** At `t = 0.0s`, render the complete hero poster frame immediately (full opacity, bright warm glowing focal subject against deep dark indigo contrast, crisp instant readability).
  - **Instant hook line (`0.0s → 1.5s`):** Show a bold, readable 3–5 word opening hook or first lyric caption right at `t = 0.0s` (or immediately on vocal onset if vocal starts `<= 0.5s`; never leave a blank dark frame for the first 1.5s).
  - **Immediate motion in first `1.0s`:** Drive visible life from frame 0 (gentle zoom-in/camera push, warm glow pulse, drifting particles/rain, or immediate character gesture) so it never looks like a static image.
  - **Fast audio onset:** Prefer Shorts/clips where voice begins within `0.0–0.5s` (flag/skip long dead-air silent intros > 1.5s when picking automated candidates).
- Build a **full-bleed `1080×1920` living animated world** — apply reference screenshots to **character style only** unless asked otherwise.
- Drive every animation deterministically from `t` inside `window.renderFrame(t)` using a seeded PRNG (e.g., Mulberry32). Expose `window.seekTo = renderFrame` and `window.getDuration = () => DURATION`.
- Place 2–3 subtle diegetic `AVS` / `A V S` marks physically inside real objects (glass etch, brass engraving, ring, book spine, chalkboard, doorway plate, water reflection).
- Keep all lyric captions inside the Instagram Reels safe zone with crisp contrast over bright/warm scenes.

## 4. Zero-Lag Static Audit (Do NOT Render MP4 Locally)

Run an instant Python static check verifying:
- `AUDIO_DUR` vs `DURATION` diff `< 0.01s`
- `0` external URLs / CDNs (`https?://`)
- `0` occurrences of `Math.random`, `requestAnimationFrame`, `setTimeout`, `setInterval`
- `<script>` tags, `{ }`, and `( )` balanced
- `window.renderFrame`, `window.seekTo`, `window.getDuration` present
- Zero overlapping `fadeEnv(...)` lyric windows

Only run lightweight `540×960` Playwright snapshots if visual verification is explicitly needed or a complex layout changed. Never render the full MP4 locally unless explicitly asked.

## 5. Safe GitHub Push (When Requested)

1. Check `git status` and stage **only** the intended paired files (`audio_bank/<slug>.mp3`, `scenes/<slug>.html`, and rule/doc updates). Never stage `config/.env`, `output/*.mp4`, or unrelated deletions.
2. `git commit -m "<clear message>"`
3. `git pull --rebase --autostash origin main`
4. `git push origin main`
