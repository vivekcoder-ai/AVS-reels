"""Audio Director Agent: Gemini Verification + Reel Production Package from Whisper transcripts."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

BASE_DIR = Path(__file__).resolve().parent.parent


BANNED_HASHTAGS = {
    "#reelitfeelit",
    "#explorepage",
    "#explore",
    "#viral",
    "#viralshayari",
    "#fyp",
    "#trending",
    "#reelsindia",
    "#reels",
}


def _clean_caption_and_hashtags(
    caption: str,
    hashtags: list[Any] | None,
    max_tags: int = 5,
    brand_tag: str = "#AVS",
) -> tuple[str, list[str]]:
    """Strip inline hashtags from caption, remove spam/duplicates, and cap strictly to max_tags."""
    # Remove any inline or trailing #hashtags Gemini might sneak into caption
    clean_cap = re.sub(r"(?<!\w)#\w+", "", str(caption or ""))
    # Clean leftover empty lines / extra spaces while preserving intentional line breaks
    lines = [" ".join(ln.split()) for ln in clean_cap.splitlines()]
    clean_cap = "\n".join(ln for ln in lines if ln).strip()

    seen: set[str] = set()
    cleaned_tags: list[str] = []

    def _add(raw: str) -> None:
        t = str(raw or "").strip()
        if not t:
            return
        if not t.startswith("#"):
            t = f"#{t}"
        # Keep valid single hashtag token only
        m = re.match(r"^#[A-Za-z0-9_]+", t)
        if not m:
            return
        tok = m.group(0)
        low = tok.lower()
        if low in BANNED_HASHTAGS or low in seen:
            return
        seen.add(low)
        cleaned_tags.append(tok)

    # Always keep brand tag first if present in list or default
    _add(brand_tag)
    for item in (hashtags or []):
        _add(str(item))
        if len(cleaned_tags) >= max_tags:
            break

    # Safe fallback tags if Gemini returned fewer than 3 valid tags
    if len(cleaned_tags) < 3:
        for fb in ("#UrduShayari", "#HindiShayari", "#Shayari", "#AestheticReels"):
            _add(fb)
            if len(cleaned_tags) >= max_tags:
                break

    return clean_cap, cleaned_tags[:max_tags]


def _load_learnings_context(settings: dict[str, Any], max_chars: int = 1800) -> str:
    """Load concise competitor/audience learnings from `memory/learnings.md` if present."""
    rel_path = (settings.get("competitor_agent") or {}).get("learnings_file", "memory/learnings.md")
    learnings_path = BASE_DIR / rel_path
    if not learnings_path.exists():
        return ""
    try:
        text = learnings_path.read_text(encoding="utf-8").strip()
        return text[:max_chars]
    except OSError:
        return ""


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
        "hook_variants": [
            first_lyric,
            "Raat ko 2 baje yeh line alag hi chubhti hai...",
            "Unko bhejo jo bina kahe sab samajh jaate hain.",
        ],
        "share_trigger": "Send this to the one person this line reminded you of.",
        "save_trigger": "Save this for a quiet 2 AM revisit.",
        "lines": lines,
        "visual_cues": [
            {"start": "0:00", "end": "0:05", "cue": "Obsidian rings intro with warm amber glow"},
            {"start": "0:05", "end": "0:12", "cue": "Dark rain-streaked glass & subtle glowing text"},
        ],
        "visual_direction": "Dark moody 9:16 aesthetic with obsidian black, midnight slate, and warm amber-gold glow.",
        "caption": "Kuch log zindagi mein reh kar bhi door ho jaate hain...\nUsko bhejo jo bina kahe yeh mehsoos kar sake.\nSave for 2 AM listening.",
        "pinned_comment": "Kis ke naam yeh line adhoori reh gayi? Sirf unke initials likho...",
        "yt_title": "Khamoshi Mein Bhi Teri Yaad | Deep Hindi Shayari #shorts",
        "yt_description": "Late-night Hindi/Urdu shayari by @avs_alfaaz. Save and share with someone who feels this silence.",
        "hashtags": ["#AVS", "#HindiShayari", "#UrduShayari", "#ShayariReels", "#LateNightPoetry", "#DeepShayari", "#Alfaaz"],
        "carousel_slides": [
            {"eyebrow": "RAAT KE ALFAAZ", "text": first_lyric, "subtext": "Swipe slowly →"},
            {"eyebrow": "01", "text": lines[1]["text"] if len(lines) > 1 and lines[1]["text"] else first_lyric, "subtext": ""},
            {"eyebrow": "02", "text": lines[2]["text"] if len(lines) > 2 and lines[2]["text"] else "Kuch khamoshiyan shor se zyada bolti hain.", "subtext": ""},
            {"eyebrow": "SAVE & SHARE", "text": "Usko bhejo jise yeh line sunni chahiye.", "subtext": "@avs_alfaaz"},
        ],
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
    learnings_text = _load_learnings_context(settings)
    learnings_block = (
        f"\nCOMPETITOR & AUDIENCE LEARNINGS (apply winning patterns as inspiration — NEVER copy verbatim):\n{learnings_text}\n"
        if learnings_text
        else ""
    )

    prompt = f"""You are the viral growth & creative director for "{brand['name']}" (handle: "@avs_alfaaz", watermark: "{watermark}"), a 9:16 vertical reel brand for deeply emotional Hindi/Urdu shayari and qawwali.

Here is the GEMINI-VERIFIED timestamped audio transcript:
Filename: {verified_transcript['filename']}
Detected language: {verified_transcript.get('language')}
Duration: {verified_transcript.get('duration_sec')} seconds
Verified segments:
{json.dumps(verified_transcript.get('segments', []), ensure_ascii=False, indent=2)}
{ground_truth_block}{learnings_block}
Create a REACH-ENGINEERED 9:16 Instagram Reels + YouTube Shorts + 4:5 Carousel package optimized for DM Shares, Saves, Replays, and High-Velocity Comments:
1. Build `lines` synced strictly to the timestamps above. For instrumental / sargam / non-lyric gaps, keep `text` as `""` (empty string) so no caption appears during non-lyric parts!
2. Add 4 scene-by-scene `visual_cues` spanning 0:00 to {int(verified_transcript.get('duration_sec', 12))}s matching the dark AVS aesthetic (obsidian black #050507, midnight slate #0D1522, warm amber-gold #E2B86B).
3. Write `hook_variants`: 3 distinct scroll-stopping 0-2.5s hooks (<= {specs['max_hook_chars']} chars each):
   - Variant 1: quiet emotional truth / curiosity gap
   - Variant 2: late-night / 2 AM relatable POV
   - Variant 3: subtle "send this to someone" mirror hook
   Set `hook` to the strongest of the 3.
4. Write `share_trigger` (natural Hinglish DM-send line, e.g. "Usko bhejo jo bina kahe sab samajh jaata hai...") and `save_trigger` (natural Hinglish save line).
5. Write a tight, deeply HUMAN Hinglish `caption` (2-3 short lines max) — **NO `#hashtags` inside `caption` at all**:
   - Line 1: Poetic emotional line tied directly to the actual lyrics (mention the poet/mood if known)
   - Line 2: Subtle atmospheric cue like "Best experienced with headphones 🎧" OR a quiet DM-share line (NEVER generic bot phrases like "Rate this 1-10", "Tag that one person", "Double tap", or "Follow for more")
   - Line 3: Short save cue like "Save for late nights 🌙"
6. Write a high-reply `pinned_comment` in Hinglish that sparks a personal confession or memory (e.g. initials, one-word emotion, unfinished sentence) — NEVER generic like "Which word hit hardest?" or "Rate this".
7. Pick EXACTLY {min(5, int(specs['max_hashtags']))} unique focused niche `hashtags` starting with `#AVS` (NO duplicates, NO `#ReelItFeelIt`, `#ExplorePage`, `#Viral`, `#ViralShayari`, `#ReelsIndia`, or `#FYP`).
8. Write `yt_title` (<= 60 chars, emotional + searchable + `#shorts`) and `yt_description` (2 lines, keyword-rich, with @avs_alfaaz).
9. Write `carousel_slides`: EXACTLY 4 crisp 4:5 quote-card slides derived strictly from these lyrics:
   - Slide 1: cover hook (`eyebrow`: 1-2 poetic words, `text`: strongest hook, `subtext`: "Swipe slowly →")
   - Slide 2: opening lyric line (`eyebrow`: "01", `text`: line, `subtext`: "")
   - Slide 3: closing/deepest lyric line (`eyebrow`: "02", `text`: line, `subtext`: "")
   - Slide 4: share/save CTA (`eyebrow`: "SAVE & SHARE", `text`: share_trigger, `subtext`: "@avs_alfaaz")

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
  "hook": "Strongest scroll-stopping hook",
  "hook_variants": ["Hook 1", "Hook 2", "Hook 3"],
  "share_trigger": "Natural Hinglish DM-send line",
  "save_trigger": "Natural Hinglish save line",
  "lines": [
    {{"start": "0:00", "end": "0:04", "text": ""}},
    {{"start": "0:04", "end": "0:08", "text": "Exact verified lyric line"}}
  ],
  "visual_cues": [
    {{"start": "0:00", "end": "0:03", "cue": "Specific dark vector scene cue"}}
  ],
  "visual_direction": "One-line overall 9:16 visual aesthetic summary",
  "caption": "Human 2-3 line Hinglish caption with embedded share & save trigger",
  "pinned_comment": "Emotional Hinglish confession/memory prompt",
  "yt_title": "Searchable emotional title #shorts",
  "yt_description": "2-line YouTube Shorts SEO description",
  "hashtags": ["#AVS", "#UrduShayari", "#HindiShayari", "#DeepShayari", "#ShayariReels", "#Alfaaz"],
  "carousel_slides": [
    {{"eyebrow": "ALFAAZ", "text": "Cover hook", "subtext": "Swipe slowly →"}},
    {{"eyebrow": "01", "text": "First lyric line", "subtext": ""}},
    {{"eyebrow": "02", "text": "Deepest lyric line", "subtext": ""}},
    {{"eyebrow": "SAVE & SHARE", "text": "DM-send CTA", "subtext": "@avs_alfaaz"}}
  ]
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
    # Enforce clean caption (no inline hashtags) + strictly 5 unique non-spam tags
    max_tags = min(5, int(specs.get("max_hashtags", 5)))
    clean_cap, clean_tags = _clean_caption_and_hashtags(
        str(data.get("caption", "")),
        data.get("hashtags") if isinstance(data.get("hashtags"), list) else [],
        max_tags=max_tags,
        brand_tag="#AVS",
    )
    data["caption"] = clean_cap
    data["hashtags"] = clean_tags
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
