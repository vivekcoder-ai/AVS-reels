"""QA Formatter Agent: Validates and formats scripts for 1080x1920 (9:16) reels."""

from __future__ import annotations

import re
import textwrap
from typing import Any

_TIMESTAMP_RE = re.compile(r"^(\d+):([0-5]\d)$")


def _parse_seconds(ts: str) -> int | None:
    match = _TIMESTAMP_RE.match(ts.strip())
    if not match:
        return None
    return int(match.group(1)) * 60 + int(match.group(2))


def _format_seconds(total: int) -> str:
    mins, secs = divmod(max(0, total), 60)
    return f"{mins}:{secs:02d}"


def _wrap_line(text: str, max_chars: int) -> list[str]:
    clean = " ".join(text.strip().split())
    if len(clean) <= max_chars:
        return [clean]
    return textwrap.wrap(
        clean,
        width=max_chars,
        break_long_words=False,
        break_on_hyphens=False,
    )


def format_and_validate_script(
    script: dict[str, Any],
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Check 9:16 line lengths, timestamps, duration, and hashtags; apply safe auto-fixes."""
    specs = settings["reel_specs"]
    watermark = settings["brand"]["watermark"]
    max_line_chars = int(specs.get("max_line_chars", 38))
    max_hook_chars = int(specs.get("max_hook_chars", 42))
    max_lines = int(specs.get("max_lines_per_script", 10))
    max_hashtags = int(specs.get("max_hashtags", 12))
    min_dur, max_dur = specs.get("target_duration_seconds", [18, 35])

    warnings: list[str] = []
    fixes: list[str] = []

    # 1. Hook length check
    hook = " ".join(str(script.get("hook", "")).strip().split())
    if not hook:
        warnings.append("Hook is empty.")
    elif len(hook) > max_hook_chars:
        warnings.append(
            f"Hook is {len(hook)} chars (recommended <= {max_hook_chars} for 9:16 safe zone)."
        )

    # 2. Line length wrapping + timestamp continuity
    raw_lines = script.get("lines", [])
    formatted_lines: list[dict[str, str]] = []
    estimated_duration = 0

    for idx, entry in enumerate(raw_lines):
        raw_text = str(entry.get("text", "")).strip()
        start_str = str(entry.get("start", "")).strip()
        end_str = str(entry.get("end", "")).strip()

        start_sec = _parse_seconds(start_str)
        end_sec = _parse_seconds(end_str)
        if start_sec is None or end_sec is None or end_sec <= start_sec:
            fallback_start = estimated_duration
            fallback_end = fallback_start + 4
            fixes.append(
                f"Line {idx + 1} timestamp '{start_str}-{end_str}' normalized to "
                f"{_format_seconds(fallback_start)}-{_format_seconds(fallback_end)}."
            )
            start_sec, end_sec = fallback_start, fallback_end
        estimated_duration = max(estimated_duration, end_sec)

        wrapped_parts = _wrap_line(raw_text, max_line_chars)
        if len(wrapped_parts) > 1:
            fixes.append(
                f"Line {idx + 1} wrapped into {len(wrapped_parts)} lines (<= {max_line_chars} chars each)."
            )

        formatted_lines.append(
            {
                "start": _format_seconds(start_sec),
                "end": _format_seconds(end_sec),
                "text": "\n".join(wrapped_parts),
                "char_count": str(max(len(p) for p in wrapped_parts)),
            }
        )

    # 3. Line count & duration checks
    if len(formatted_lines) > max_lines:
        warnings.append(f"Script has {len(formatted_lines)} beats (recommended <= {max_lines}).")

    if estimated_duration < min_dur or estimated_duration > max_dur:
        warnings.append(
            f"Estimated duration {estimated_duration}s is outside target {min_dur}-{max_dur}s."
        )

    # 4. Watermark presence
    if watermark.lower() not in " ".join(l["text"] for l in formatted_lines).lower():
        fixes.append(f"Appended brand watermark tag '{watermark}' metadata.")

    # 5. Hashtags normalization
    raw_tags = script.get("hashtags", [])
    seen: set[str] = set()
    clean_tags: list[str] = []
    for tag in raw_tags:
        t = str(tag).strip().replace(" ", "")
        if not t:
            continue
        if not t.startswith("#"):
            t = f"#{t}"
        key = t.lower()
        if key not in seen:
            seen.add(key)
            clean_tags.append(t)

    if "#avs" not in seen:
        clean_tags.insert(0, "#AVS")
        fixes.append("Prepended missing #AVS brand hashtag.")

    if len(clean_tags) > max_hashtags:
        clean_tags = clean_tags[:max_hashtags]
        fixes.append(f"Trimmed hashtags to {max_hashtags}.")

    # Build ready-to-read script block
    script_lines_display = "\n".join(
        f"[{l['start']} - {l['end']}] {l['text'].replace(chr(10), ' / ')}"
        for l in formatted_lines
    )

    qa_status = "PASS" if not warnings else "REVIEW"
    result = dict(script)
    result.update(
        {
            "hook": hook,
            "watermark": watermark,
            "lines": formatted_lines,
            "hashtags": clean_tags,
            "estimated_duration_sec": estimated_duration or int(script.get("target_duration_sec", 24)),
            "formatted_script": script_lines_display,
            "qa_report": {
                "status": qa_status,
                "passed": qa_status == "PASS",
                "resolution": specs.get("resolution", "1080x1920"),
                "max_line_chars": max_line_chars,
                "warnings": warnings,
                "fixes_applied": fixes,
            },
        }
    )
    return result


def format_all_scripts(
    scripts: list[dict[str, Any]],
    settings: dict[str, Any],
) -> list[dict[str, Any]]:
    """Run QA formatter across all generated scripts."""
    return [format_and_validate_script(s, settings) for s in scripts]
