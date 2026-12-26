"""Phase 3 Placeholder: Social Publishing Hooks (Instagram Graph API & YouTube Data API v3).

Plug in your publishing logic here once Phase 2 video rendering produces MP4 files.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def upload_to_instagram_reels(
    video_path: Path,
    script: dict[str, Any],
    settings: dict[str, Any],
) -> dict[str, Any] | None:
    """Publish a rendered 9:16 MP4 via Instagram Graph API.

    Required future secrets:
    - IG_ACCESS_TOKEN
    - IG_BUSINESS_ACCOUNT_ID
    """
    enabled = bool(settings.get("pipeline", {}).get("enable_phase3_upload", False))
    if not enabled:
        return None

    raise NotImplementedError(
        "Instagram Graph API upload hook is enabled but not implemented yet. "
        "Wire up /{ig-user-id}/media and /media_publish in hooks/social_uploader.py."
    )


def upload_to_youtube_shorts(
    video_path: Path,
    script: dict[str, Any],
    settings: dict[str, Any],
) -> dict[str, Any] | None:
    """Publish a rendered 9:16 MP4 via YouTube Data API v3.

    Required future secrets/files:
    - YOUTUBE_CLIENT_SECRETS_FILE
    - YOUTUBE_TOKEN_FILE
    """
    enabled = bool(settings.get("pipeline", {}).get("enable_phase3_upload", False))
    if not enabled:
        return None

    raise NotImplementedError(
        "YouTube Data API v3 upload hook is enabled but not implemented yet. "
        "Wire up videos().insert(...) in hooks/social_uploader.py."
    )
