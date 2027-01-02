"""Competitor Agent: Analyzes local competitor reels (`competitors/*.mp4`) + YouTube Shorts trends.

Outputs:
- `research/swipe-file.csv` — structured log of analyzed competitor reels & trending Shorts
- `memory/learnings.md`     — concise winning patterns read automatically by `agents/audio_director.py`

Usage:
    python -m agents.competitor_agent                # Local videos + YouTube Shorts (if YOUTUBE_API_KEY set)
    python -m agents.competitor_agent --local-only   # Only analyze competitors/*.mp4
    python -m agents.competitor_agent --yt-only      # Only fetch trending YouTube Shorts
    python -m agents.competitor_agent --reprocess    # Re-analyze already-seen local videos
    python -m agents.competitor_agent --mock         # Offline smoke test (no API calls)
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from google import genai
from google.genai import types

from agents.audio_transcriber import transcribe_audio_file
from agents.video_renderer import find_ffmpeg, get_audio_duration

BASE_DIR = Path(__file__).resolve().parent.parent
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
USED_SOURCES_DEFAULT = BASE_DIR / "research" / "used_sources.json"
SWIPE_FILE_DEFAULT = BASE_DIR / "research" / "swipe-file.csv"

# Avoid obvious movie/record-label copyrighted songs when auto-selecting Shorts.
COPYRIGHT_BLOCK_TERMS = (
    "t-series",
    "tseries",
    "sony music",
    "zee music",
    "yrf",
    "tips official",
    "saregama",
    "universal music",
    "warner music",
    "speed records",
    "official video",
    "full song",
    "lyrical video",
    "movie scene",
    "mere rashke qamar",
)

# Keep results strictly inside @avs_alfaaz's deep poetic/emotional mood (skip meme/comedy/greeting spam).
OFF_NICHE_BLOCK_TERMS = (
    "funny",
    "comedy",
    "joke",
    "meme",
    "whatsapp chat",
    "typing tales",
    "new year",
    "naye sal",
    "नए साल",
    "नया साल",
    "प्रैंक",
    "prank",
    "cartoon",
    "sheru",
    "केला",
    "अंगूर",
    "मौसी",
    "hasne",
    "laugh",
    "roast",
    "challenge",
    "quiz",
    "study",
    "learning",
    "😂",
    "🤣",
    "aati hu",
    "aati hoon",
    "karti hu",
    "karti hoon",
    "jaati hu",
    "roti hu",
    "girl voice",
    "female voice",
    "ladki",
    "arishfa",
    "mahi shayari",
    "#subscribe",
    "thor end of era",
)
SWIPE_COLUMNS = [
    "analyzed_at_utc",
    "source_type",
    "source_id",
    "title_or_file",
    "channel_or_creator",
    "url",
    "duration_sec",
    "views",
    "likes",
    "comments",
    "hook_0_3s",
    "pacing_style",
    "visual_style",
    "audio_emotion",
    "viral_trigger",
    "takeaway_for_avs",
]


def _load_env() -> None:
    for candidate in (BASE_DIR / "config" / ".env", BASE_DIR / ".env"):
        if candidate.exists():
            load_dotenv(candidate, override=False)
            break


def _load_settings() -> dict[str, Any]:
    with (BASE_DIR / "config" / "settings.json").open("r", encoding="utf-8") as f:
        return json.load(f)


def _extract_json(text: str) -> Any:
    cleaned = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise


def _parse_iso_duration(iso: str) -> int:
    """Convert ISO 8601 duration (e.g. 'PT1M5S' or 'PT32S') to seconds."""
    match = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", (iso or "").strip())
    if not match:
        return 0
    hrs = int(match.group(1) or 0)
    mins = int(match.group(2) or 0)
    secs = int(match.group(3) or 0)
    return hrs * 3600 + mins * 60 + secs


def _ensure_swipe_csv(csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        with csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=SWIPE_COLUMNS)
            writer.writeheader()


def _load_existing_source_ids(csv_path: Path) -> set[str]:
    if not csv_path.exists():
        return set()
    ids: set[str] = set()
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            sid = str(row.get("source_id", "")).strip()
            if sid:
                ids.add(sid)
    return ids


def _append_swipe_rows(csv_path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    _ensure_swipe_csv(csv_path)
    with csv_path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=SWIPE_COLUMNS)
        for row in rows:
            clean = {col: str(row.get(col, "")).replace("\n", " ").strip() for col in SWIPE_COLUMNS}
            writer.writerow(clean)


def _load_processed_videos(tracker_path: Path) -> dict[str, Any]:
    if not tracker_path.exists():
        return {"processed": {}}
    try:
        data = json.loads(tracker_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("processed"), dict):
            return data
    except (json.JSONDecodeError, OSError):
        pass
    return {"processed": {}}


def _is_copyright_risky(title: str, channel: str) -> bool:
    hay = f"{title} {channel}".lower()
    return any(term in hay for term in COPYRIGHT_BLOCK_TERMS)


def _is_off_niche(title: str, channel: str) -> bool:
    hay = f"{title} {channel}".lower()
    return any(term in hay for term in OFF_NICHE_BLOCK_TERMS)


def load_used_sources(used_path: Path | None = None) -> dict[str, Any]:
    path = used_path or USED_SOURCES_DEFAULT
    if not path.exists():
        return {"used": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("used"), dict):
            return data
    except (json.JSONDecodeError, OSError):
        pass
    return {"used": {}}


def mark_source_used(
    source_id: str,
    url: str = "",
    audio_file: str = "",
    used_path: Path | None = None,
) -> None:
    """Record a swipe-file source ID so future automation runs never reuse the same Short."""
    if not source_id:
        return
    path = used_path or USED_SOURCES_DEFAULT
    path.parent.mkdir(parents=True, exist_ok=True)
    data = load_used_sources(path)
    data["used"][source_id] = {
        "url": url,
        "audio_file": audio_file,
        "used_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def list_unused_shorts(
    csv_path: Path | None = None,
    used_path: Path | None = None,
    min_sec: int = 13,
    max_sec: int = 32,
) -> list[dict[str, Any]]:
    """Return unused `manual_priority` links FIRST, then filtered trending YouTube Shorts."""
    c_path = csv_path or SWIPE_FILE_DEFAULT
    if not c_path.exists():
        return []
    used_ids = set(load_used_sources(used_path).get("used", {}).keys())
    manual_picks: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    with c_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            stype = str(row.get("source_type", "")).strip()
            sid = str(row.get("source_id", "")).strip()
            url = str(row.get("url", "")).strip()
            if not sid or not url or sid in used_ids:
                continue
            if stype == "manual_priority":
                row["_rank_score"] = 1e12
                manual_picks.append(row)
                continue
            if stype != "youtube_short":
                continue
            title_str = str(row.get("title_or_file", ""))
            chan_str = str(row.get("channel_or_creator", ""))
            if _is_copyright_risky(title_str, chan_str) or _is_off_niche(title_str, chan_str):
                continue
            try:
                dur = int(float(row.get("duration_sec") or 0))
                views = int(float(row.get("views") or 0))
            except ValueError:
                continue
            if dur < min_sec or dur > max_sec:
                continue
            # Prefer @avs_alfaaz's proven 15-28s sweet spot
            sweet_bonus = 1.25 if 15 <= dur <= 28 else 1.0
            row["_rank_score"] = views * sweet_bonus
            candidates.append(row)
    candidates.sort(key=lambda r: float(r.get("_rank_score", 0.0)), reverse=True)
    return manual_picks + candidates


def _save_processed_videos(tracker_path: Path, data: dict[str, Any]) -> None:
    tracker_path.parent.mkdir(parents=True, exist_ok=True)
    tracker_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _extract_frames_and_audio(video_path: Path, ffmpeg_bin: str, work_dir: Path) -> tuple[float, list[Path], Path | None]:
    """Extract 4 representative JPG frames + mono MP3 audio from a competitor video."""
    duration = get_audio_duration(video_path, ffmpeg_bin)
    duration = max(1.0, float(duration))
    fractions = (0.06, 0.28, 0.56, 0.84)
    frames: list[Path] = []

    for idx, frac in enumerate(fractions, start=1):
        ts = min(max(0.0, duration * frac), max(0.0, duration - 0.15))
        out_jpg = work_dir / f"frame_{idx:02d}.jpg"
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-v",
                "error",
                "-ss",
                f"{ts:.2f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                "scale=540:-1",
                "-q:v",
                "4",
                str(out_jpg),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 0:
            frames.append(out_jpg)

    audio_out = work_dir / "audio.mp3"
    proc_a = subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-v",
            "error",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "48k",
            str(audio_out),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    audio_path = audio_out if (proc_a.returncode == 0 and audio_out.exists() and audio_out.stat().st_size > 0) else None
    return duration, frames, audio_path


def _analyze_local_video_with_gemini(
    video_name: str,
    duration_sec: float,
    frames: list[Path],
    transcript_text: str,
    settings: dict[str, Any],
    api_key: str,
) -> dict[str, Any]:
    """Use Gemini multimodal vision on 4 sampled frames + transcript to dissect viral mechanics."""
    model_name = os.getenv("GEMINI_MODEL", settings["gemini"].get("model", "gemini-3.5-flash-lite"))
    prompt = f"""You are a viral short-form reel analyst for "@avs_alfaaz" (emotional Hindi/Urdu shayari & qawwali 9:16 reels).

Analyze this competitor video:
- File: {video_name}
- Duration: {duration_sec:.1f} seconds
- Transcript / audio lyrics (from Whisper, may be empty if music-only): {transcript_text or '(music / instrumental / unavailable)'}
- Attached images: 4 chronological frames sampled at ~6%, 28%, 56%, and 84% of the video.

Extract concise, actionable insights (NO copying lyrics verbatim; focus on mechanics & craft).
Return ONLY valid JSON:
{{
  "hook_0_3s": "What visually/textually stops the scroll in the first 3 seconds",
  "pacing_style": "Scene/cut rhythm and shot progression across the 4 frames",
  "visual_style": "Palette, lighting, typography placement, and emotional vibe",
  "audio_emotion": "Likely mood, tempo, and vocal/music arc",
  "viral_trigger": "Why viewers would save or DM-share this reel",
  "takeaway_for_avs": "One concrete craft or hook upgrade @avs_alfaaz should test next"
}}"""

    parts: list[Any] = [prompt]
    for fp in frames:
        parts.append(types.Part.from_bytes(data=fp.read_bytes(), mime_type="image/jpeg"))

    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=45000))
    resp = client.models.generate_content(
        model=model_name,
        contents=parts,
        config=types.GenerateContentConfig(temperature=0.35, response_mime_type="application/json"),
    )
    data = _extract_json(resp.text)
    return data if isinstance(data, dict) else {}


def analyze_local_competitors(
    competitors_dir: Path,
    csv_path: Path,
    tracker_path: Path,
    settings: dict[str, Any],
    reprocess: bool = False,
    mock: bool = False,
) -> list[dict[str, Any]]:
    """Scan `competitors/` for MP4/MOV/MKV/WEBM files and analyze each with FFmpeg + Whisper + Gemini."""
    if not competitors_dir.exists():
        competitors_dir.mkdir(parents=True, exist_ok=True)
        print(f"[AVS][Competitor] Created {competitors_dir} — drop competitor MP4 reels there to analyze.")
        return []

    videos = sorted(
        p for p in competitors_dir.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
    )
    if not videos:
        print(f"[AVS][Competitor] No competitor videos found in {competitors_dir}.")
        return []

    tracker = _load_processed_videos(tracker_path)
    processed_map = {} if reprocess else tracker.get("processed", {})
    pending = [v for v in videos if v.name not in processed_map]
    if not pending:
        print("[AVS][Competitor] All local competitor videos already analyzed.")
        return []

    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin and not mock:
        raise FileNotFoundError("FFmpeg not found. Install FFmpeg or set FFMPEG_PATH.")

    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    new_rows: list[dict[str, Any]] = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for vp in pending:
        print(f"[AVS][Competitor] Analyzing local video: {vp.name}", flush=True)
        if mock:
            row = {
                "analyzed_at_utc": now_iso,
                "source_type": "local_video",
                "source_id": f"local:{vp.name}",
                "title_or_file": vp.name,
                "channel_or_creator": "competitor_local",
                "url": "",
                "duration_sec": 18,
                "views": "",
                "likes": "",
                "comments": "",
                "hook_0_3s": "Immediate high-contrast emotional close-up with 4-word Hinglish text hook",
                "pacing_style": "3 visual beats shifting roughly every 6 seconds",
                "visual_style": "Dark moody obsidian slate with warm amber rim light and clean serif text",
                "audio_emotion": "Slow melancholic voiceover peaking at 11s before soft tail fade",
                "viral_trigger": "Strong DM-send relatability around unspoken regret",
                "takeaway_for_avs": "Open directly on visual tension at 0.2s and avoid long empty intros",
            }
            new_rows.append(row)
            continue

        assert ffmpeg_bin is not None
        with tempfile.TemporaryDirectory(prefix="avs_comp_") as tmp:
            work_dir = Path(tmp)
            duration_sec, frames, audio_path = _extract_frames_and_audio(vp, ffmpeg_bin, work_dir)
            transcript_text = ""
            if audio_path and groq_key and groq_key != "your_groq_api_key_here":
                try:
                    t_res = transcribe_audio_file(audio_path, settings, api_key=groq_key, mock=False)
                    transcript_text = str(t_res.get("raw_text", "")).strip()
                except Exception as exc:
                    print(f"[AVS][Competitor] Whisper skipped for {vp.name}: {exc}", flush=True)

            insights: dict[str, Any] = {}
            if gemini_key:
                insights = _analyze_local_video_with_gemini(
                    video_name=vp.name,
                    duration_sec=duration_sec,
                    frames=frames,
                    transcript_text=transcript_text,
                    settings=settings,
                    api_key=gemini_key,
                )
            else:
                print("[AVS][Competitor] GEMINI_API_KEY missing — saving basic duration/transcript metadata only.")

            row = {
                "analyzed_at_utc": now_iso,
                "source_type": "local_video",
                "source_id": f"local:{vp.name}",
                "title_or_file": vp.name,
                "channel_or_creator": "competitor_local",
                "url": "",
                "duration_sec": int(round(duration_sec)),
                "views": "",
                "likes": "",
                "comments": "",
                "hook_0_3s": insights.get("hook_0_3s", ""),
                "pacing_style": insights.get("pacing_style", ""),
                "visual_style": insights.get("visual_style", ""),
                "audio_emotion": insights.get("audio_emotion", ""),
                "viral_trigger": insights.get("viral_trigger", ""),
                "takeaway_for_avs": insights.get("takeaway_for_avs", ""),
            }
            new_rows.append(row)
            tracker.setdefault("processed", {})[vp.name] = {
                "analyzed_at_utc": now_iso,
                "duration_sec": int(round(duration_sec)),
            }

    if new_rows and not mock:
        _append_swipe_rows(csv_path, new_rows)
        _save_processed_videos(tracker_path, tracker)
        print(f"[AVS][Competitor] Saved {len(new_rows)} local reel analysis row(s) -> {csv_path.name}")
    return new_rows


def fetch_trending_youtube_shorts(
    csv_path: Path,
    settings: dict[str, Any],
    api_key: str | None = None,
    mock: bool = False,
) -> list[dict[str, Any]]:
    """Fetch top trending Hindi/Urdu shayari & qawwali YouTube Shorts via YouTube Data API v3."""
    now_iso = datetime.now(timezone.utc).isoformat()
    if mock:
        return [
            {
                "analyzed_at_utc": now_iso,
                "source_type": "youtube_short",
                "source_id": "yt:mock_001",
                "title_or_file": "Khamoshi Ka Dard | Deep Urdu Shayari #shorts",
                "channel_or_creator": "SamplePoetryChannel",
                "url": "https://www.youtube.com/shorts/mock_001",
                "duration_sec": 24,
                "views": 185000,
                "likes": 14200,
                "comments": 410,
                "hook_0_3s": "Title hook promises unspoken late-night truth",
                "pacing_style": "short_24s",
                "visual_style": "dark aesthetic short",
                "audio_emotion": "melancholic shayari",
                "viral_trigger": "High like-to-view ratio (7.7%) on relatable heartbreak",
                "takeaway_for_avs": "Keep target duration tight (18-26s) with a searchable emotion phrase in yt_title",
            }
        ]

    key = (api_key or os.getenv("YOUTUBE_API_KEY", "")).strip()
    if not key or key == "your_youtube_api_key_here":
        print(
            "[AVS][YT] YOUTUBE_API_KEY not set — skipping YouTube Shorts tracker. "
            "(Add a free YouTube Data API v3 key in config/.env or GitHub Secrets to enable.)"
        )
        return []

    cfg = settings.get("competitor_agent", {})
    queries = list(cfg.get("youtube_queries") or [
        "sad urdu shayari status shorts",
        "mirza ghalib jaun elia shayari shorts",
        "nusrat fateh ali khan qawwali status shorts",
        "deep hindi poetry emotional shorts",
    ])
    days_back = int(cfg.get("youtube_days_back", 30))
    max_per_query = int(cfg.get("youtube_max_results", 8))
    published_after = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%dT%H:%M:%SZ")

    existing_ids = _load_existing_source_ids(csv_path)
    video_ids: list[str] = []
    seen_now: set[str] = set()

    for q in queries:
        try:
            resp = requests.get(
                "https://www.googleapis.com/youtube/v3/search",
                params={
                    "part": "snippet",
                    "type": "video",
                    "videoDuration": "short",
                    "order": "viewCount",
                    "publishedAfter": published_after,
                    "relevanceLanguage": "hi",
                    "regionCode": "IN",
                    "maxResults": max_per_query,
                    "q": q,
                    "key": key,
                },
                timeout=20,
            )
            if resp.status_code >= 400:
                print(f"[AVS][YT] Search failed for '{q}' ({resp.status_code}): {resp.text[:200]}")
                continue
            for item in resp.json().get("items") or []:
                vid = str((item.get("id") or {}).get("videoId", "")).strip()
                if vid and vid not in seen_now and f"yt:{vid}" not in existing_ids:
                    seen_now.add(vid)
                    video_ids.append(vid)
        except Exception as exc:
            print(f"[AVS][YT] Search error for '{q}': {exc}")

    if not video_ids:
        print("[AVS][YT] No new trending YouTube Shorts found.")
        return []

    rows: list[dict[str, Any]] = []
    for chunk_start in range(0, len(video_ids), 50):
        chunk = video_ids[chunk_start : chunk_start + 50]
        try:
            v_resp = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={
                    "part": "snippet,statistics,contentDetails",
                    "id": ",".join(chunk),
                    "key": key,
                },
                timeout=20,
            )
            if v_resp.status_code >= 400:
                print(f"[AVS][YT] Videos API error ({v_resp.status_code}): {v_resp.text[:200]}")
                continue
            items = v_resp.json().get("items") or []
        except Exception as exc:
            print(f"[AVS][YT] Videos API error: {exc}")
            continue

        for item in items:
            vid = str(item.get("id", "")).strip()
            sn = item.get("snippet") or {}
            st = item.get("statistics") or {}
            cd = item.get("contentDetails") or {}
            dur_sec = _parse_iso_duration(str(cd.get("duration", "")))
            # Filter to poetic Short sweet-spot (12-45s), skipping record-label & comedy/meme spam
            title = str(sn.get("title", "")).strip()
            channel_title = str(sn.get("channelTitle", "")).strip()
            if dur_sec < 12 or dur_sec > 45 or _is_copyright_risky(title, channel_title) or _is_off_niche(title, channel_title):
                continue

            views = int(st.get("viewCount") or 0)
            likes = int(st.get("likeCount") or 0)
            comments = int(st.get("commentCount") or 0)
            eng_pct = ((likes + comments * 3) / views * 100.0) if views > 0 else 0.0

            rows.append(
                {
                    "analyzed_at_utc": now_iso,
                    "source_type": "youtube_short",
                    "source_id": f"yt:{vid}",
                    "title_or_file": title,
                    "channel_or_creator": channel_title,
                    "url": f"https://www.youtube.com/shorts/{vid}",
                    "duration_sec": dur_sec,
                    "views": views,
                    "likes": likes,
                    "comments": comments,
                    "hook_0_3s": title[:80],
                    "pacing_style": f"short_{dur_sec}s",
                    "visual_style": "youtube_short",
                    "audio_emotion": "shayari/qawwali",
                    "viral_trigger": f"views={views}, weighted_engagement={eng_pct:.1f}%",
                    "takeaway_for_avs": "Check top-ranked title hook & duration band for next AVS reel",
                }
            )

    rows.sort(key=lambda r: int(r.get("views") or 0), reverse=True)
    top_rows = rows[:15]
    if top_rows:
        _append_swipe_rows(csv_path, top_rows)
        print(f"[AVS][YT] Saved {len(top_rows)} trending YouTube Shorts -> {csv_path.name}")
    return top_rows


def update_learnings_markdown(
    csv_path: Path,
    learnings_path: Path,
    settings: dict[str, Any],
    mock: bool = False,
) -> Path:
    """Synthesize `research/swipe-file.csv` into concise actionable `memory/learnings.md`."""
    learnings_path.parent.mkdir(parents=True, exist_ok=True)
    if not csv_path.exists():
        return learnings_path

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return learnings_path

    recent = rows[-25:]
    updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()

    if not mock and gemini_key:
        model_name = os.getenv("GEMINI_MODEL", settings["gemini"].get("model", "gemini-3.5-flash-lite"))
        prompt = f"""You are the growth strategist for "@avs_alfaaz" (Hindi/Urdu shayari & qawwali 9:16 vertical reels).

Review these {len(recent)} analyzed competitor reels and trending Shorts from `research/swipe-file.csv`:
{json.dumps(recent, ensure_ascii=False, indent=2)[:12000]}

Write a crisp, high-signal Markdown playbook (under 1,600 characters) to inject directly into our content generation agent. Include ONLY these sections:
- **Winning Hook Patterns** (3-4 bullets)
- **Optimal Duration & Pacing** (2-3 bullets)
- **Caption, Share & Comment Triggers** (3 bullets)
- **Visual Craft Upgrades to Test** (2-3 bullets)
- **Avoid** (2 bullets)

Rules: Be concrete, tailored to Hindi/Urdu shayari & qawwali, and never copy competitor lines verbatim."""
        try:
            client = genai.Client(api_key=gemini_key, http_options=types.HttpOptions(timeout=30000))
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.35),
            )
            body = (resp.text or "").strip()
            if body:
                md = f"# AVS Competitor & Audience Learnings\n\n_Last updated: {updated_at} | Rows analyzed: {len(rows)}_\n\n{body}\n"
                learnings_path.write_text(md, encoding="utf-8")
                print(f"[AVS][Memory] Updated {learnings_path.name} via Gemini ({len(rows)} total swipe rows).")
                return learnings_path
        except Exception as exc:
            print(f"[AVS][Memory] Gemini synthesis skipped ({type(exc).__name__}: {exc}). Writing structured summary.")

    # Deterministic fallback summary
    durations = [int(r["duration_sec"]) for r in recent if str(r.get("duration_sec", "")).isdigit() and int(r["duration_sec"]) > 0]
    avg_dur = round(sum(durations) / len(durations)) if durations else 22
    hooks = [r.get("hook_0_3s", "").strip() for r in recent if r.get("hook_0_3s", "").strip()][-5:]
    takeaways = [r.get("takeaway_for_avs", "").strip() for r in recent if r.get("takeaway_for_avs", "").strip()][-5:]

    md = (
        f"# AVS Competitor & Audience Learnings\n\n"
        f"_Last updated: {updated_at} | Rows analyzed: {len(rows)}_\n\n"
        f"## Optimal Duration & Pacing\n"
        f"- Average duration across analyzed reels: **~{avg_dur}s**.\n"
        f"- Shift visual framing/mood every ~5–7s to sustain retention.\n\n"
        f"## Observed Hook Angles\n"
        + ("\n".join(f"- {h}" for h in hooks) or "- Open immediately on emotional tension (0–2.5s).")
        + "\n\n## Actionable Takeaways for `@avs_alfaaz`\n"
        + ("\n".join(f"- {t}" for t in takeaways) or "- Keep captions human Hinglish with a natural DM-share trigger.")
        + "\n"
    )
    learnings_path.write_text(md, encoding="utf-8")
    print(f"[AVS][Memory] Updated {learnings_path.name} (structured summary).")
    return learnings_path


def run_competitor_agent(
    local_only: bool = False,
    yt_only: bool = False,
    reprocess: bool = False,
    mock: bool = False,
) -> int:
    _load_env()
    settings = _load_settings()
    cfg = settings.get("competitor_agent", {})

    competitors_dir = BASE_DIR / cfg.get("competitors_dir", "competitors")
    csv_path = BASE_DIR / cfg.get("swipe_file", "research/swipe-file.csv")
    tracker_path = BASE_DIR / cfg.get("processed_file", "research/competitors_processed.json")
    learnings_path = BASE_DIR / cfg.get("trends_file", "memory/yt_trends.md")

    total_new = 0
    if not yt_only:
        total_new += len(
            analyze_local_competitors(
                competitors_dir=competitors_dir,
                csv_path=csv_path,
                tracker_path=tracker_path,
                settings=settings,
                reprocess=reprocess,
                mock=mock,
            )
        )
    if not local_only:
        total_new += len(fetch_trending_youtube_shorts(csv_path=csv_path, settings=settings, mock=mock))

    if total_new > 0 and not mock:
        update_learnings_markdown(csv_path=csv_path, learnings_path=learnings_path, settings=settings, mock=False)
    elif mock:
        print(f"[AVS][Competitor] Mock run complete — simulated {total_new} row(s), no repo files modified.")
    else:
        print("[AVS][Competitor] No new rows added; learnings.md unchanged.")
    return 0


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="AVS Competitor Reel & YouTube Shorts Analyzer")
    p.add_argument("--local-only", action="store_true", help="Only analyze local competitors/*.mp4 files.")
    p.add_argument("--yt-only", action="store_true", help="Only fetch trending YouTube Shorts.")
    p.add_argument("--reprocess", action="store_true", help="Re-analyze previously processed local videos.")
    p.add_argument("--mock", action="store_true", help="Run offline dry-run without API calls or file writes.")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    sys.exit(
        run_competitor_agent(
            local_only=args.local_only,
            yt_only=args.yt_only,
            reprocess=args.reprocess,
            mock=args.mock,
        )
    )
