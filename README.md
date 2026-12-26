# AVS Reels Automation Pipeline

Lightweight, cloud-first Python pipeline for **AVS** (watermark: `A V S`) — 9:16 Hindi/Urdu shayari and qawwali reels.

## Structure

- `config/.env.example` — template for API keys and tokens (copy to `config/.env` for local tests)
- `config/settings.json` — brand watermark, 9:16 QA limits, Gemini model, and pipeline flags
- `agents/research_agent.py` — generates 3 fresh daily concepts using Gemini API
- `agents/writer_agent.py` — writes tight 9:16 timestamped scripts, captions, and hashtags
- `agents/qa_formatter.py` — validates and wraps lines for 1080×1920 vertical reels
- `agents/audio_matcher.py` — pairs each script with the best track from `audio_bank/tracks.json`
- `agents/telegram_approver.py` — sends formatted scripts + audio info + Approve/Reject buttons to Telegram
- `hooks/video_renderer.py` — Phase 2 placeholder (video rendering)
- `hooks/social_uploader.py` — Phase 3 placeholder (Instagram Graph API / YouTube Data API v3)
- `audio_bank/tracks.json` — track catalog mapping mood, tempo, language, duration, and filename
- `.github/workflows/daily_reel.yml` — daily GitHub Actions schedule (09:00 AM IST / 03:30 UTC)

## Quick Start

```bash
pip install -r requirements.txt
# Offline dry-run test (no API keys needed):
python main.py --mock --dry-run
# Live Phase 1 run (after setting config/.env):
python main.py
# Optional: poll Approve/Reject button taps:
python main.py --check-approvals
```
