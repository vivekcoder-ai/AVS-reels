"""AVS Master Health Supervisor Agent — Watches the whole pipeline & sends Email alerts on real issues.

Checks:
1. Ready queue buffer (`audio_bank/` + `scenes/` minus `processed_audio.json`)
2. Required API env flags (`GEMINI_API_KEY`, `GROQ_API_KEY`, `YOUTUBE_API_KEY`, `AVS_AUDIO_API_*`)
3. Static audit on queued `scenes/*.html` (zero CDNs, no forbidden APIs, hooks present, balanced braces)
4. GitHub Actions YAML integrity (`avs_reel.yml`, `daily_trends.yml` — exists & 0 tabs)
5. Hashtag & learnings guard (`max_hashtags <= 5`, `memory/learnings.md` intact)
6. Trending swipe-file pool (`research/swipe-file.csv` unused count)
7. Python syntax audit (`main.py` + `agents/*.py`)
8. Email alert readiness (`ENABLE_EMAIL`, `EMAIL_SENDER`, `EMAIL_APP_PASSWORD`, `EMAIL_RECEIVER`)

Saves latest report to `dashboard/health_state.json`.
Note: Uses Gmail SMTP (already configured & reliable) for alerts; Instagram DM bots are blocked by Meta.

Usage:
    python -m agents.health_agent                  # Run deep audit & update dashboard/health_state.json
    python -m agents.health_agent --notify         # Email alert ONLY if an ERROR is found (6h cooldown)
    python -m agents.health_agent --notify-warn    # Email alert on WARN or ERROR (6h cooldown)
    python -m agents.health_agent --test-email     # Send one immediate test email to verify Gmail alerts
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import os
import py_compile
import re
import smtplib
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
STATE_PATH = BASE_DIR / "dashboard" / "health_state.json"
AUDIO_DIR = BASE_DIR / "audio_bank"
SCENES_DIR = BASE_DIR / "scenes"
AUDIO_EXTS = {".mp3", ".wav", ".m4a"}
ALERT_COOLDOWN_HOURS = 6


def _load_env() -> None:
    for candidate in (BASE_DIR / "config" / ".env", BASE_DIR / ".env"):
        if candidate.exists():
            load_dotenv(candidate, override=False)
            break


def _has_env(name: str) -> bool:
    v = os.getenv(name, "").strip().strip('"').strip("'")
    return bool(v) and not v.lower().startswith("your_")


def _audit_scene_file(path: Path) -> tuple[bool, str]:
    txt = path.read_text(encoding="utf-8", errors="replace")
    if re.search(r"https?://", txt):
        return False, "external URL/CDN found"
    for bad in ("Math.random", "requestAnimationFrame", "setTimeout", "setInterval"):
        if bad in txt:
            return False, f"forbidden API `{bad}`"
    for hook in ("window.renderFrame", "window.getDuration"):
        if hook not in txt:
            return False, f"missing `{hook}`"
    if txt.count("<script>") != txt.count("</script>"):
        return False, "unbalanced <script> tags"
    return True, "clean"


def run_health_check(write_state: bool = True, cloud: bool = False) -> dict[str, Any]:
    """Run all 8 project health checks and persist `dashboard/health_state.json`."""
    _load_env()
    checks: list[dict[str, str]] = []

    # 1. Queue Buffer
    tracker_path = AUDIO_DIR / "processed_audio.json"
    processed: set[str] = set()
    if tracker_path.exists():
        try:
            processed = set((json.loads(tracker_path.read_text(encoding="utf-8")).get("processed") or {}).keys())
        except Exception:
            pass
    queued_ready: list[Path] = []
    if AUDIO_DIR.exists():
        for ap in sorted(AUDIO_DIR.iterdir()):
            if ap.is_file() and ap.suffix.lower() in AUDIO_EXTS and ap.name not in processed:
                hp = SCENES_DIR / f"{ap.stem}.html"
                if hp.exists():
                    queued_ready.append(hp)
    q_n = len(queued_ready)
    checks.append({
        "name": "Queue Buffer",
        "status": "ok" if q_n >= 2 else ("warn" if q_n == 1 else "error"),
        "detail": f"{q_n} ready pair(s): {', '.join(p.stem for p in queued_ready[:4]) or 'EMPTY — refill now!'}",
    })

    # 2. Required APIs (skip local-only AVS_AUDIO_API_* when running inside GitHub Actions cloud)
    api_keys = (
        ("GEMINI_API_KEY", "GROQ_API_KEY", "YOUTUBE_API_KEY")
        if cloud
        else ("GEMINI_API_KEY", "GROQ_API_KEY", "YOUTUBE_API_KEY", "AVS_AUDIO_API_URL", "AVS_AUDIO_API_KEY")
    )
    missing = [k for k in api_keys if not _has_env(k)]
    checks.append({
        "name": "Core API Keys",
        "status": "ok" if not missing else "error",
        "detail": f"All {len(api_keys)} APIs configured (values hidden)" if not missing else f"Missing: {', '.join(missing)}",
    })

    # 3. Static Audit on Queued Scenes
    bad_scenes: list[str] = []
    for hp in queued_ready:
        ok, reason = _audit_scene_file(hp)
        if not ok:
            bad_scenes.append(f"{hp.name}: {reason}")
    checks.append({
        "name": "Queued Scenes Audit",
        "status": "ok" if not bad_scenes else "error",
        "detail": f"{len(queued_ready)}/{len(queued_ready)} passed static rules" if not bad_scenes else "; ".join(bad_scenes[:2]),
    })

    # 4. Workflow YAML Integrity
    wf_issues: list[str] = []
    for wf in ("avs_reel.yml", "avs_reel_morning.yml", "daily_trends.yml"):
        p = BASE_DIR / ".github" / "workflows" / wf
        if not p.exists():
            wf_issues.append(f"{wf} missing")
            continue
        tabs = sum(1 for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if "\t" in ln)
        if tabs:
            wf_issues.append(f"{wf} has {tabs} tab line(s)")
    checks.append({
        "name": "GitHub Workflows",
        "status": "ok" if not wf_issues else "error",
        "detail": "avs_reel.yml, avs_reel_morning.yml & daily_trends.yml clean (0 tabs)" if not wf_issues else "; ".join(wf_issues),
    })

    # 5. Hashtag & Learnings Guard
    max_tags = 99
    try:
        cfg = json.loads((BASE_DIR / "config" / "settings.json").read_text(encoding="utf-8"))
        max_tags = int(cfg.get("reel_specs", {}).get("max_hashtags", 99))
    except Exception:
        pass
    learnings_ok = (BASE_DIR / "memory" / "learnings.md").exists() and (BASE_DIR / "memory" / "learnings.md").stat().st_size > 200
    checks.append({
        "name": "Reach & Tag Guard",
        "status": "ok" if (max_tags <= 5 and learnings_ok) else "warn",
        "detail": f"max_hashtags={max_tags} | learnings.md={'OK' if learnings_ok else 'MISSING'}",
    })

    # 6. Swipe Pool Freshness
    unused_ct = 0
    csv_path = BASE_DIR / "research" / "swipe-file.csv"
    used_path = BASE_DIR / "research" / "used_sources.json"
    if csv_path.exists():
        used_ids: set[str] = set()
        if used_path.exists():
            try:
                used_ids = set((json.loads(used_path.read_text(encoding="utf-8")).get("used") or {}).keys())
            except Exception:
                pass
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                sid = str(r.get("source_id", "")).strip()
                if sid and sid not in used_ids:
                    unused_ct += 1
    checks.append({
        "name": "Trending Swipe Pool",
        "status": "ok" if unused_ct >= 5 else ("warn" if unused_ct >= 1 else "error"),
        "detail": f"{unused_ct} unused trending Short URL(s) available",
    })

    # 7. Python Syntax Check
    py_files = [BASE_DIR / "main.py", *sorted((BASE_DIR / "agents").glob("*.py"))]
    syntax_errs: list[str] = []
    for pf in py_files:
        try:
            py_compile.compile(str(pf), doraise=True)
        except py_compile.PyCompileError as exc:
            syntax_errs.append(pf.name)
    checks.append({
        "name": "Python Syntax",
        "status": "ok" if not syntax_errs else "error",
        "detail": f"{len(py_files)}/{len(py_files)} modules compile cleanly" if not syntax_errs else f"Syntax error: {', '.join(syntax_errs)}",
    })

    # 8. Email Alert Readiness
    email_ready = _has_env("EMAIL_SENDER") and _has_env("EMAIL_APP_PASSWORD") and _has_env("EMAIL_RECEIVER")
    checks.append({
        "name": "Email Alert Channel",
        "status": "ok" if email_ready else "warn",
        "detail": "Gmail SMTP ready (alerts on issue, 6h cooldown)" if email_ready else "Set EMAIL_SENDER/APP_PASSWORD/RECEIVER",
    })

    # 9. GitHub Actions Job Status (catches ANY failing step in the current cloud run)
    job_status = os.getenv("JOB_STATUS", "").strip().lower()
    run_url = os.getenv("RUN_URL", "").strip()
    if job_status:
        is_job_ok = job_status == "success"
        detail = (
            "All workflow steps succeeded"
            if is_job_ok
            else f"Workflow ended with `{job_status.upper()}` — check logs: {run_url or 'GitHub Actions tab'}"
        )
        checks.append({
            "name": "Workflow Job Status",
            "status": "ok" if is_job_ok else "error",
            "detail": detail,
        })

    overall = (
        "error" if any(c["status"] == "error" for c in checks)
        else ("warn" if any(c["status"] == "warn" for c in checks) else "ok")
    )

    prev = {}
    if STATE_PATH.exists():
        try:
            prev = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            prev = {}

    report: dict[str, Any] = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "overall": overall,
        "checks": checks,
        "last_alert_utc": prev.get("last_alert_utc", ""),
        "alert_channel": "email",
    }

    if write_state:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    return report


def send_health_alert_email(report: dict[str, Any], force: bool = False) -> bool:
    """Send a concise HTML health alert via Gmail SMTP (respects 6h cooldown unless `force=True`)."""
    _load_env()
    sender = os.getenv("EMAIL_SENDER", "").strip()
    password = os.getenv("EMAIL_APP_PASSWORD", "").strip()
    receiver = os.getenv("EMAIL_RECEIVER", "").strip()
    if not (sender and password and receiver):
        print("[AVS][Health] Email credentials missing — skipping alert.")
        return False

    if not force:
        last_raw = str(report.get("last_alert_utc", "")).strip()
        if last_raw:
            try:
                last_dt = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
                if datetime.now(timezone.utc) - last_dt < timedelta(hours=ALERT_COOLDOWN_HOURS):
                    print("[AVS][Health] Cooldown active (<6h since last alert) — skipping duplicate email.")
                    return False
            except ValueError:
                pass

    overall = str(report.get("overall", "ok")).upper()
    rows_html = "".join(
        f"<tr><td style='padding:8px 10px;border-bottom:1px solid #222;color:#f3ede2;'>{html.escape(c['name'])}</td>"
        f"<td style='padding:8px 10px;border-bottom:1px solid #222;font-weight:700;color:"
        f"{'#3ddc97' if c['status']=='ok' else ('#f5b942' if c['status']=='warn' else '#ff6b6b')};'>"
        f"{html.escape(c['status'].upper())}</td>"
        f"<td style='padding:8px 10px;border-bottom:1px solid #222;color:#b8becb;'>{html.escape(c['detail'])}</td></tr>"
        for c in report.get("checks", [])
    )
    body_html = f"""
    <div style="background:#0b0e15;color:#f3ede2;padding:24px;border-radius:12px;font-family:'Segoe UI',Arial,sans-serif;max-width:640px;">
      <h2 style="margin:0 0 6px;color:#e2b86b;">AVS Health Watchman — {overall}</h2>
      <p style="margin:0 0 16px;color:#9aa3b2;font-size:13px;">Checked at {html.escape(report.get('checked_at_utc',''))}</p>
      <table style="width:100%;border-collapse:collapse;font-size:13px;">{rows_html}</table>
      <p style="margin:16px 0 0;color:#7e8799;font-size:12px;">Sent automatically by @avs_alfaaz Health Supervisor.</p>
    </div>"""

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[AVS Health: {overall}] @avs_alfaaz Pipeline Monitor"
    msg["From"] = sender
    msg["To"] = receiver
    msg.attach(MIMEText(f"AVS Health Watchman: {overall}", "plain", "utf-8"))
    msg.attach(MIMEText(body_html, "html", "utf-8"))

    ctx = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx, timeout=20) as srv:
        srv.login(sender, password)
        srv.sendmail(sender, [receiver], msg.as_string())

    report["last_alert_utc"] = datetime.now(timezone.utc).isoformat()
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[AVS][Health] Alert email sent to {receiver} ({overall}).")
    return True


def _post_telegram(text_html: str) -> bool:
    """Send an HTML message via Telegram Bot API without ever logging credentials."""
    _load_env()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id):
        print("[AVS][Health] Telegram credentials missing — skipping Telegram message.")
        return False

    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text_html[:4090],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status == 200:
                print("[AVS][Health] Telegram notification sent.")
                return True
    except Exception as exc:
        # Avoid printing URL/token in exception strings
        print(f"[AVS][Health] Telegram send warning: {type(exc).__name__}")
    return False


def send_health_alert_telegram(report: dict[str, Any], force: bool = False) -> bool:
    """Send a concise HTML health alert to Telegram (respects 6h cooldown unless `force=True`)."""
    if not force:
        last_raw = str(report.get("last_tg_alert_utc", "")).strip()
        if last_raw:
            try:
                last_dt = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
                if datetime.now(timezone.utc) - last_dt < timedelta(hours=ALERT_COOLDOWN_HOURS):
                    print("[AVS][Health] Telegram cooldown active (<6h) — skipping duplicate.")
                    return False
            except ValueError:
                pass

    overall = str(report.get("overall", "ok")).upper()
    icon = "🚨" if overall == "ERROR" else ("⚠️" if overall == "WARN" else "✅")
    lines = [
        f"{icon} <b>AVS Health Watchman — {html.escape(overall)}</b>",
        "",
    ]
    for c in report.get("checks", []):
        st = c["status"].upper()
        badge = "✅" if st == "OK" else ("⚠️" if st == "WARN" else "❌")
        lines.append(f"{badge} <b>{html.escape(c['name'])}:</b> {html.escape(c['detail'])}")

    if _post_telegram("\n".join(lines)):
        report["last_tg_alert_utc"] = datetime.now(timezone.utc).isoformat()
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    return False


def send_telegram_run_summary(report: dict[str, Any]) -> bool:
    """Send a clean post-publish summary + queue count to Telegram when a cloud reel finishes."""
    job_status = os.getenv("JOB_STATUS", "").strip().lower()
    if job_status == "failure":
        return False

    video_env = os.getenv("VIDEO_PATH", "").strip()
    release_url = os.getenv("RELEASE_URL", "").strip()
    preview_path = BASE_DIR / "output" / "daily_preview.json"

    mp4_path = Path(video_env) if video_env else None
    if mp4_path and not mp4_path.is_absolute():
        mp4_path = BASE_DIR / mp4_path
    if not (mp4_path and mp4_path.exists()):
        mp4s = sorted((BASE_DIR / "output").glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        mp4_path = mp4s[0] if mp4s else None
    if not (mp4_path and mp4_path.exists()):
        return False

    size_mb = mp4_path.stat().st_size / (1024 * 1024)
    title = mp4_path.stem
    cap_preview = ""
    if preview_path.exists():
        try:
            data = json.loads(preview_path.read_text(encoding="utf-8"))
            scripts = data.get("scripts") or []
            if scripts:
                s0 = scripts[0]
                title = str(s0.get("title") or title).strip()
                cap_preview = str(s0.get("caption") or "").strip().splitlines()[0][:140]
        except Exception:
            pass

    q_detail = next((c["detail"] for c in report.get("checks", []) if c["name"] == "Queue Buffer"), "unknown")
    lines = [
        f"✅ <b>AVS Reel Published</b>",
        f"🎬 <b>Title:</b> {html.escape(title)}",
        f"📦 <b>File:</b> <code>{html.escape(mp4_path.name)}</code> (<b>{size_mb:.2f} MB</b>)",
        f"🗂 <b>Queue:</b> {html.escape(q_detail)}",
    ]
    if cap_preview:
        lines.append(f"✍️ <b>Hook:</b> {html.escape(cap_preview)}")
    if release_url:
        lines.append(f"🔗 <a href=\"{html.escape(release_url)}\">GitHub Release (MP4 + JPG Carousel)</a>")

    return _post_telegram("\n".join(lines))


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="AVS Master Health Supervisor Agent")
    p.add_argument("--cloud", action="store_true", help="Cloud mode (skip local-only AVS_AUDIO_API_* check).")
    p.add_argument("--notify", action="store_true", help="Send Email/Telegram alert if overall status is ERROR.")
    p.add_argument("--notify-warn", action="store_true", help="Send Email/Telegram alert on WARN or ERROR.")
    p.add_argument("--notify-summary", action="store_true", help="Send Telegram summary when a reel finishes.")
    p.add_argument("--test-email", action="store_true", help="Send an immediate test email alert.")
    p.add_argument("--test-telegram", action="store_true", help="Send an immediate test Telegram message.")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    rep = run_health_check(write_state=True, cloud=args.cloud)
    print(f"[AVS][Health] Overall: {rep['overall'].upper()}")
    for c in rep["checks"]:
        print(f"  [{c['status'].upper():<5}] {c['name']}: {c['detail']}")
    if args.test_email:
        send_health_alert_email(rep, force=True)
    if args.test_telegram:
        send_health_alert_telegram(rep, force=True)
    elif args.notify and rep["overall"] == "error":
        send_health_alert_email(rep, force=False)
        send_health_alert_telegram(rep, force=False)
    elif args.notify_warn and rep["overall"] in ("warn", "error"):
        send_health_alert_email(rep, force=False)
        send_health_alert_telegram(rep, force=False)
    if args.notify_summary:
        send_telegram_run_summary(rep)
    sys.exit(0)
