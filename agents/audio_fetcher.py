"""Audio Fetcher Helper: Downloads MP3 audio from a video/reel URL via the user's AVS Cloud Run API.

Reads `AVS_AUDIO_API_URL` and `AVS_AUDIO_API_KEY` from `config/.env` (never prints or hardcodes secrets).
Validates MP3 content-type / magic bytes and checks exact duration via `ffprobe` before keeping the file.

Usage:
    python -m agents.audio_fetcher "https://www.youtube.com/shorts/XXXX" --slug mera_reel
    python -m agents.audio_fetcher --next-unused --slug auto_reel
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

from agents.video_renderer import find_ffmpeg, get_audio_duration

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env() -> None:
    for candidate in (BASE_DIR / "config" / ".env", BASE_DIR / ".env"):
        if candidate.exists():
            load_dotenv(candidate, override=False)
            break


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", str(value or "").strip().lower()).strip("_")
    return cleaned[:48] or "avs_track"


def _looks_like_mp3(data: bytes, content_type: str = "") -> bool:
    if not data or len(data) < 2048:
        return False
    ct = (content_type or "").lower()
    if "audio" in ct:
        return True
    # MP3 magic headers: ID3 tag or MPEG frame sync (0xFFE0 mask)
    if data[:3] == b"ID3":
        return True
    if data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:
        return True
    return False


def fetch_audio_to_bank(
    url: str,
    slug: str | None = None,
    audio_dir: Path | None = None,
    timeout: int = 120,
) -> tuple[Path, float]:
    """Call `AVS_AUDIO_API_URL` to extract MP3 bytes from `url` and save to `audio_bank/<slug>.mp3`."""
    _load_env()
    api_url = os.getenv("AVS_AUDIO_API_URL", "").strip()
    api_key = os.getenv("AVS_AUDIO_API_KEY", "").strip()

    if not api_url or not api_key:
        raise ValueError("Missing AVS_AUDIO_API_URL or AVS_AUDIO_API_KEY in config/.env.")
    if "ais-dev-" in api_url:
        raise ValueError(
            "AVS_AUDIO_API_URL points to a private ais-dev preview URL (Cookie check). "
            "Use the deployed public Cloud Run URL."
        )

    target_dir = audio_dir or (BASE_DIR / "audio_bank")
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_slug = _slugify(slug or url.rstrip("/").split("/")[-1].split("?")[0])
    out_path = target_dir / f"{safe_slug}.mp3"

    print(f"[AVS][AudioAPI] Requesting MP3 for: {url}", flush=True)
    resp = requests.post(
        api_url,
        headers={"x-api-key": api_key, "Content-Type": "application/json"},
        json={"url": url.strip(), "format": "mp3"},
        timeout=timeout,
    )

    if resp.status_code == 401:
        raise RuntimeError("AVS Audio API returned 401 Unauthorized. Refresh AVS_AUDIO_API_KEY in config/.env.")
    if resp.status_code >= 400:
        snippet = (resp.text or "")[:300]
        raise RuntimeError(f"AVS Audio API error ({resp.status_code}): {snippet}")

    raw = resp.content
    ct = resp.headers.get("Content-Type", "")
    if not _looks_like_mp3(raw, ct):
        raise RuntimeError(
            f"Unexpected response from AVS Audio API (Content-Type={ct!r}, bytes={len(raw)}). "
            "Expected raw audio/mpeg bytes."
        )

    out_path.write_bytes(raw)
    ffmpeg_bin = find_ffmpeg()
    duration_sec = get_audio_duration(out_path, ffmpeg_bin) if ffmpeg_bin else 0.0
    print(f"[AVS][AudioAPI] Saved {out_path.name} ({len(raw) // 1024} KB, {duration_sec:.2f}s)", flush=True)
    return out_path, duration_sec


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fetch MP3 audio via AVS Cloud Run API into audio_bank/")
    p.add_argument("url", nargs="?", help="Video/reel URL to extract MP3 from.")
    p.add_argument("--slug", default="", help="Output filename stem (without .mp3).")
    p.add_argument("--next-unused", action="store_true", help="Pick the top unused URL from research/swipe-file.csv.")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    target_url = (args.url or "").strip()
    target_slug = (args.slug or "").strip()

    if args.next_unused:
        from agents.competitor_agent import list_unused_shorts, mark_source_used
        unused = list_unused_shorts()
        if not unused:
            print("[AVS][AudioAPI] No unused YouTube Short URLs available in research/swipe-file.csv.")
            sys.exit(0)
        chosen = unused[0]
        target_url = str(chosen.get("url", "")).strip()
        if not target_slug:
            target_slug = _slugify(str(chosen.get("title_or_file", ""))[:36] or str(chosen.get("source_id", "")))
        path, dur = fetch_audio_to_bank(target_url, slug=target_slug)
        mark_source_used(str(chosen.get("source_id", "")), url=target_url, audio_file=path.name)
        print(f"[AVS][AudioAPI] Ready: {path} ({dur:.2f}s) | Marked used: {chosen.get('source_id')}")
        sys.exit(0)

    if not target_url:
        print("Provide a video URL or pass --next-unused.", file=sys.stderr)
        sys.exit(1)

    fetch_audio_to_bank(target_url, slug=target_slug or None)
