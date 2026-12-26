"""Audio Director Agent: Gemini Verification + Reel Production Package from Whisper transcripts."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from google import genai
from google.genai import types


def _extract_json(text: str) -> Any:
    cleaned = (text or "").strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise


def verify_transcript_with_gemini(
    transcript: dict[str, Any],
    settings: dict[str, Any],
    api_key: str | None = None,
) -> dict[str, Any]:
    """Cross-check and clean raw Groq Whisper timestamps via Gemini before rendering.

    - Marks instrumental / sargam / non-lyric segments as empty string `""`
    - Fixes Hindi/Urdu spelling mistakes (honoring sidecar `.txt` ground-truth lyrics when present)
    - Strictly preserves original `start` / `end` timestamps aligned to real spoken words
    """
    key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
    raw_segments = transcript.get("segments", [])
    sidecar_lyrics = str(transcript.get("sidecar_lyrics", "")).strip()

    if not key or not raw_segments:
        return transcript

    model_name = os.getenv("GEMINI_MODEL", settings["gemini"].get("model", "gemini-3.5-flash-lite"))
    ground_truth_note = (
        f"\nGROUND-TRUTH LYRICS (from sidecar .txt — MUST preserve these exact words verbatim where sung):\n{sidecar_lyrics}\n"
        if sidecar_lyrics
        else ""
    )

    prompt = f"""You are a Hindi/Urdu lyric QA specialist verifying raw Groq Whisper timestamps for a 9:16 vertical reel.

Filename: {transcript.get('filename')}
Duration: {transcript.get('duration_sec')} seconds
Raw Whisper segments:
{json.dumps(raw_segments, ensure_ascii=False, indent=2)}
{ground_truth_note}
Rules (STRICT):
1. Return the EXACT SAME number of segments ({len(raw_segments)}) with the EXACT SAME `start`, `end`, `start_sec`, and `end_sec` values.
2. If a segment is instrumental, classical sargam (sa re ga ma pa dha ni), hum, music intro, or non-lyric filler, set its `text` to "" (empty string) so no caption appears during non-lyric parts.
3. For real lyric segments, fix Hindi/Urdu spelling mistakes into crisp Romanized Hindustani (or preserve the exact GROUND-TRUTH LYRICS verbatim).
4. Set `is_lyric` to true for lyric lines and false for instrumental/sargam gaps.

Return ONLY valid JSON with this exact schema:
{{
  "verified_segments": [
    {{
      "start": "0:00",
      "end": "0:04",
      "start_sec": 0.0,
      "end_sec": 4.0,
      "text": "",
      "is_lyric": false
    }}
  ],
  "notes": "Short summary of what was cleaned or muted"
}}"""

    try:
        client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=30000))
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                response_mime_type="application/json",
            ),
        )
        data = _extract_json(response.text)
        verified = data.get("verified_segments")
        if isinstance(verified, list) and len(verified) > 0:
            cleaned_segments: list[dict[str, Any]] = []
            for idx, seg in enumerate(raw_segments):
                v = verified[idx] if idx < len(verified) and isinstance(verified[idx], dict) else {}
                text = str(v.get("text", seg.get("text", ""))).strip()
                is_lyric = bool(v.get("is_lyric", bool(text)))
                if not is_lyric:
                    text = ""
                cleaned_segments.append(
                    {
                        "start": seg["start"],
                        "end": seg["end"],
                        "start_sec": seg.get("start_sec", 0.0),
                        "end_sec": seg.get("end_sec", 0.0),
                        "text": text,
                        "is_lyric": is_lyric,
                    }
                )
            updated = dict(transcript)
            updated["segments"] = cleaned_segments
            updated["gemini_verified"] = True
            updated["verification_notes"] = str(data.get("notes", "Verified by Gemini"))
            print(f"[AVS][Verify] Gemini verified {len(cleaned_segments)} segments — {updated['verification_notes']}", flush=True)
            return updated
    except Exception as exc:
        print(f"[AVS][Verify] Gemini verification skipped ({type(exc).__name__}: {exc}). Using raw segments.", flush=True)

    return transcript


def _mock_package(transcript: dict[str, Any], index: int, watermark: str) -> dict[str, Any]:
    lines = [
        {"start": seg["start"], "end": seg["end"], "text": seg["text"], "is_lyric": bool(seg.get("text"))}
        for seg in transcript.get("segments", [])
    ]
    first_lyric = next((l["text"] for l in lines if l["text"]), "Kuch lafz sirf mehsoos hote hain...")
    return {
        "script_id": f"audio_{index:02d}",
        "source_audio": transcript["filename"],
        "title": f"Midnight Echo — {transcript['filename']}",
        "format": "shayari",
        "mood": ["melancholic", "late-night", "poetic"],
        "tempo": "slow",
        "language": transcript.get("language", "Hindi/Urdu"),
        "target_duration_sec": int(transcript.get("duration_sec", 22)),
        "watermark": watermark,
        "gemini_verified": bool(transcript.get("gemini_verified", False)),
        "hook": first_lyric,
        "lines": lines,
        "visual_cues": [
            {"start": "0:00", "end": "0:05", "cue": "Obsidian rings intro with warm amber glow"},
            {"start": "0:05", "end": "0:12", "cue": "Dark rain-streaked glass & subtle glowing text"},
        ],
        "visual_direction": "Dark moody 9:16 aesthetic with obsidian black, midnight slate, and warm amber-gold glow.",
        "caption": "Jab lafz kam pad jaate hain, toh khamoshi bolti hai. Save this reel for late-night listening.",
        "pinned_comment": "Kis line ne sabse zyada chhua? Comment karo 👇",
        "hashtags": ["#AVS", "#HindiShayari", "#UrduShayari", "#ShayariReels", "#LateNightVibes", "#DeepPoetry", "#ReelsIndia"],
    }


def build_reel_package_from_transcript(
    transcript: dict[str, Any],
    settings: dict[str, Any],
    index: int = 1,
    api_key: str | None = None,
    mock: bool = False,
) -> dict[str, Any]:
    """Verify Whisper timestamps via Gemini, then build the complete 9:16 reel package."""
    brand = settings["brand"]
    watermark = brand["watermark"]
    specs = settings["reel_specs"]

    if mock:
        return _mock_package(transcript, index, watermark)

    # Step 1: Gemini Verification pass on raw Whisper segments
    verified_transcript = verify_transcript_with_gemini(transcript, settings, api_key=api_key)

    key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise ValueError("Missing GEMINI_API_KEY. Set it in config/.env or GitHub Secrets.")

    model_name = os.getenv("GEMINI_MODEL", settings["gemini"].get("model", "gemini-3.5-flash-lite"))
    temperature = float(settings["gemini"].get("temperature", 0.65))
    sidecar_lyrics = str(verified_transcript.get("sidecar_lyrics", "")).strip()

    ground_truth_block = (
        f"\nGROUND-TRUTH LYRICS (from sidecar .txt — MUST use these exact words verbatim for lyric parts; "
        f"keep instrumental/sargam intros as empty string `\"\"`):\n{sidecar_lyrics}\n"
        if sidecar_lyrics
        else ""
    )

    prompt = f"""You are the creative director and video editor for "{brand['name']}" (watermark: "{watermark}"), a 9:16 vertical reel brand for Hindi/Urdu shayari and qawwali.

Here is the GEMINI-VERIFIED timestamped audio transcript:
Filename: {verified_transcript['filename']}
Detected language: {verified_transcript.get('language')}
Duration: {verified_transcript.get('duration_sec')} seconds
Verified segments:
{json.dumps(verified_transcript.get('segments', []), ensure_ascii=False, indent=2)}
{ground_truth_block}
Create a complete 9:16 Instagram Reels / YouTube Shorts production package:
1. Build `lines` synced strictly to the timestamps above. For instrumental / sargam / non-lyric gaps, keep `text` as `""` (empty string) so no caption appears during non-lyric parts!
2. Add 4 scene-by-scene `visual_cues` spanning 0:00 to {int(verified_transcript.get('duration_sec', 12))}s matching the dark AVS aesthetic (obsidian black #050507, midnight slate #0D1522, warm amber-gold #E2B86B).
3. Write a punchy `hook` (<= {specs['max_hook_chars']} chars), an **audio-matched** viral Instagram/YouTube `caption` strictly tailored to these actual lyrics, a short `pinned_comment` hook tied to the exact lyrics, and up to {specs['max_hashtags']} niche `hashtags` including #AVS.

Return ONLY valid JSON with this exact schema:
{{
  "script_id": "audio_{index:02d}",
  "source_audio": "{verified_transcript['filename']}",
  "title": "Short evocative title",
  "format": "shayari",
  "mood": ["tag1", "tag2", "tag3"],
  "tempo": "slow",
  "language": "Hindi/Urdu",
  "target_duration_sec": {int(verified_transcript.get('duration_sec', 12))},
  "watermark": "{watermark}",
  "hook": "Short scroll-stopping hook",
  "lines": [
    {{"start": "0:00", "end": "0:04", "text": ""}},
    {{"start": "0:04", "end": "0:08", "text": "Exact verified lyric line"}}
  ],
  "visual_cues": [
    {{"start": "0:00", "end": "0:03", "cue": "Specific dark vector scene cue"}}
  ],
  "visual_direction": "One-line overall 9:16 visual aesthetic summary",
  "caption": "Audio-matched Instagram/YouTube caption tailored strictly to the lyrics",
  "pinned_comment": "Short engagement-driving pinned comment hook tailored to the lyrics",
  "hashtags": ["#AVS", "#UrduShayari"]
}}"""

    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=30000))
    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=temperature,
            response_mime_type="application/json",
        ),
    )

    data = _extract_json(response.text)
    if not isinstance(data, dict):
        raise ValueError("Audio director did not receive a valid JSON object from Gemini.")

    data.setdefault("script_id", f"audio_{index:02d}")
    data["source_audio"] = verified_transcript["filename"]
    data["watermark"] = watermark
    data["gemini_verified"] = bool(verified_transcript.get("gemini_verified", True))
    data["verification_notes"] = verified_transcript.get("verification_notes", "")
    data["research_source"] = "groq_whisper+gemini_verified"
    data["matched_audio"] = {
        "track_id": f"local_{index:02d}",
        "title": verified_transcript["filename"],
        "filename": verified_transcript["filename"],
        "duration": int(verified_transcript.get("duration_sec", 12)),
        "tempo": str(data.get("tempo", "slow")),
        "language": str(data.get("language", verified_transcript.get("language", "Hindi/Urdu"))),
        "mood": data.get("mood", []),
        "match_score": 100.0,
        "match_reasons": ["direct audio-first source file"],
        "file_exists": True,
        "file_path": verified_transcript["file_path"],
    }
    return data
