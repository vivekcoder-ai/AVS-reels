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


def find_next_pair(
    audio_dir: Path,
    scenes_dir: Path,
    tracker_path: Path,
    reprocess: bool = False,
) -> tuple[Path, Path] | None:
    """Find the next unprocessed `audio_bank/<name>.mp3|.wav` with matching `scenes/<name>.html`."""
    if not audio_dir.exists() or not scenes_dir.exists():
        return None
    processed = set() if reprocess else set(load_processed_log(tracker_path).get("processed", {}).keys())

    for audio_path in sorted(audio_dir.iterdir()):
        if not audio_path.is_file() or audio_path.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        if audio_path.name in processed:
            continue
        html_path = scenes_dir / f"{audio_path.stem}.html"
        if html_path.exists() and html_path.is_file():
            return audio_path, html_path
    return None


def save_preview_markdown(
    batch_id: str,
    pkg: dict[str, Any],
    mp4_path: Path | None,
    html_path: Path,
    out_dir: Path,
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "daily_preview.json"
    md_path = out_dir / "daily_preview.md"

    payload = {
        "batch_id": batch_id,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "audio_file": pkg.get("source_audio"),
        "scene_html": str(html_path),
        "output_mp4": str(mp4_path) if mp4_path else None,
        "scripts": [pkg],
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines_block = "\n".join(
        f"[{l.get('start')} - {l.get('end')}] {l.get('text') or '(instrumental)'}"
        for l in pkg.get("lines", [])
    )
    md = (
        f"# AVS Reel Package — `{pkg.get('title')}`\n\n"
        f"- **Batch:** `{batch_id}`\n"
        f"- **Audio:** `{pkg.get('source_audio')}`\n"
        f"- **Scene HTML:** `{html_path.name}`\n"
        f"- **Rendered MP4:** `{mp4_path.name if mp4_path else 'skipped'}`\n"
        f"- **Gemini Verified:** `{pkg.get('gemini_verified', False)}`\n\n"
        f"## Verified Lyrics\n```text\n{lines_block}\n```\n\n"
        f"## Caption\n{pkg.get('caption')}\n\n"
        f"## Pinned Comment Hook\n{pkg.get('pinned_comment', '')}\n\n"
        f"## Hashtags\n{' '.join(pkg.get('hashtags', []))}\n"
    )
    md_path.write_text(md, encoding="utf-8")
    return json_path, md_path


def run_batch(
    fps: int = 30,
    width: int = 1080,
    height: int = 1920,
    skip_render: bool = False,
    reprocess: bool = False,
    dry_run: bool = False,
    mock: bool = False,
) -> int:
    load_env()
    settings = load_settings()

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

    # 1. Transcribe & Gemini-verify lyrics -> caption, title, pinned comment, hashtags
    transcript = transcribe_audio_file(audio_path, settings, mock=mock)
    pkg = build_reel_package_from_transcript(transcript, settings, index=1, mock=mock)

    # 2. Render scenes/<name>.html + audio_bank/<name>.mp3|.wav -> output/<name>.mp4
    mp4_path: Path | None = None
    if not skip_render:
        mp4_path = render_html_scene(
            html_path=html_path,
            audio_path=audio_path,
            output_path=out_dir / f"{audio_path.stem}.mp4",
            width=width,
            height=height,
            fps=fps,
        )

    # 3. Save metadata & copy to output/daily_preview.md (+ .json)
    json_path, md_path = save_preview_markdown(batch_id, pkg, mp4_path, html_path, out_dir)
    print(f"[AVS] Saved: {md_path}")
    print(f"[AVS] Saved: {json_path}")

    # 4. Mark processed & optionally send email digest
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
            reprocess=args.reprocess,
            dry_run=args.dry_run,
            mock=args.mock,
        )
    )
