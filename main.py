"""AVS Reels Batch Pipeline — Paired `audio_bank/<name>.mp3|.wav` + `scenes/<name>.html`.

Usage:
    python main.py                  # Picks next unprocessed <name>.mp3/.wav + scenes/<name>.html pair
    python main.py --fps 24         # Choose 24 or 30 fps (default: 30)
    python main.py --skip-render    # Only transcribe/verify lyrics + generate caption/hashtags
    python main.py --reprocess      # Ignore processed_audio.json
    python main.py --dry-run        # Skip email send & do not mark audio processed
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from agents.audio_director import build_reel_package_from_transcript
from agents.audio_transcriber import (
    load_processed_log,
    mark_audio_processed,
    transcribe_audio_file,
)
from agents.carousel_generator import generate_carousel_slides
from agents.email_notifier import send_daily_email
from agents.video_renderer import render_html_scene

BASE_DIR = Path(__file__).resolve().parent
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a"}


def load_env() -> None:
    for candidate in (BASE_DIR / "config" / ".env", BASE_DIR / ".env"):
        if candidate.exists():
            load_dotenv(candidate, override=False)
            break


def load_settings() -> dict[str, Any]:
    with (BASE_DIR / "config" / "settings.json").open("r", encoding="utf-8") as f:
        return json.load(f)


def _added_timestamp(file_path: Path) -> float:
    """Return Unix timestamp when `file_path` was first committed (falls back to mtime)."""
    try:
        rel = file_path.resolve().relative_to(BASE_DIR.resolve()).as_posix()
        proc = subprocess.run(
            ["git", "-C", str(BASE_DIR), "log", "--diff-filter=A", "--format=%ct", "-1", "--", rel],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        raw = (proc.stdout or "").strip().splitlines()
        if proc.returncode == 0 and raw:
            return float(raw[0].strip())
    except Exception:
        pass
    try:
        return float(file_path.stat().st_mtime)
    except OSError:
        return float("inf")


def _load_priority_list(priority_path: Path) -> list[str]:
    """Read optional `audio_bank/priority_queue.json` (`{"priority": ["slug.mp3", ...]}`)."""
    if not priority_path.exists():
        return []
    try:
        raw = json.loads(priority_path.read_text(encoding="utf-8"))
        items = raw.get("priority", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        return [str(x).strip() for x in items if str(x).strip()]
    except Exception:
        return []


def find_next_pair(
    audio_dir: Path,
    scenes_dir: Path,
    tracker_path: Path,
    reprocess: bool = False,
) -> tuple[Path, Path] | None:
    """Find the next unprocessed pair: `priority_queue.json` first, then FIFO (oldest added first)."""
    if not audio_dir.exists() or not scenes_dir.exists():
        return None
    processed = set() if reprocess else set(load_processed_log(tracker_path).get("processed", {}).keys())

    ready: list[tuple[float, str, Path, Path]] = []
    ready_by_name: dict[str, tuple[Path, Path]] = {}
    ready_by_stem: dict[str, tuple[Path, Path]] = {}
    for audio_path in audio_dir.iterdir():
        if not audio_path.is_file() or audio_path.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        if audio_path.name in processed:
            continue
        html_path = scenes_dir / f"{audio_path.stem}.html"
        if html_path.exists() and html_path.is_file():
            ready.append((_added_timestamp(audio_path), audio_path.name, audio_path, html_path))
            ready_by_name[audio_path.name.lower()] = (audio_path, html_path)
            ready_by_stem[audio_path.stem.lower()] = (audio_path, html_path)

    if not ready:
        return None

    # 1. Check explicit manual priority queue first (skips already-processed entries automatically)
    priority_items = _load_priority_list(audio_dir / "priority_queue.json")
    for entry in priority_items:
        key = entry.lower()
        if key in ready_by_name:
            return ready_by_name[key]
        if key in ready_by_stem:
            return ready_by_stem[key]

    # 2. Default FIFO order (oldest added first)
    ready.sort(key=lambda item: (item[0], item[1]))
    _, _, chosen_audio, chosen_html = ready[0]
    return chosen_audio, chosen_html


def save_preview_markdown(
    batch_id: str,
    pkg: dict[str, Any],
    mp4_path: Path | None,
    html_path: Path,
    out_dir: Path,
    cover_path: Path | None = None,
    cover_offset_ms: int | None = None,
    carousel_paths: list[Path] | None = None,
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "daily_preview.json"
    md_path = out_dir / "daily_preview.md"

    carousel_list = [str(p) for p in (carousel_paths or [])]
    payload = {
        "batch_id": batch_id,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "audio_file": pkg.get("source_audio"),
        "scene_html": str(html_path),
        "output_mp4": str(mp4_path) if mp4_path else None,
        "cover_jpg": str(cover_path) if cover_path and cover_path.exists() else None,
        "cover_offset_ms": cover_offset_ms,
        "carousel_pngs": carousel_list,
        "scripts": [pkg],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines_block = "\n".join(
        f"[{l.get('start')} - {l.get('end')}] {l.get('text') or '(instrumental)'}"
        for l in pkg.get("lines", [])
    )
    hooks_block = "\n".join(f"- {h}" for h in (pkg.get("hook_variants") or [pkg.get("hook", "")]) if h)
    carousel_block = "\n".join(f"- `{Path(p).name}`" for p in carousel_list) or "- (skipped)"
    cover_ms_label = f"{cover_offset_ms} ms" if cover_offset_ms is not None else "skipped"
    md = (
        f"# AVS Reel Package — `{pkg.get('title')}`\n\n"
        f"- **Batch:** `{batch_id}`\n"
        f"- **Audio:** `{pkg.get('source_audio')}`\n"
        f"- **Scene HTML:** `{html_path.name}`\n"
        f"- **Rendered MP4:** `{mp4_path.name if mp4_path else 'skipped'}`\n"
        f"- **Cover JPG:** `{cover_path.name if cover_path and cover_path.exists() else 'skipped'}`\n"
        f"- **Cover Frame Offset:** `{cover_ms_label}`\n"
        f"- **Carousel Slides:** `{len(carousel_list)}`\n"
        f"- **Gemini Verified:** `{pkg.get('gemini_verified', False)}`\n\n"
        f"## Verified Lyrics\n```text\n{lines_block}\n```\n\n"
        f"## Hook Variants (A/B Test 0–2.5s)\n{hooks_block}\n\n"
        f"## Caption\n{pkg.get('caption')}\n\n"
        f"## Share Trigger (DM Velocity)\n{pkg.get('share_trigger', '')}\n\n"
        f"## Save Trigger\n{pkg.get('save_trigger', '')}\n\n"
        f"## Pinned Comment Hook\n{pkg.get('pinned_comment', '')}\n\n"
        f"## YouTube Shorts Metadata\n- **Title:** {pkg.get('yt_title', pkg.get('title', ''))}\n- **Description:** {pkg.get('yt_description', '')}\n\n"
        f"## 4:5 Carousel Slides\n{carousel_block}\n\n"
        f"## Hashtags\n{' '.join(pkg.get('hashtags', []))}\n"
    )
    md_path.write_text(md, encoding="utf-8")
    return json_path, md_path


def run_batch(
    fps: int = 30,
    width: int = 1080,
    height: int = 1920,
    skip_render: bool = False,
    skip_carousel: bool = False,
    skip_cover: bool = False,
    fast_render: bool = False,
    reprocess: bool = False,
    dry_run: bool = False,
    mock: bool = False,
) -> int:
    load_env()
    settings = load_settings()
    render_cfg = settings.get("render", {})

    audio_dir = BASE_DIR / "audio_bank"
    scenes_dir = BASE_DIR / settings.get("scenes_dir", "scenes")
    out_dir = BASE_DIR / settings.get("output", {}).get("directory", "output")
    tracker_path = BASE_DIR / settings.get("audio_bank", {}).get("processed_file", "audio_bank/processed_audio.json")

    pair = find_next_pair(audio_dir, scenes_dir, tracker_path, reprocess=reprocess)
    if not pair:
        print(
            "[AVS] No unprocessed audio + scene HTML pair found.\n"
            f"      Add matching files: {audio_dir}\\<name>.mp3 (or .wav) and {scenes_dir}\\<name>.html"
        )
        return 0

    audio_path, html_path = pair
    batch_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    print(f"[AVS] Batch {batch_id}: {audio_path.name} + {html_path.name}", flush=True)

    # 1. Transcribe & Gemini-verify lyrics -> hooks, caption, pinned comment, YT meta, carousel copy
    transcript = transcribe_audio_file(audio_path, settings, mock=mock)
    pkg = build_reel_package_from_transcript(transcript, settings, index=1, mock=mock)

    # 2. Render mastered MP4 + auto best-frame 9:16 cover thumbnail
    mp4_path: Path | None = None
    cover_path: Path | None = None
    render_meta: dict[str, Any] = {}
    want_cover = (not skip_cover) and bool(render_cfg.get("generate_cover", True))
    if not skip_render:
        cover_path = out_dir / f"{audio_path.stem}_cover.jpg"
        mp4_path = render_html_scene(
            html_path=html_path,
            audio_path=audio_path,
            output_path=out_dir / f"{audio_path.stem}.mp4",
            width=width,
            height=height,
            fps=fps,
            jpeg_quality=0.90 if fast_render else float(render_cfg.get("jpeg_quality", 0.96)),
            preset="ultrafast" if fast_render else str(render_cfg.get("preset", "medium")),
            crf=22 if fast_render else int(render_cfg.get("crf", 18)),
            maxrate=str(render_cfg.get("maxrate", "8M")),
            bufsize=str(render_cfg.get("bufsize", "16M")),
            add_grain=False if fast_render else bool(render_cfg.get("add_grain", True)),
            grain_strength=int(render_cfg.get("grain_strength", 3)),
            loudnorm=bool(render_cfg.get("loudnorm", True)),
            target_lufs=float(render_cfg.get("target_lufs", -14.0)),
            generate_cover=want_cover,
            cover_output_path=cover_path,
            render_meta=render_meta,
        )

    cover_offset_ms = render_meta.get("cover_offset_ms")

    # 3. Generate 4:5 (1080x1350) quote carousel PNGs for saves/repurposing
    carousel_paths: list[Path] = []
    want_carousel = (not skip_carousel) and bool(render_cfg.get("generate_carousel", True))
    if want_carousel:
        try:
            carousel_paths = generate_carousel_slides(pkg, out_dir, stem=audio_path.stem, settings=settings)
        except Exception as exc:
            print(f"[AVS][Carousel] Skipped ({type(exc).__name__}: {exc})", flush=True)

    # 4. Save enriched metadata -> output/daily_preview.md (+ .json)
    json_path, md_path = save_preview_markdown(
        batch_id,
        pkg,
        mp4_path,
        html_path,
        out_dir,
        cover_path=cover_path if (cover_path and cover_path.exists()) else None,
        cover_offset_ms=cover_offset_ms,
        carousel_paths=carousel_paths,
    )
    print(f"[AVS] Saved: {md_path}")
    print(f"[AVS] Saved: {json_path}")

    # 5. Mark processed & optionally send email digest
    if not dry_run and not mock:
        mark_audio_processed(tracker_path, audio_path.name, batch_id, pkg.get("title", ""))
        email_enabled = os.getenv("ENABLE_EMAIL", "").lower() in {"1", "true", "yes"} or bool(
            settings.get("pipeline", {}).get("enable_email", False)
        )
        if email_enabled and os.getenv("EMAIL_APP_PASSWORD"):
            res = send_daily_email([pkg], batch_id, settings, dry_run=False)
            print(f"[AVS] Email sent to {res['receiver']}.")

    print("[AVS] Done.")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AVS Paired Audio + HTML Scene Batch Pipeline")
    parser.add_argument("--fps", type=int, default=30, choices=[24, 30], help="Output frame rate (24 or 30).")
    parser.add_argument("--width", type=int, default=1080, help="Output width (default: 1080).")
    parser.add_argument("--height", type=int, default=1920, help="Output height (default: 1920).")
    parser.add_argument("--skip-render", action="store_true", help="Only transcribe/verify lyrics and write daily_preview.md.")
    parser.add_argument("--skip-carousel", action="store_true", help="Skip generating 4:5 quote carousel PNG slides.")
    parser.add_argument("--skip-cover", action="store_true", help="Skip generating auto 9:16 cover thumbnail JPG.")
    parser.add_argument("--fast", action="store_true", help="Use fast draft encode (ultrafast/CRF 22/no grain) for quick tests.")
    parser.add_argument("--reprocess", action="store_true", help="Ignore processed_audio.json.")
    parser.add_argument("--dry-run", action="store_true", help="Skip email and do not mark audio processed.")
    parser.add_argument("--mock", action="store_true", help="Use offline mock transcription/captioning.")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    sys.exit(
        run_batch(
            fps=args.fps,
            width=args.width,
            height=args.height,
            skip_render=args.skip_render,
            skip_carousel=args.skip_carousel,
            skip_cover=args.skip_cover,
            fast_render=args.fast,
            reprocess=args.reprocess,
            dry_run=args.dry_run,
            mock=args.mock,
        )
    )
