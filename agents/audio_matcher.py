"""Audio Matcher Agent: Pairs each script with the best track in audio_bank/tracks.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_tracks(tracks_path: str | Path) -> list[dict[str, Any]]:
    """Load the audio bank metadata catalog."""
    path = Path(tracks_path)
    if not path.exists():
        raise FileNotFoundError(f"Audio bank catalog not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        tracks = json.load(f)
    if not isinstance(tracks, list) or not tracks:
        raise ValueError("audio_bank/tracks.json must contain a non-empty list of tracks.")
    return tracks


def _normalize_tokens(value: Any) -> set[str]:
    if isinstance(value, list):
        return {str(v).strip().lower() for v in value if str(v).strip()}
    if isinstance(value, str):
        parts = value.replace("/", ",").replace(" ", ",").split(",")
        return {p.strip().lower() for p in parts if p.strip()}
    return set()


def match_track_for_script(
    script: dict[str, Any],
    tracks: list[dict[str, Any]],
    audio_dir: Path,
    duration_tolerance: int = 12,
) -> dict[str, Any]:
    """Score every track by mood, format, tempo, language, and duration proximity."""
    script_moods = _normalize_tokens(script.get("mood", []))
    script_format = str(script.get("format", "")).strip().lower()
    if script_format:
        script_moods.add(script_format)
    script_tempo = str(script.get("tempo", "")).strip().lower()
    script_langs = _normalize_tokens(script.get("language", ""))
    target_dur = int(script.get("estimated_duration_sec") or script.get("target_duration_sec") or 24)

    best_track: dict[str, Any] | None = None
    best_score = -1.0
    best_reasons: list[str] = []

    for track in tracks:
        score = 0.0
        reasons: list[str] = []

        track_moods = _normalize_tokens(track.get("mood", []))
        overlap = sorted(script_moods & track_moods)
        if overlap:
            score += len(overlap) * 3.0
            reasons.append(f"mood match ({', '.join(overlap)})")

        # Tempo match
        if script_tempo and script_tempo == str(track.get("tempo", "")).strip().lower():
            score += 2.0
            reasons.append(f"tempo ({script_tempo})")

        # Language affinity
        track_langs = _normalize_tokens(track.get("language", ""))
        if script_langs & track_langs or "hindustani" in track_langs or "hindustani" in script_langs:
            score += 1.5
            reasons.append(f"language ({track.get('language')})")

        # Duration fit (prefer tracks >= target duration and within tolerance)
        track_dur = int(track.get("duration", 0))
        diff = abs(track_dur - target_dur)
        if track_dur >= target_dur and diff <= duration_tolerance:
            score += 3.0 - (diff / max(1, duration_tolerance))
            reasons.append(f"duration fit ({track_dur}s vs {target_dur}s)")
        elif diff <= duration_tolerance:
            score += 1.5 - (diff / max(1, duration_tolerance))
            reasons.append(f"close duration ({track_dur}s vs {target_dur}s)")
        else:
            score -= 0.5

        if score > best_score:
            best_score = score
            best_track = track
            best_reasons = reasons

    assert best_track is not None
    file_path = audio_dir / str(best_track.get("filename", ""))
    return {
        "track_id": best_track.get("id"),
        "title": best_track.get("title"),
        "filename": best_track.get("filename"),
        "duration": best_track.get("duration"),
        "tempo": best_track.get("tempo"),
        "language": best_track.get("language"),
        "mood": best_track.get("mood", []),
        "match_score": round(best_score, 2),
        "match_reasons": best_reasons or ["best available fallback"],
        "file_exists": file_path.exists(),
        "file_path": str(file_path),
    }


def match_all_tracks(
    scripts: list[dict[str, Any]],
    settings: dict[str, Any],
    base_dir: Path,
) -> list[dict[str, Any]]:
    """Attach a `matched_audio` object to every script."""
    tracks_file = base_dir / settings["audio_bank"].get("tracks_file", "audio_bank/tracks.json")
    audio_dir = tracks_file.parent
    tolerance = int(settings["audio_bank"].get("duration_tolerance_seconds", 12))
    tracks = load_tracks(tracks_file)

    enriched: list[dict[str, Any]] = []
    for script in scripts:
        item = dict(script)
        item["matched_audio"] = match_track_for_script(script, tracks, audio_dir, tolerance)
        enriched.append(item)
    return enriched
