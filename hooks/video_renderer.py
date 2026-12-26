"""Phase 2 Hook: Delegates 1080x1920 MP4 rendering to agents/video_renderer.py."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agents.video_renderer import render_reel_video as _ffmpeg_render_reel


def render_reel_video(
    script: dict[str, Any],
    settings: dict[str, Any],
    output_dir: Path,
) -> Path | None:
    """Render a reel MP4 when `pipeline.enable_phase2_render` is enabled."""
    enabled = bool(settings.get("pipeline", {}).get("enable_phase2_render", False))
    if not enabled:
        return None
    return _ffmpeg_render_reel(script, settings, output_dir)
