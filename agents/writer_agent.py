"""Writer Agent: Turns reel concepts into timestamped 9:16 Hindi/Urdu scripts."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from google import genai
from google.genai import types


def _extract_json(text: str) -> Any:
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    return json.loads(cleaned)


def _sample_scripts(concepts: list[dict[str, Any]], watermark: str) -> list[dict[str, Any]]:
    """Offline sample scripts aligned with the mock concepts."""
    templates = [
        {
            "hook": "Kuch log sirf yaad nahi rehte...",
            "lines": [
                {"start": "0:00", "end": "0:03", "text": "Kuch log sirf yaad nahi rehte..."},
                {"start": "0:03", "end": "0:08", "text": "Woh khamoshi ka libaas ban jaate hain"},
                {"start": "0:08", "end": "0:13", "text": "Hum kehna chahte hain sab kuch"},
                {"start": "0:13", "end": "0:18", "text": "Par lafz raat mein hi beh jaate hain"},
                {"start": "0:18", "end": "0:24", "text": f"— {watermark}"},
            ],
            "caption": "Kuch baatein sirf raat aur khamoshi samajhti hai. Save this if it hit home.",
            "hashtags": ["#AVS", "#HindiShayari", "#UrduShayari", "#LateNightThoughts", "#Khamoshi", "#ShayariReels", "#EmotionalPoetry"],
        },
        {
            "hook": "Jo tere naam se mehfil sajaye...",
            "lines": [
                {"start": "0:00", "end": "0:04", "text": "Jo tere naam se mehfil sajaye"},
                {"start": "0:04", "end": "0:10", "text": "Usey phir daulat ki talaash kahan"},
                {"start": "0:10", "end": "0:16", "text": "Ek dafaa ishq-e-haqeeqi chakh le"},
                {"start": "0:16", "end": "0:22", "text": "Phir duniya ki parwah kahan"},
                {"start": "0:22", "end": "0:28", "text": f"Dil se likha — {watermark}"},
            ],
            "caption": "Jab ishq rooh tak utar jaaye, shor khud tham jaata hai. Tag someone who loves qawwali vibes.",
            "hashtags": ["#AVS", "#Qawwali", "#SufiVibes", "#UrduPoetry", "#Ishq", "#QawwaliReels", "#SoulfulMusic"],
        },
        {
            "hook": "Ek cup chai, aur shaam ka sukoon...",
            "lines": [
                {"start": "0:00", "end": "0:03", "text": "Ek cup chai, aur shaam ka sukoon"},
                {"start": "0:03", "end": "0:08", "text": "Tera zikr phir hawa mein ghul gaya"},
                {"start": "0:08", "end": "0:13", "text": "Socha tha bhool jaayenge aahista"},
                {"start": "0:13", "end": "0:18", "text": "Par har pyaala tera naam le gaya"},
                {"start": "0:18", "end": "0:22", "text": f"— {watermark}"},
            ],
            "caption": "Shaam ki chai aur ek adhoori yaad. Double tap if you relate.",
            "hashtags": ["#AVS", "#ChaiAurShayari", "#RomanticShayari", "#HindustaniPoetry", "#GoldenHour", "#ReelsIndia", "#UrduShayari"],
        },
    ]

    scripts: list[dict[str, Any]] = []
    for idx, concept in enumerate(concepts):
        tpl = templates[idx % len(templates)]
        scripts.append(
            {
                "script_id": f"avs_{idx + 1:02d}",
                "concept_id": concept.get("concept_id", f"c{idx + 1}"),
                "title": concept.get("title", f"AVS Reel {idx + 1}"),
                "format": concept.get("format", "shayari"),
                "mood": concept.get("mood", ["poetic"]),
                "tempo": concept.get("tempo", "slow"),
                "language": concept.get("language", "Hindustani"),
                "target_duration_sec": int(concept.get("target_duration_sec", 24)),
                "visual_direction": concept.get("visual_direction", ""),
                "watermark": watermark,
                "hook": tpl["hook"],
                "lines": tpl["lines"],
                "caption": tpl["caption"],
                "hashtags": tpl["hashtags"],
            }
        )
    return scripts


def write_scripts(
    concepts: list[dict[str, Any]],
    settings: dict[str, Any],
    api_key: str | None = None,
    mock: bool = False,
) -> list[dict[str, Any]]:
    """Expand concepts into complete timestamped 9:16 reel scripts via Gemini API."""
    brand = settings["brand"]
    watermark = brand["watermark"]
    if mock:
        return _sample_scripts(concepts, watermark)

    key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise ValueError("Missing GEMINI_API_KEY. Set it in config/.env or GitHub Secrets.")

    specs = settings["reel_specs"]
    model_name = os.getenv("GEMINI_MODEL", settings["gemini"].get("model", "gemini-3.5-flash-lite"))
    temperature = float(settings["gemini"].get("temperature", 0.9))

    prompt = f"""You are the lead poet and scriptwriter for "{brand['name']}" (watermark: "{watermark}"), creating {specs['resolution']} ({specs['aspect_ratio']}) vertical reels in Hindi/Urdu shayari and qawwali.

Turn the following {len(concepts)} concepts into original, emotionally resonant, camera-ready reel scripts:
{json.dumps(concepts, ensure_ascii=False, indent=2)}

Strict formatting rules:
- Write in clean, natural Romanized Hindi/Urdu so text renders crisp on vertical video.
- Every line must be concise (target <= {specs['max_line_chars']} characters) for effortless 1080x1920 reading.
- The hook line (0:00–0:03) must stop the scroll immediately (<= {specs['max_hook_chars']} characters).
- Include 4 to {specs['max_lines_per_script']} timestamped lines covering 0:00 up to each concept's target_duration_sec.
- End each script with a subtle signature line referencing "{watermark}".
- Write a short, engaging Instagram/YouTube caption (1-2 sentences, Hindustani/English blend) and up to {specs['max_hashtags']} relevant hashtags including #AVS.

Return ONLY a valid JSON array of objects using this exact schema:
[
  {{
    "script_id": "avs_01",
    "concept_id": "c1",
    "title": "Concept title",
    "format": "shayari" | "qawwali",
    "mood": ["tag1", "tag2"],
    "tempo": "slow" | "medium" | "fast",
    "language": "Hindi" | "Urdu" | "Hindustani" | "Hindi/Urdu",
    "target_duration_sec": 24,
    "visual_direction": "Brief visual note",
    "watermark": "{watermark}",
    "hook": "Opening hook line",
    "lines": [
      {{"start": "0:00", "end": "0:03", "text": "..."}},
      {{"start": "0:03", "end": "0:08", "text": "..."}}
    ],
    "caption": "Short reel caption",
    "hashtags": ["#AVS", "#UrduShayari"]
  }}
]"""

    client = genai.Client(api_key=key)
    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=temperature,
            response_mime_type="application/json",
        ),
    )

    data = _extract_json(response.text)
    if not isinstance(data, list) or not data:
        raise ValueError("Writer agent did not receive a valid JSON list from Gemini.")

    return data
