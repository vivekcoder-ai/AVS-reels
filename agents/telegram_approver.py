"""Telegram Approver Agent: Sends scripts + audio matches with Approve/Reject buttons."""

from __future__ import annotations

import html
import os
from typing import Any

import requests


TELEGRAM_API_BASE = "https://api.telegram.org/bot{token}/{method}"
TELEGRAM_MSG_LIMIT = 4096


def _esc(value: Any) -> str:
    return html.escape(str(value or ""))


def build_telegram_message(script: dict[str, Any], index: int, total: int, batch_id: str) -> str:
    """Build a crisp, HTML-escaped Telegram message for a single reel draft."""
    qa = script.get("qa_report", {})
    audio = script.get("matched_audio", {})
    qa_badge = "✅ PASS" if qa.get("passed") else "⚠️ REVIEW"
    audio_status = "📂 file found" if audio.get("file_exists") else "⏳ audio file not added yet"
    hashtags = " ".join(script.get("hashtags", []))

    warnings_block = ""
    if qa.get("warnings"):
        warns = "\n".join(f"• {_esc(w)}" for w in qa["warnings"])
        warnings_block = f"\n<b>QA Notes:</b>\n{warns}\n"

    msg = (
        f"🎬 <b>AVS Daily Reel {index}/{total}</b>  |  <code>{_esc(batch_id)}</code>\n"
        f"<b>{_esc(script.get('title'))}</b> ({_esc(script.get('format', 'shayari')).upper()})\n"
        f"Watermark: <code>{_esc(script.get('watermark', 'A V S'))}</code>  |  "
        f"Duration: ~{_esc(script.get('estimated_duration_sec'))}s  |  QA: {qa_badge}\n\n"
        f"🪝 <b>Hook:</b> {_esc(script.get('hook'))}\n\n"
        f"📜 <b>9:16 Script:</b>\n"
        f"<pre>{_esc(script.get('formatted_script'))}</pre>\n\n"
        f"🎵 <b>Matched Audio:</b> {_esc(audio.get('title'))}\n"
        f"File: <code>{_esc(audio.get('filename'))}</code> ({_esc(audio.get('duration'))}s, {_esc(audio.get('tempo'))}) — {audio_status}\n"
        f"Why: {_esc(', '.join(audio.get('match_reasons', [])))}\n\n"
        f"🎨 <b>Visual Note:</b> {_esc(script.get('visual_direction'))}\n\n"
        f"💬 <b>Caption:</b>\n{_esc(script.get('caption'))}\n\n"
        f"{_esc(hashtags)}"
        f"{warnings_block}"
    )

    if len(msg) > TELEGRAM_MSG_LIMIT:
        msg = msg[: TELEGRAM_MSG_LIMIT - 20] + "\n…(truncated)"
    return msg


def _build_inline_keyboard(batch_id: str, script_id: str) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {
                    "text": "✅ Approve",
                    "callback_data": f"avs:approve:{batch_id}:{script_id}",
                },
                {
                    "text": "❌ Reject",
                    "callback_data": f"avs:reject:{batch_id}:{script_id}",
                },
            ]
        ]
    }


def send_scripts_for_approval(
    scripts: list[dict[str, Any]],
    batch_id: str,
    settings: dict[str, Any],
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Send each script with Approve/Reject inline buttons to Telegram."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    tg_settings = settings.get("telegram", {})

    results: list[dict[str, Any]] = []
    total = len(scripts)

    if dry_run:
        for idx, script in enumerate(scripts, start=1):
            results.append(
                {
                    "script_id": script.get("script_id"),
                    "status": "dry_run",
                    "message_length": len(build_telegram_message(script, idx, total, batch_id)),
                }
            )
        return results

    if not token or not chat_id:
        raise ValueError(
            "Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID. Set them in config/.env or GitHub Secrets."
        )

    url = TELEGRAM_API_BASE.format(token=token, method="sendMessage")
    for idx, script in enumerate(scripts, start=1):
        script_id = str(script.get("script_id", f"avs_{idx:02d}"))
        payload = {
            "chat_id": chat_id,
            "text": build_telegram_message(script, idx, total, batch_id),
            "parse_mode": tg_settings.get("parse_mode", "HTML"),
            "disable_web_page_preview": bool(tg_settings.get("disable_web_page_preview", True)),
            "reply_markup": _build_inline_keyboard(batch_id, script_id),
        }
        resp = requests.post(url, json=payload, timeout=20)
        resp.raise_for_status()
        body = resp.json()
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API error for {script_id}: {body}")

        results.append(
            {
                "script_id": script_id,
                "status": "sent",
                "message_id": body["result"]["message_id"],
            }
        )

    return results


def poll_approval_updates(offset: int | None = None, timeout: int = 5) -> list[dict[str, Any]]:
    """Optional helper: fetch Approve/Reject button taps via Telegram getUpdates."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN.")

    url = TELEGRAM_API_BASE.format(token=token, method="getUpdates")
    params: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["callback_query"]}
    if offset is not None:
        params["offset"] = offset

    resp = requests.get(url, params=params, timeout=timeout + 10)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("ok"):
        return []

    decisions: list[dict[str, Any]] = []
    answer_url = TELEGRAM_API_BASE.format(token=token, method="answerCallbackQuery")

    for update in data.get("result", []):
        cq = update.get("callback_query")
        if not cq:
            continue
        raw_data = str(cq.get("data", ""))
        parts = raw_data.split(":")
        if len(parts) == 4 and parts[0] == "avs":
            action, batch_id, script_id = parts[1], parts[2], parts[3]
            decisions.append(
                {
                    "update_id": update["update_id"],
                    "action": action,
                    "batch_id": batch_id,
                    "script_id": script_id,
                    "from_user": cq.get("from", {}).get("username", ""),
                }
            )
            requests.post(
                answer_url,
                json={
                    "callback_query_id": cq["id"],
                    "text": f"Marked {script_id} as {action.upper()}",
                },
                timeout=10,
            )

    return decisions
