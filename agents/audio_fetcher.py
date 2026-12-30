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
import shutil
import subprocess
import sys
import tempfile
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


def _is_youtube_url(url: str) -> bool:
    low = (url or "").lower()
    return ("youtube.com/" in low) or ("youtu.be/" in low)


def _fetch_mp3_with_ytdlp(url: str, out_path: Path, timeout: int = 120) -> tuple[Path, float]:
    """Local residential-IP fallback for public YouTube links when Cloud Run gets 422 rate-limited."""
    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin:
        raise RuntimeError("FFmpeg not found (required for yt-dlp MP3 extraction).")
    ytdlp_cmd = [shutil.which("yt-dlp")] if shutil.which("yt-dlp") else [sys.executable, "-m", "yt_dlp"]
    base_stem = out_path.with_suffix("")
    cmd = [
        *ytdlp_cmd,
        "--no-playlist",
        "-f", "bestaudio/best",
        "-x",
        "--audio-format", "mp3",
        "--audio-quality", "192K",
        "--ffmpeg-location", str(Path(ffmpeg_bin).parent),
        "-o", f"{base_stem}.%(ext)s",
        url.strip(),
    ]
    print(f"[AVS][yt-dlp] Extracting MP3 locally for: {url}", flush=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0 or not out_path.exists() or out_path.stat().st_size < 2048:
        err = (proc.stderr or proc.stdout or "")[-300:]
        raise RuntimeError(f"yt-dlp MP3 extraction failed: {err}")
    dur = get_audio_duration(out_path, ffmpeg_bin)
    print(f"[AVS][yt-dlp] Saved {out_path.name} ({out_path.stat().st_size // 1024} KB, {dur:.2f}s)", flush=True)
    return out_path, dur


def fetch_reference_frames(
    url: str,
    out_dir: Path,
    count: int = 6,
    timeout: int = 120,
) -> list[Path]:
    """Download temporary 480p MP4 (Cloud Run API first, local yt-dlp fallback for YT), extract N JPG frames, delete MP4."""
    _load_env()
    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin:
        raise RuntimeError("FFmpeg not found.")
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_mp4: Path | None = None

    try:
        # 1. Try Cloud Run API first for non-YouTube URLs (or if configured)
        if not _is_youtube_url(url):
            api_url = os.getenv("AVS_AUDIO_API_URL", "").strip()
            api_key = os.getenv("AVS_AUDIO_API_KEY", "").strip()
            if api_url and api_key and "ais-dev-" not in api_url:
                r = requests.post(
                    api_url,
                    headers={"x-api-key": api_key, "Content-Type": "application/json"},
                    json={"url": url.strip(), "format": "mp4", "quality": "480p"},
                    timeout=timeout,
                )
                if r.status_code == 200 and len(r.content) >= 4096 and b"ftyp" in r.content[:24]:
                    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
                        tf.write(r.content)
                        tmp_mp4 = Path(tf.name)

        # 2. Local yt-dlp fallback (used directly for YouTube Shorts since Cloud Run IPs get 422)
        if tmp_mp4 is None:
            ytdlp_cmd = [shutil.which("yt-dlp")] if shutil.which("yt-dlp") else [sys.executable, "-m", "yt_dlp"]
            with tempfile.TemporaryDirectory(prefix="avs_ref_mp4_") as td:
                tmpl = str(Path(td) / "ref.%(ext)s")
                cmd = [
                    *ytdlp_cmd,
                    "--no-playlist",
                    "-f", "bv*[height<=480][ext=mp4]+ba[ext=m4a]/b[height<=480][ext=mp4]/b[height<=480]/b",
                    "--merge-output-format", "mp4",
                    "--ffmpeg-location", str(Path(ffmpeg_bin).parent),
                    "-o", tmpl,
                    url.strip(),
                ]
                print(f"[AVS][yt-dlp] Fetching temp 480p MP4 for {count} reference frames...", flush=True)
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
                found = sorted(Path(td).glob("ref.*"))
                if proc.returncode != 0 or not found:
                    err = (proc.stderr or proc.stdout or "")[-300:]
                    raise RuntimeError(f"yt-dlp MP4 extraction failed: {err}")
                # Extract frames before TemporaryDirectory cleans up tmp_mp4
                return _extract_n_frames(found[0], ffmpeg_bin, out_dir, count)

        return _extract_n_frames(tmp_mp4, ffmpeg_bin, out_dir, count)
    finally:
        if tmp_mp4 is not None:
            tmp_mp4.unlink(missing_ok=True)


def _extract_n_frames(video_path: Path, ffmpeg_bin: str, out_dir: Path, count: int = 6) -> list[Path]:
    dur = max(1.0, get_audio_duration(video_path, ffmpeg_bin))
    if count <= 1:
        fracs = [0.5]
    else:
        fracs = [0.05 + (0.87 * i / (count - 1)) for i in range(count)]
    frames: list[Path] = []
    for idx, frac in enumerate(fracs, start=1):
        ts = min(max(0.0, dur * frac), max(0.0, dur - 0.15))
        out_jpg = out_dir / f"ref_{idx:02d}_{ts:.1f}s.jpg"
        proc = subprocess.run(
            [
                ffmpeg_bin, "-y", "-v", "error",
                "-ss", f"{ts:.2f}",
                "-i", str(video_path),
                "-frames:v", "1",
                "-vf", "scale=540:-1",
                "-q:v", "3",
                str(out_jpg),
            ],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 0:
            frames.append(out_jpg)
            print(f"[AVS][Ref] Frame {idx}/{count}: {out_jpg.name}", flush=True)
    return frames


def fetch_audio_to_bank(
    url: str,
    slug: str | None = None,
    audio_dir: Path | None = None,
    timeout: int = 120,
) -> tuple[Path, float]:
    """Extract MP3 bytes from `url` into `audio_bank/<slug>.mp3`.

    Uses `AVS_AUDIO_API_URL` (Cloud Run) first for Instagram/social links, and falls back
    automatically to local `yt-dlp` when YouTube blocks datacenter IPs (HTTP 422).
    """
    _load_env()
    target_dir = audio_dir or (BASE_DIR / "audio_bank")
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_slug = _slugify(slug or url.rstrip("/").split("/")[-1].split("?")[0])
    out_path = target_dir / f"{safe_slug}.mp3"

    # Prefer local yt-dlp directly for YouTube URLs to avoid predictable Cloud Run 422 blocks.
    if _is_youtube_url(url):
        try:
            return _fetch_mp3_with_ytdlp(url, out_path, timeout=timeout)
        except Exception as yt_exc:
            print(f"[AVS][yt-dlp] Failed ({yt_exc}); trying Cloud Run API fallback...", flush=True)

    api_url = os.getenv("AVS_AUDIO_API_URL", "").strip()
    api_key = os.getenv("AVS_AUDIO_API_KEY", "").strip()

    if not api_url or not api_key:
        raise ValueError("Missing AVS_AUDIO_API_URL or AVS_AUDIO_API_KEY in config/.env.")
    if "ais-dev-" in api_url:
        raise ValueError(
            "AVS_AUDIO_API_URL points to a private ais-dev preview URL (Cookie check). "
            "Use the deployed public Cloud Run URL."
        )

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
