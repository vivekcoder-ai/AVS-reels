"""Research Agent: Discovers fresh trending Hindi/Urdu shayari & qawwali reel topics.

Uses Gemini API with Google Search Grounding (`google_search` tool) and falls back
gracefully to standard Gemini generation if grounding fails or hits quota/rate limits.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any

from google import genai
from google.genai import types


def _extract_json(text: str) -> Any:
    """Extract a JSON array/object from a model response, handling fences or extra prose."""
    cleaned = (text or "").strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Grounded responses occasionally include prose around the JSON array.
        start = cleaned.find("[")
        end = cleaned.rfind("]")
        if start != -1 and end != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise


def _normalize_topic(item: dict[str, Any], idx: int, source: str) -> dict[str, Any]:
    """Ensure every topic exposes both the new grounded fields and writer-compatible keys."""
    topic = str(item.get("topic") or item.get("title") or f"AVS Topic {idx + 1}").strip()
    hook_idea = str(item.get("hook_idea") or item.get("hook_angle") or "").strip()
    mood_val = item.get("mood", ["poetic"])
    if isinstance(mood_val, str):
        mood_list = [m.strip() for m in mood_val.split(",") if m.strip()]
    else:
        mood_list = [str(m).strip() for m in mood_val if str(m).strip()]

    return {
        "concept_id": str(item.get("concept_id") or f"c{idx + 1}"),
        "topic": topic,
        "title": str(item.get("title") or topic),
        "format": str(item.get("format") or "shayari").lower(),
        "mood": mood_list or ["poetic"],
        "tempo": str(item.get("tempo") or "slow").lower(),
        "language": str(item.get("language") or "Hindustani"),
        "target_duration_sec": int(item.get("target_duration_sec") or 24),
        "hook_idea": hook_idea,
        "hook_angle": hook_idea,
        "why_trending": str(item.get("why_trending") or "Relatable evergreen emotional appeal").strip(),
        "visual_direction": str(
            item.get("visual_direction") or "Minimal dark aesthetic, warm bokeh, crisp centered captions"
        ).strip(),
        "research_source": source,
    }


def _sample_concepts(count: int, theme_override: str = "") -> list[dict[str, Any]]:
    """Offline fallback concepts used when running with --mock / DRY_RUN without a key."""
    base_theme = f" ({theme_override})" if theme_override else ""
    samples = [
        {
            "concept_id": "c1",
            "topic": f"Khamoshi Ki Dastak{base_theme}",
            "title": f"Khamoshi Ki Dastak{base_theme}",
            "format": "shayari",
            "mood": ["melancholic", "late-night", "reflective"],
            "tempo": "slow",
            "language": "Hindi/Urdu",
            "target_duration_sec": 24,
            "hook_idea": "What silence actually says after a goodbye",
            "why_trending": "Late-night soft poetry reels consistently drive saves and shares.",
            "visual_direction": "Rain-streaked window, warm amber streetlamp bokeh, slow zoom",
            "research_source": "mock",
        },
        {
            "concept_id": "c2",
            "topic": f"Ishq-e-Sufi Qawwali Drop{base_theme}",
            "title": f"Ishq-e-Sufi Qawwali Drop{base_theme}",
            "format": "qawwali",
            "mood": ["devotional", "qawwali", "intense"],
            "tempo": "medium",
            "language": "Urdu",
            "target_duration_sec": 28,
            "hook_idea": "A bold devotional line right before the tabla drops",
            "why_trending": "Sufi/qawwali beat-drop edits remain high-retention on 9:16 feeds.",
            "visual_direction": "Dargah arches silhouette, warm golden dust motes, subtle grain",
            "research_source": "mock",
        },
        {
            "concept_id": "c3",
            "topic": f"Chai Aur Adhoori Baatein{base_theme}",
            "title": f"Chai Aur Adhoori Baatein{base_theme}",
            "format": "shayari",
            "mood": ["romantic", "nostalgic", "warm"],
            "tempo": "slow",
            "language": "Hindustani",
            "target_duration_sec": 22,
            "hook_idea": "Turning an ordinary evening tea into a lingering memory",
            "why_trending": "Relatable winter/evening chai nostalgia pairs well with short couplets.",
            "visual_direction": "Golden hour rooftop shadow, steaming cup close-up, minimal typography",
            "research_source": "mock",
        },
    ]
    return samples[:count]


def _build_prompt(
    brand: dict[str, Any],
    count: int,
    min_dur: int,
    max_dur: int,
    today_utc: str,
    theme_override: str,
    grounded: bool,
) -> str:
    theme_clause = (
        f"Prioritize this creative theme: {theme_override}."
        if theme_override
        else "Cover 3 distinct emotional moods (e.g., melancholic/late-night, Sufi/qawwali devotional, romantic or self-respect)."
    )
    search_instruction = (
        "Use Google Search to check what Hindi/Urdu shayari themes, qawwali moods, poetic aesthetics, "
        "seasonal vibes, and 9:16 reel hook styles are currently resonating on Instagram Reels and YouTube Shorts."
        if grounded
        else "Draw on current seasonal and evergreen high-retention Hindi/Urdu shayari & qawwali reel trends."
    )

    return f"""You are the creative director for "{brand['name']}" (watermark: "{brand['watermark']}"), a 9:16 vertical reel brand specializing in {brand['niche']}.
Today's date: {today_utc}.

{search_instruction}
Generate exactly {count} fresh, scroll-stopping reel topic ideas.
{theme_clause}

Rules:
- Mix Hindi/Urdu shayari and qawwali moods naturally (Romanized Hindustani / Urdu-Hindi works best on screen).
- Avoid clichés and overused generic quotes.
- Target durations between {min_dur} and {max_dur} seconds.
- Include mood tags chosen from or close to: devotional, intense, qawwali, nostalgic, melancholic, heartbreak, late-night, soft, reflective, romantic, warm, hopeful, poetic, calm, passionate, bold, energetic, attitude, philosophical, silent, healing, self-respect.

Return ONLY a valid JSON array of {count} objects with this exact schema (no markdown explanation outside the JSON):
[
  {{
    "concept_id": "c1",
    "topic": "Short evocative topic title",
    "format": "shayari",
    "mood": ["tag1", "tag2", "tag3"],
    "tempo": "slow",
    "language": "Hindi/Urdu",
    "target_duration_sec": 24,
    "hook_idea": "Specific 0-3s scroll-stopping hook line or angle for 9:16 reels",
    "why_trending": "Brief reason this theme/mood resonates right now",
    "visual_direction": "Brief 9:16 visual aesthetic note"
  }}
]"""


def generate_concepts(
    settings: dict[str, Any],
    api_key: str | None = None,
    theme_override: str = "",
    mock: bool = False,
) -> list[dict[str, Any]]:
    """Generate `scripts_per_run` reel topic ideas using Google Search Grounding + fallback."""
    count = int(settings["reel_specs"].get("scripts_per_run", 3))
    if mock:
        return _sample_concepts(count, theme_override)

    key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise ValueError("Missing GEMINI_API_KEY. Set it in config/.env or GitHub Secrets.")

    model_name = os.getenv("GEMINI_MODEL", settings["gemini"].get("model", "gemini-3.5-flash-lite"))
    temperature = float(settings["gemini"].get("temperature", 0.9))
    brand = settings["brand"]
    min_dur, max_dur = settings["reel_specs"].get("target_duration_seconds", [18, 35])
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    client = genai.Client(api_key=key)

    # Primary attempt: Google Search Grounding enabled
    try:
        grounded_prompt = _build_prompt(
            brand, count, min_dur, max_dur, today_utc, theme_override, grounded=True
        )
        response = client.models.generate_content(
            model=model_name,
            contents=grounded_prompt,
            config=types.GenerateContentConfig(
                temperature=temperature,
                tools=[types.Tool(google_search=types.GoogleSearch())],
            ),
        )
        data = _extract_json(response.text)
        if not isinstance(data, list) or not data:
            raise ValueError("Grounded response did not contain a valid JSON list.")
        return [_normalize_topic(item, i, "google_search") for i, item in enumerate(data[:count])]
    except Exception as exc:
        print(
            f"[AVS][Research] Google Search grounding unavailable ({type(exc).__name__}: {exc}). "
            "Falling back to standard Gemini generation."
        )

    # Graceful fallback: Standard Gemini JSON generation without search tool
    fallback_prompt = _build_prompt(
        brand, count, min_dur, max_dur, today_utc, theme_override, grounded=False
    )
    response = client.models.generate_content(
        model=model_name,
        contents=fallback_prompt,
        config=types.GenerateContentConfig(
            temperature=temperature,
            response_mime_type="application/json",
        ),
    )
    data = _extract_json(response.text)
    if not isinstance(data, list) or not data:
        raise ValueError("Research agent fallback did not receive a valid JSON list from Gemini.")

    return [_normalize_topic(item, i, "gemini_fallback") for i, item in enumerate(data[:count])]
