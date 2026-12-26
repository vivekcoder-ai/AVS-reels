"""Audio Transcriber Agent: Scans audio_bank/ for new .m4a/.mp3 files and transcribes via Groq Whisper API."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests


GROQ_TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
DEFAULT_WHISPER_MODEL = "whisper-large-v3-turbo"
SUPPORTED_EXTENSIONS = {".m4a", ".mp3"}


def _format_ts(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    mins, secs = divmod(total, 60)
    return f"{mins}:{secs:02d}"


def load_processed_log(tracker_path: Path) -> dict[str, Any]:
    """Load the JSON tracker of already-processed audio filenames."""
    if not tracker_path.exists():
        return {"processed": {}}
    try:
        data = json.loads(tracker_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("processed"), dict):
            return data
    except (json.JSONDecodeError, OSError):
        pass
    return {"processed": {}}


def save_processed_log(tracker_path: Path, tracker: dict[str, Any]) -> None:
    """Persist the processed audio tracker to disk."""
    tracker_path.parent.mkdir(parents=True, exist_ok=True)
    tracker_path.write_text(json.dumps(tracker, ensure_ascii=False, indent=2), encoding="utf-8")


def mark_audio_processed(
    tracker_path: Path,
    filename: str,
    batch_id: str,
    title: str = "",
) -> None:
    """Record a filename as processed so future runs skip it."""
    tracker = load_processed_log(tracker_path)
    tracker["processed"][filename] = {
        "batch_id": batch_id,
        "title": title,
        "processed_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    save_processed_log(tracker_path, tracker)


def scan_new_audio_files(
    audio_dir: Path,
    tracker_path: Path,
    extensions: set[str] | None = None,
    reprocess: bool = False,
) -> list[Path]:
    """Return sorted list of .m4a/.mp3 files in audio_bank/ not yet processed."""
    if not audio_dir.exists():
        return []
    allowed = {ext.lower() for ext in (extensions or SUPPORTED_EXTENSIONS)}
    processed = set() if reprocess else set(load_processed_log(tracker_path).get("processed", {}).keys())

    files = [
        p
        for p in sorted(audio_dir.iterdir())
        if p.is_file() and p.suffix.lower() in allowed and p.name not in processed
    ]
    return files


def _load_sidecar_lyrics(audio_path: Path) -> str:
    """Load optional sidecar <stem>.txt lyrics file sitting next to the audio file."""
    sidecar = audio_path.with_suffix(".txt")
    if sidecar.exists() and sidecar.is_file():
        return sidecar.read_text(encoding="utf-8").strip()
    return ""


def _mock_transcript(audio_path: Path) -> dict[str, Any]:
    sidecar_lyrics = _load_sidecar_lyrics(audio_path)
    return {
        "filename": audio_path.name,
        "file_path": str(audio_path),
        "duration_sec": 22,
        "language": "hi",
        "sidecar_lyrics": sidecar_lyrics,
        "raw_text": sidecar_lyrics or "Khamoshi mein bhi teri yaad aati hai, har shaam tera naam leke jaati hai.",
        "segments": [
            {"start": "0:00", "end": "0:05", "start_sec": 0.0, "end_sec": 5.0, "text": "Khamoshi mein bhi teri yaad aati hai"},
            {"start": "0:05", "end": "0:12", "start_sec": 5.0, "end_sec": 12.0, "text": "Har shaam tera naam leke jaati hai"},
            {"start": "0:12", "end": "0:18", "start_sec": 12.0, "end_sec": 18.0, "text": "Humne chaha tha bhool jaana tujhe"},
            {"start": "0:18", "end": "0:22", "start_sec": 18.0, "end_sec": 22.0, "text": "Par saans har baar wahi keh jaati hai"},
        ],
    }


def transcribe_audio_file(
    audio_path: Path,
    settings: dict[str, Any],
    api_key: str | None = None,
    mock: bool = False,
) -> dict[str, Any]:
    """Transcribe an audio file with exact timestamps using Groq Whisper API."""
    if mock:
        return _mock_transcript(audio_path)

    key = api_key or os.getenv("GROQ_API_KEY", "").strip()
    if not key or key == "your_groq_api_key_here":
        raise ValueError(
            "Missing GROQ_API_KEY. Paste your real Groq API key into config/.env (or GitHub Secrets)."
        )

    groq_cfg = settings.get("groq", {})
    endpoint = groq_cfg.get("endpoint", GROQ_TRANSCRIPTION_URL)
    model = groq_cfg.get("whisper_model", DEFAULT_WHISPER_MODEL)
    language = str(groq_cfg.get("language", "hi")).strip()
    base_hint = str(
        groq_cfg.get(
            "prompt_hint",
            "Hindi Urdu shayari, ghazal, qawwali, classical sargam, Hindustani poetic lyrics.",
        )
    ).strip()

    sidecar_lyrics = _load_sidecar_lyrics(audio_path)
    prompt_hint = f"{base_hint}\n{sidecar_lyrics}" if sidecar_lyrics else base_hint
    if sidecar_lyrics:
        print(f"[AVS][Audio] Found sidecar ground-truth lyrics: {audio_path.with_suffix('.txt').name}")

    mime_type = "audio/mp4" if audio_path.suffix.lower() == ".m4a" else "audio/mpeg"

    form_data: dict[str, str] = {
        "model": model,
        "response_format": "verbose_json",
        "timestamp_granularities[]": "segment",
        "temperature": "0",
        "prompt": prompt_hint[:800],
    }
    if language:
        form_data["language"] = language

    with audio_path.open("rb") as f:
        resp = requests.post(
            endpoint,
            headers={"Authorization": f"Bearer {key}"},
            data=form_data,
            files={"file": (audio_path.name, f, mime_type)},
            timeout=120,
        )

    if resp.status_code >= 400:
        raise RuntimeError(f"Groq Whisper API error ({resp.status_code}) for {audio_path.name}: {resp.text[:300]}")

    payload = resp.json()
    raw_segments = payload.get("segments") or []
    segments: list[dict[str, Any]] = []
    max_end = float(payload.get("duration") or 0)

    for seg in raw_segments:
        start_sec = float(seg.get("start", 0.0))
        end_sec = float(seg.get("end", start_sec + 2.0))
        max_end = max(max_end, end_sec)
        segments.append(
            {
                "start": _format_ts(start_sec),
                "end": _format_ts(end_sec),
                "start_sec": round(start_sec, 2),
                "end_sec": round(end_sec, 2),
                "text": str(seg.get("text", "")).strip(),
            }
        )

    # Fallback if Whisper returned text without segments
    if not segments and payload.get("text"):
        end_sec = max(1.0, max_end or 20.0)
        segments.append(
            {
                "start": "0:00",
                "end": _format_ts(end_sec),
                "start_sec": 0.0,
                "end_sec": round(end_sec, 2),
                "text": str(payload["text"]).strip(),
            }
        )

    return {
        "filename": audio_path.name,
        "file_path": str(audio_path),
        "duration_sec": int(round(max_end)) if max_end else 24,
        "language": str(payload.get("language") or language or "hi"),
        "sidecar_lyrics": sidecar_lyrics,
        "raw_text": str(payload.get("text", "")).strip(),
        "segments": segments,
    }
