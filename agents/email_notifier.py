"""Email Notifier Agent: Sends daily AVS formatted scripts + audio matches via Gmail SMTP."""

from __future__ import annotations

import html
import os
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any


SMTP_HOST = "smtp.gmail.com"
SMTP_PORT_SSL = 465


def _esc(value: Any) -> str:
    return html.escape(str(value or ""))


def build_email_html(
    scripts: list[dict[str, Any]],
    batch_id: str,
    settings: dict[str, Any],
) -> str:
    """Render a clean, mobile-friendly HTML digest of the 3 daily AVS reel scripts."""
    brand = settings.get("brand", {})
    brand_name = _esc(brand.get("name", "AVS"))
    watermark = _esc(brand.get("watermark", "A V S"))

    cards: list[str] = []
    for idx, s in enumerate(scripts, start=1):
        qa = s.get("qa_report", {})
        audio = s.get("matched_audio", {})
        qa_passed = bool(qa.get("passed"))
        qa_badge_bg = "#16a34a" if qa_passed else "#d97706"
        qa_label = _esc(qa.get("status", "PASS"))
        mood_str = _esc(", ".join(s.get("mood", [])))
        hashtags = _esc(" ".join(s.get("hashtags", [])))
        audio_status = "file found in audio_bank/" if audio.get("file_exists") else "audio file not added yet"
        reasons = _esc(", ".join(audio.get("match_reasons", [])))

        warnings_html = ""
        if qa.get("warnings"):
            items = "".join(f"<li>{_esc(w)}</li>" for w in qa["warnings"])
            warnings_html = (
                f'<div style="margin-top:10px;padding:8px 12px;background:#fef3c7;border-radius:6px;'
                f'font-size:12px;color:#92400e;"><strong>QA Notes:</strong><ul style="margin:4px 0 0 16px;">{items}</ul></div>'
            )

        visual_cues_html = ""
        if s.get("visual_cues"):
            cue_items = "".join(
                f"<li style=\"margin-bottom:3px;\"><code>[{_esc(c.get('start'))} - {_esc(c.get('end'))}]</code> {_esc(c.get('cue'))}</li>"
                for c in s["visual_cues"]
            )
            visual_cues_html = (
                f'<div style="margin-bottom:12px;padding:10px 12px;background:#eef2ff;border-radius:8px;font-size:13px;color:#1e1b4b;">'
                f'<strong>&#127916; Scene-by-Scene Visual Cues:</strong><ul style="margin:6px 0 0 18px;padding:0;">{cue_items}</ul></div>'
            )

        pinned_html = ""
        if s.get("pinned_comment"):
            pinned_html = (
                f'<p style="margin:0 0 8px;font-size:13px;color:#374151;">'
                f'<strong>Pinned Comment Hook:</strong> {_esc(s.get("pinned_comment"))}</p>'
            )

        cards.append(
            f"""
            <div style="background:#ffffff;border:1px solid #e5e7eb;border-radius:12px;padding:18px;margin-bottom:18px;">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
                <h2 style="margin:0;font-size:18px;color:#111827;">{idx}. {_esc(s.get('title'))}</h2>
                <span style="display:inline-block;padding:3px 9px;border-radius:999px;font-size:11px;
                  font-weight:600;color:#ffffff;background:{qa_badge_bg};">QA: {qa_label}</span>
              </div>
              <p style="margin:0 0 12px;font-size:13px;color:#6b7280;">
                Format: <strong>{_esc(str(s.get('format', 'shayari')).upper())}</strong> &bull;
                Mood: {mood_str} &bull;
                Duration: ~{_esc(s.get('estimated_duration_sec'))}s &bull;
                Watermark: <code>{watermark}</code>
              </p>

              <div style="padding:10px 12px;background:#f9fafb;border-left:3px solid #7c3aed;border-radius:4px;margin-bottom:12px;">
                <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.04em;color:#6b7280;margin-bottom:3px;">Hook (0:00–0:03)</div>
                <div style="font-size:14px;font-weight:600;color:#1f2937;">{_esc(s.get('hook'))}</div>
              </div>

              <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.04em;color:#6b7280;margin-bottom:4px;">Formatted 9:16 Script</div>
              <pre style="margin:0 0 12px;padding:12px;background:#111827;color:#f9fafb;border-radius:8px;
                font-family:Consolas,'Courier New',monospace;font-size:13px;line-height:1.5;white-space:pre-wrap;">{_esc(s.get('formatted_script'))}</pre>

              <div style="padding:10px 12px;background:#f3f4f6;border-radius:8px;margin-bottom:12px;font-size:13px;color:#1f2937;">
                <strong>&#127925; Matched Audio:</strong> {_esc(audio.get('title'))}<br>
                File: <code>{_esc(audio.get('filename'))}</code> ({_esc(audio.get('duration'))}s, {_esc(audio.get('tempo'))}) &mdash; <em>{_esc(audio_status)}</em><br>
                Score: <strong>{_esc(audio.get('match_score'))}</strong> &bull; {reasons}
              </div>

              {visual_cues_html}
              <p style="margin:0 0 8px;font-size:13px;color:#374151;"><strong>Visual Direction:</strong> {_esc(s.get('visual_direction'))}</p>
              <p style="margin:0 0 8px;font-size:13px;color:#374151;"><strong>Caption:</strong> {_esc(s.get('caption'))}</p>
              {pinned_html}
              <p style="margin:0;font-size:12px;color:#4f46e5;">{hashtags}</p>
              {warnings_html}
            </div>
            """
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
  <div style="max-width:640px;margin:0 auto;padding:24px 16px;">
    <div style="background:#111827;color:#ffffff;border-radius:12px;padding:18px 20px;margin-bottom:18px;">
      <h1 style="margin:0;font-size:20px;">{brand_name} Daily Reel Batch</h1>
      <p style="margin:6px 0 0;font-size:13px;color:#d1d5db;">
        Batch <code>{_esc(batch_id)}</code> &bull; Watermark: <code>{watermark}</code> &bull; {len(scripts)} scripts ready for review
      </p>
    </div>
    {''.join(cards)}
    <p style="text-align:center;font-size:12px;color:#9ca3af;margin:12px 0 0;">
      Sent by AVS Reels Automation Pipeline &bull; Backups saved to <code>output/daily_preview.md</code> &amp; <code>output/daily_preview.json</code>
    </p>
  </div>
</body>
</html>"""


def build_email_plain(scripts: list[dict[str, Any]], batch_id: str) -> str:
    """Plain-text fallback body for email clients that do not render HTML."""
    lines = [f"AVS Daily Reel Batch — {batch_id}", "=" * 48, ""]
    for idx, s in enumerate(scripts, start=1):
        audio = s.get("matched_audio", {})
        qa = s.get("qa_report", {})
        lines.extend(
            [
                f"{idx}. {s.get('title')} ({s.get('format')}) | QA: {qa.get('status')}",
                f"Hook: {s.get('hook')}",
                s.get("formatted_script", ""),
                f"Audio: {audio.get('title')} ({audio.get('filename')}, {audio.get('duration')}s)",
                f"Caption: {s.get('caption')}",
                " ".join(s.get("hashtags", [])),
                "-" * 48,
                "",
            ]
        )
    return "\n".join(lines)


def send_daily_email(
    scripts: list[dict[str, Any]],
    batch_id: str,
    settings: dict[str, Any],
    dry_run: bool = False,
) -> dict[str, Any]:
    """Send the formatted HTML digest of daily reel scripts via Gmail SMTP."""
    sender = os.getenv("EMAIL_SENDER", "").strip()
    app_password = os.getenv("EMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    receiver = os.getenv("EMAIL_RECEIVER", "").strip()

    if dry_run:
        return {"status": "dry_run", "receiver": receiver or "unset", "script_count": len(scripts)}

    if not sender or not app_password or not receiver:
        raise ValueError(
            "Missing EMAIL_SENDER, EMAIL_APP_PASSWORD, or EMAIL_RECEIVER. "
            "Set them in config/.env or GitHub Secrets."
        )

    brand_name = settings.get("brand", {}).get("name", "AVS")
    subject = f"[{brand_name}] Daily Reel Batch — {batch_id} ({len(scripts)} scripts)"

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = receiver
    msg.attach(MIMEText(build_email_plain(scripts, batch_id), "plain", "utf-8"))
    msg.attach(MIMEText(build_email_html(scripts, batch_id, settings), "html", "utf-8"))

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT_SSL, context=context, timeout=25) as server:
        server.login(sender, app_password)
        server.sendmail(sender, [receiver], msg.as_string())

    return {
        "status": "sent",
        "sender": sender,
        "receiver": receiver,
        "subject": subject,
        "script_count": len(scripts),
    }
