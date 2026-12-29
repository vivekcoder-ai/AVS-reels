# AVS Scene Guide (`@avs_alfaaz`)

Permanent rulebook for creating hand-crafted `scenes/<name>.html` files in the `avs-reels-pipeline` repository. Whenever a new scene is requested (with or without a reference video/clip for mood and pacing), follow every rule below strictly.

---

## 1. Full Creative Freedom (Max Sad / Emotional Vibe)

- Treat any shared reference video purely as inspiration for **mood, pacing, and visual quality**—do **not** copy it rigidly.
- Push the visual storytelling as far as possible: make every frame deeply sad, cinematic, melancholic, and emotionally resonant for **`@avs_alfaaz`**.
- Actively improve on the reference wherever possible:
  - richer lighting, contrast, and atmospheric depth (layered fog, volumetric shafts, soft bokeh, rain/dust/embers)
  - purposeful transitions and subtle camera drift/parallax
  - delicate micro-animations that feel alive without distracting from the lyrics

---

## 2. Diegetic / Integrated `AVS` Watermarks (Inside Objects)

- **Do NOT** add a plain, static floating corner watermark.
- Blend **`AVS`** (or **`A V S`**) **naturally inside the scene's world and physical objects** in **2–3 subtle spots** across the video.
- Examples of organic placement:
  - engraved on a brass medallion, locket, or ring
  - glowing inside a firefly or star constellation
  - etched on a glass window or rainy pane
  - written on a diary page, folded note, envelope, or wooden bench
  - cast as a faint light beam or shadow
  - reflected softly in a puddle, mirror, or still water
- It should feel like part of the artwork itself—rewarding attentive viewers for noticing the craft, never reading like an overlay.

---

## 3. Canvas, Sync & Playwright Safety

- **Fixed vertical 9:16 canvas:** `1080×1920` at **30 FPS** (`<canvas id="c" width="1080" height="1920"></canvas>`).
- **Zero external CDNs:** No remote fonts, scripts, images, or libraries that could fail, stall, or render inconsistently in headless Chromium. Everything must be self-contained inside the HTML file.
- **Deterministic frame-stepping hook:** Expose `window.renderFrame(t)` (and optionally `window.seekTo(t)` aliasing it, plus `window.getDuration()` returning the exact audio length in seconds) so Playwright renders cleanly with zero black frames and zero audio drift.
- **Lyric sync:** Sync every lyric line accurately to Whisper timestamps (`start` / `end`). Leave instrumental, interlude, and sargam gaps completely blank of lyric text (purely visual storytelling).
- **Instagram Reels safe zone:** Keep all lyric text and focal typography strictly inside the Reels safe zone—well clear of the top status/title bar, right-side action icons, and bottom caption/handle area.

---

## 4. File Pairing

- Always match the exact audio filename:
  - `audio_bank/<name>.mp3` (or `.wav`) → `scenes/<name>.html`
- Never rename or alter the paired audio stem.

---

## 5. Exact Timeline & Audio Beat Sync

**Write the Timeline BEFORE Coding.**

- Before writing a single line of HTML/Canvas code for a new `scenes/<name>.html`, inspect the **full exact duration** of the audio (and any reference video) and write out a precise second-by-second timeline breakdown (e.g., `0.0s–2.5s`, `2.5s–6.2s`, `6.2s–9.8s`, …).
- Map **every** element in that timeline:
  - every beat, pause, drop, and instrumental/sargam gap
  - every lyric line (`start` to `end` from Whisper timestamps)
  - the specific visual action, camera/lighting shift, object motion, particle surge, and diegetic `AVS` watermark reveal for each segment
- Code every animation, fade, particle surge, and transition directly against exact timestamps (`t` in seconds) inside `window.renderFrame(t)`.
  - **Never** use vague percentage guesswork or loose `setTimeout` / `requestAnimationFrame` loops.
- Lock the total scene duration **strictly** to the audio's exact duration so nothing cuts off early or hangs on a frozen frame at the end.

---

## 6. Caption Timing Precision & Delivery Workflow

- **Extra-strict caption timing:** Double-check every lyric/caption `start` and `end` against the exact audio waveform/Whisper timestamps so words appear right on the vocal onset and fade cleanly into pauses—never early, never lingering into the next line.
- **Code-only delivery (no MP4 rendering):** By default, write and return the self-contained `scenes/<name>.html` file (with lightweight Playwright frame checks if helpful) and **do NOT render the final MP4 video** unless explicitly asked.

---

## 7. Visual Craft Standards (Learned from Review)

- **Multi-act camera variety:** Never hold one static background for the full reel; shift scenes/angles every ~5–7s to keep retention high (e.g., wide establishing → intimate silhouette/close-up → hero glowing object).
- **Organic craft over flat primitives:**
  - Steam/smoke → curly bezier wisps (never stacked circles)
  - Light shafts → multi-layer feathered gradients (never hard-edged polygons)
  - Clouds → soft multi-puff radial clusters (never flat ovals)
  - Water reflections → gentle curved bezier wave glints + glow column (never straight ladder rects)
  - Hair/silk/wind → thin tapered layered curves with rim highlights (never thick uniform sine bands)
  - Props → add micro-detail (clock ticks, wood grain, resting pens, distant benches/silhouettes for depth)
- **Strict diegetic `AVS` rule:** Every `AVS` mark must physically belong to an object (notebook margin, brass inkwell, engraved medallion, fogged glass, rippling water, lotus diya)—never bare floating text on a dark background.
- **Location continuity:** When the lyric describes someone entering or something happening in the **current place**, keep the **same scene/location** and animate the character/event entering it—do **not** hard-cut to an unrelated abstract background.
- **Mood truth:** Match palette and lighting to the actual shayari's emotion (deep melancholic heartbreak vs. warm moonlit longing vs. playful-romantic).

---

## 8. Audio Link Extraction (User's Own App)

- When the user shares a video/reel link instead of uploading an `.mp3`/`.wav`, call the extraction endpoint configured in **`config/.env`** (never hardcode or commit the key):
  - `AVS_AUDIO_API_URL` — endpoint URL (Cloud Run production URL)
  - `AVS_AUDIO_API_KEY` — live API key (gitignored in `config/.env`)
  - Request: `POST` with header `x-api-key: <AVS_AUDIO_API_KEY>` and JSON body `{"url": "<link>", "format": "mp3"}` → returns raw `audio/mpeg` bytes.
- Save the downloaded `.mp3` / `.wav` directly into `audio_bank/<name>.mp3` and pair it with `scenes/<name>.html`.

---

## Pre-Delivery Checklist

- [ ] Filename matches `audio_bank/<name>.mp3` → `scenes/<name>.html`
- [ ] Exact second-by-second timeline drafted before coding and locked to full audio duration
- [ ] `1080×1920` canvas, zero external CDN dependencies
- [ ] `window.renderFrame(t)` is pure/deterministic (no `requestAnimationFrame` drift or `setTimeout`)
- [ ] All lyrics synced to Whisper `start`/`end` timestamps; instrumental/sargam gaps left text-free
- [ ] All text sits inside the Instagram Reels safe zone
- [ ] 2–3 subtle diegetic `AVS` / `A V S` watermarks integrated into scene objects (no corner overlay)
- [ ] Mood, lighting, depth, and transitions deliver peak melancholic `@avs_alfaaz` craft
