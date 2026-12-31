"""Carousel Generator Agent: Renders 4:5 (1080x1350) dark-aesthetic quote slides for Instagram.

Reuses Playwright (already installed for video rendering) with zero external CDN dependencies
so every slide renders deterministically with warm amber-gold glow, subtle film grain, and
diegetic `@avs_alfaaz` / `A V S` branding.
"""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any


SLIDE_WIDTH = 1080
SLIDE_HEIGHT = 1350


def _esc(text: Any) -> str:
    return html.escape(str(text or "").strip())


def _fallback_slides_from_pkg(pkg: dict[str, Any]) -> list[dict[str, str]]:
    """Build 4 cohesive slides from lyrics if Gemini did not return `carousel_slides`."""
    lyric_lines = [
        str(l.get("text", "")).strip()
        for l in (pkg.get("lines") or [])
        if str(l.get("text", "")).strip()
    ]
    hook = str(pkg.get("hook", "")).strip() or (lyric_lines[0] if lyric_lines else "Kuch dard khamosh rehte hain...")
    part1 = lyric_lines[0] if lyric_lines else hook
    part2 = lyric_lines[1] if len(lyric_lines) > 1 else (
        lyric_lines[-1] if lyric_lines else "Par asar umr bhar chhod jaate hain."
    )
    if part2 == part1 and len(lyric_lines) > 2:
        part2 = lyric_lines[2]
    share_cta = str(pkg.get("share_trigger", "")).strip() or "Usko bhejo jo bina kahe sab samajh jaata hai."

    return [
        {"eyebrow": "ALFAAZ", "text": hook, "subtext": "Swipe slowly →"},
        {"eyebrow": "01", "text": part1, "subtext": ""},
        {"eyebrow": "02", "text": part2, "subtext": ""},
        {"eyebrow": "SAVE & SHARE", "text": share_cta, "subtext": "@avs_alfaaz"},
    ]


def _build_slide_html(
    slide: dict[str, Any],
    idx: int,
    total: int,
    title: str,
    watermark: str,
    handle: str = "@avs_alfaaz",
) -> str:
    eyebrow = _esc(slide.get("eyebrow") or f"0{idx + 1}")
    main_text = _esc(slide.get("text") or "")
    subtext = _esc(slide.get("subtext") or "")
    safe_title = _esc(title)
    safe_wm = _esc(watermark)
    safe_handle = _esc(handle)
    is_cover = idx == 0
    is_cta = idx == total - 1

    # Dynamic typography size based on text length so nothing ever clips or overflows.
    text_len = len(str(slide.get("text") or ""))
    if is_cover:
        font_size = 74 if text_len <= 42 else (62 if text_len <= 68 else 52)
    elif is_cta:
        font_size = 56 if text_len <= 55 else 46
    else:
        font_size = 64 if text_len <= 48 else (54 if text_len <= 80 else 46)

    dots = "".join(
        f'<span class="dot {"active" if d == idx else ""}"></span>'
        for d in range(total)
    )

    accent_y = 26 if is_cover else (72 if is_cta else 46 + (idx * 7))
    accent_x = 50 if idx % 2 == 0 else (34 if idx == 1 else 66)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {SLIDE_WIDTH}px;
    height: {SLIDE_HEIGHT}px;
    overflow: hidden;
    background: #050507;
    color: #f4eee4;
    font-family: Georgia, "Times New Roman", serif;
  }}
  .stage {{
    position: relative;
    width: 100%;
    height: 100%;
    background:
      radial-gradient(circle at {accent_x}% {accent_y}%, rgba(226, 184, 107, 0.22) 0%, rgba(226, 184, 107, 0.06) 28%, rgba(5, 5, 7, 0) 62%),
      radial-gradient(circle at 18% 85%, rgba(44, 68, 102, 0.28) 0%, rgba(5, 5, 7, 0) 58%),
      linear-gradient(165deg, #0b111c 0%, #06070b 52%, #09080c 100%);
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    padding: 96px 88px 88px;
  }}
  .frame {{
    position: absolute;
    inset: 38px;
    border: 1px solid rgba(226, 184, 107, 0.16);
    border-radius: 26px;
    pointer-events: none;
  }}
  .frame::after {{
    content: "{safe_wm}";
    position: absolute;
    right: 34px;
    bottom: 18px;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 16px;
    letter-spacing: 0.42em;
    color: rgba(226, 184, 107, 0.42);
  }}
  .grain {{
    position: absolute;
    inset: 0;
    opacity: 0.06;
    background-image:
      repeating-radial-gradient(circle at 17% 32%, rgba(255,255,255,0.6) 0, rgba(255,255,255,0) 1.5px, transparent 3px),
      repeating-radial-gradient(circle at 83% 68%, rgba(226,184,107,0.5) 0, rgba(226,184,107,0) 1.5px, transparent 3.2px);
    background-size: 11px 11px, 13px 13px;
    pointer-events: none;
  }}
  .ring {{
    position: absolute;
    width: 680px;
    height: 680px;
    border-radius: 50%;
    border: 1px solid rgba(226, 184, 107, 0.08);
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    pointer-events: none;
  }}
  .ring.r2 {{
    width: 900px;
    height: 900px;
    border-color: rgba(226, 184, 107, 0.045);
  }}
  .top {{
    position: relative;
    z-index: 2;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 20px;
    letter-spacing: 0.28em;
    text-transform: uppercase;
    color: rgba(226, 184, 107, 0.85);
  }}
  .top .series {{
    color: rgba(244, 238, 228, 0.42);
    letter-spacing: 0.16em;
    font-size: 18px;
  }}
  .center {{
    position: relative;
    z-index: 2;
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    padding: 20px 10px;
  }}
  .quote-mark {{
    font-size: 116px;
    line-height: 0.6;
    color: rgba(226, 184, 107, 0.34);
    margin-bottom: 34px;
    font-family: Georgia, serif;
  }}
  .line {{
    font-size: {font_size}px;
    line-height: 1.42;
    font-weight: 400;
    font-style: {"italic" if is_cover or not is_cta else "normal"};
    color: #f6efe3;
    text-shadow: 0 8px 34px rgba(0, 0, 0, 0.65);
    max-width: 860px;
    word-wrap: break-word;
  }}
  .divider {{
    width: 84px;
    height: 2px;
    margin: 44px auto 26px;
    background: linear-gradient(90deg, transparent, #e2b86b, transparent);
  }}
  .subtext {{
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 25px;
    letter-spacing: 0.12em;
    color: rgba(226, 184, 107, 0.88);
    min-height: 32px;
  }}
  .bottom {{
    position: relative;
    z-index: 2;
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-bottom: 12px;
    font-family: "Segoe UI", Arial, sans-serif;
  }}
  .handle {{
    font-size: 22px;
    letter-spacing: 0.14em;
    color: rgba(244, 238, 228, 0.58);
  }}
  .dots {{
    display: flex;
    gap: 12px;
    align-items: center;
  }}
  .dot {{
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: rgba(244, 238, 228, 0.22);
  }}
  .dot.active {{
    width: 30px;
    border-radius: 99px;
    background: #e2b86b;
  }}
</style>
</head>
<body>
  <div class="stage">
    <div class="frame"></div>
    <div class="ring"></div>
    <div class="ring r2"></div>
    <div class="grain"></div>

    <div class="top">
      <span>{eyebrow}</span>
      <span class="series">{safe_title}</span>
    </div>

    <div class="center">
      {"" if is_cta else '<div class="quote-mark">&ldquo;</div>'}
      <div class="line">{main_text}</div>
      <div class="divider"></div>
      <div class="subtext">{subtext}</div>
    </div>

    <div class="bottom">
      <span class="handle">{safe_handle}</span>
      <div class="dots">{dots}</div>
    </div>
  </div>
</body>
</html>"""


def _safe_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._")
    return cleaned or "avs_reel"


def generate_carousel_slides(
    pkg: dict[str, Any],
    output_dir: Path,
    stem: str,
    settings: dict[str, Any] | None = None,
) -> list[Path]:
    """Render 4:5 (1080x1350) quote carousel JPEGs (required by Instagram Graph API) for a reel package."""
    from playwright.sync_api import sync_playwright
    from agents.video_renderer import _launch_chromium

    raw_slides = pkg.get("carousel_slides")
    slides: list[dict[str, Any]] = []
    if isinstance(raw_slides, list):
        for s in raw_slides:
            if isinstance(s, dict) and str(s.get("text", "")).strip():
                slides.append(s)
    if len(slides) < 2:
        slides = _fallback_slides_from_pkg(pkg)
    slides = slides[:5]

    brand = (settings or {}).get("brand", {})
    watermark = str(pkg.get("watermark") or brand.get("watermark") or "A V S")
    handle = str(brand.get("handle") or "@avs_alfaaz")
    title = str(pkg.get("title") or "Alfaaz")

    carousel_dir = output_dir / "carousel"
    carousel_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_stem(stem)
    saved_paths: list[Path] = []

    with sync_playwright() as pw:
        browser = _launch_chromium(pw)
        page = browser.new_page(viewport={"width": SLIDE_WIDTH, "height": SLIDE_HEIGHT})
        try:
            for idx, slide in enumerate(slides):
                html_doc = _build_slide_html(
                    slide=slide,
                    idx=idx,
                    total=len(slides),
                    title=title,
                    watermark=watermark,
                    handle=handle,
                )
                page.set_content(html_doc, wait_until="load")
                out_path = carousel_dir / f"{safe_name}_{idx + 1:02d}.jpg"
                page.screenshot(path=str(out_path), type="jpeg", quality=92)
                saved_paths.append(out_path)
                print(f"[AVS][Carousel] Saved slide {idx + 1}/{len(slides)}: {out_path.name}", flush=True)
        finally:
            browser.close()

    return saved_paths
