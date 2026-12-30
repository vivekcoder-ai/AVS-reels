# Competitors Drop Folder (`@avs_alfaaz`)

Drop viral competitor reels (`.mp4`, `.mov`, `.mkv`, `.webm`) into this folder.

Run:
```bash
# Analyze new competitor MP4s + trending YouTube Shorts (if YOUTUBE_API_KEY is set)
python -m agents.competitor_agent

# Only analyze local videos in competitors/
python -m agents.competitor_agent --local-only

# Only fetch trending Hindi/Urdu shayari & qawwali YouTube Shorts
python -m agents.competitor_agent --yt-only
```

Outputs:
- `research/swipe-file.csv` — full structured log of hooks, pacing, visuals, viral triggers & stats
- `memory/learnings.md` — concise growth playbook automatically read by `agents/audio_director.py`
