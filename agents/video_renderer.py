"""Simplified Video Renderer Agent: Renders paired `scenes/<name>.html` + `audio_bank/<name>.mp3|.wav`.

Loads `scenes/<name>.html` directly in Playwright, captures frames synced strictly to the
audio duration (with clean canvas state resets per frame), and pipes JPEG frames into FFmpeg
to produce `output/<name>.mp4` (1080x1920, 24/30fps).
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any


DEFAULT_WIDTH = 1080
DEFAULT_HEIGHT = 1920
DEFAULT_FPS = 30


def find_ffmpeg() -> str | None:
    """Locate FFmpeg binary from FFMPEG_PATH, system PATH, or WinGet package directory."""
    env_path = os.getenv("FFMPEG_PATH", "").strip()
    if env_path and Path(env_path).exists():
        return env_path
    found = shutil.which(env_path or "ffmpeg")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        winget_dir = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if winget_dir.exists():
            matches = sorted(winget_dir.rglob("ffmpeg.exe"))
            if matches:
                return str(matches[0])
    return None


def find_ffprobe(ffmpeg_bin: str) -> str | None:
    sibling = Path(ffmpeg_bin).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
    if sibling.exists():
        return str(sibling)
    return shutil.which("ffprobe")


def get_audio_duration(audio_path: Path, ffmpeg_bin: str) -> float:
    """Measure exact audio duration in seconds via ffprobe (falling back to ffmpeg stderr)."""
    ffprobe = find_ffprobe(ffmpeg_bin)
    if ffprobe:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode == 0:
            try:
                val = float(proc.stdout.strip())
                if val > 0:
                    return val
            except ValueError:
                pass

    proc = subprocess.run([ffmpeg_bin, "-i", str(audio_path)], capture_output=True, text=True, timeout=20)
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
    if match:
        hrs, mins, secs = int(match.group(1)), int(match.group(2)), float(match.group(3))
        return hrs * 3600 + mins * 60 + secs
    return 12.0


def _launch_chromium(pw: Any) -> Any:
    """Use installed Chrome/Edge locally, or bundled Chromium on Linux/GitHub Actions."""
    for channel in ("chrome", "msedge", None):
        try:
            kwargs: dict[str, Any] = {
                "headless": True,
                "args": [
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                    "--disable-extensions",
                ],
            }
            if channel:
                kwargs["channel"] = channel
            return pw.chromium.launch(**kwargs)
        except Exception:
            continue
    raise RuntimeError(
        "No Chromium browser available for Playwright. Run `python -m playwright install chromium`."
    )


def render_html_scene(
    html_path: Path,
    audio_path: Path,
    output_path: Path,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    fps: int = DEFAULT_FPS,
    jpeg_quality: float = 0.90,
    max_duration: float | None = None,
    ffmpeg_bin: str | None = None,
) -> Path:
    """Render `scenes/<name>.html` synced to `audio_bank/<name>.mp3|.wav` -> `output/<name>.mp4`."""
    from playwright.sync_api import sync_playwright

    if not html_path.exists():
        raise FileNotFoundError(f"Scene HTML not found: {html_path}")
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    ffmpeg = ffmpeg_bin or find_ffmpeg()
    if not ffmpeg:
        raise FileNotFoundError(
            "FFmpeg not found. Install it first:\n"
            "  • Windows: winget install Gyan.FFmpeg\n"
            "  • Ubuntu / GitHub Actions: sudo apt-get install -y ffmpeg\n"
            "Or set FFMPEG_PATH in config/.env."
        )

    t_start = time.perf_counter()
    duration_sec = get_audio_duration(audio_path, ffmpeg)
    if max_duration is not None:
        duration_sec = min(duration_sec, float(max_duration))
    duration_sec = max(1.0, duration_sec)
    total_frames = max(1, int(round(duration_sec * fps)))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    ff_log_file = tempfile.NamedTemporaryFile(mode="w+", prefix="avs_ff_", suffix=".log", delete=False)
    ff_log_path = Path(ff_log_file.name)

    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-r",
        str(fps),
        "-i",
        "-",
        "-t",
        f"{duration_sec:.3f}",
        "-i",
        str(audio_path),
        "-vf",
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "22",
        "-threads",
        "2",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output_path),
    ]

    print(
        f"[AVS][Render] {html_path.name} + {audio_path.name} -> {output_path.name} "
        f"({width}x{height} @ {fps}fps, {duration_sec:.2f}s, {total_frames} frames)",
        flush=True,
    )
    ff_proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=ff_log_file, stdout=subprocess.DEVNULL)
    assert ff_proc.stdin is not None

    t_loop = time.perf_counter()
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": width, "height": height})
            page.goto(html_path.resolve().as_uri(), wait_until="load")

            # Locate canvas and check whether the scene exposes window.renderFrame(t)
            info = page.evaluate(
                """() => {
                  const c = document.getElementById('c') || document.querySelector('canvas');
                  return {
                    hasCanvas: Boolean(c),
                    hasRenderFrame: typeof window.renderFrame === 'function',
                  };
                }"""
            )
            use_canvas = bool(info.get("hasCanvas"))
            has_render_fn = bool(info.get("hasRenderFrame"))

            for frame_idx in range(total_frames):
                t = frame_idx / fps
                if has_render_fn and use_canvas:
                    data_url = page.evaluate(
                        """(arg) => {
                          const c = document.getElementById('c') || document.querySelector('canvas');
                          const ctx = c ? c.getContext('2d') : null;
                          if (ctx) {
                            ctx.setTransform(1, 0, 0, 1, 0, 0);
                            ctx.globalAlpha = 1;
                            ctx.globalCompositeOperation = 'source-over';
                            ctx.shadowBlur = 0;
                            ctx.shadowColor = 'transparent';
                            ctx.filter = 'none';
                            ctx.clearRect(0, 0, c.width, c.height);
                            ctx.fillStyle = '#050507';
                            ctx.fillRect(0, 0, c.width, c.height);
                          }
                          window.renderFrame(arg.t);
                          return c.toDataURL('image/jpeg', arg.q);
                        }""",
                        {"t": t, "q": jpeg_quality},
                    )
                    frame_bytes = base64.b64decode(data_url.split(",", 1)[1])
                else:
                    if has_render_fn:
                        page.evaluate("(t) => window.renderFrame(t)", t)
                    frame_bytes = page.screenshot(type="jpeg", quality=int(jpeg_quality * 100))

                try:
                    ff_proc.stdin.write(frame_bytes)
                except (BrokenPipeError, OSError):
                    break

                done = frame_idx + 1
                if done == 1 or done % 10 == 0 or done == total_frames:
                    print(
                        f"[AVS][Render] Frame {done}/{total_frames} — {time.perf_counter() - t_loop:.1f}s",
                        flush=True,
                    )

            browser.close()
    finally:
        if ff_proc.stdin and not ff_proc.stdin.closed:
            try:
                ff_proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass

    rc = ff_proc.wait(timeout=120)
    ff_log_file.close()
    err_tail = ff_log_path.read_text(encoding="utf-8", errors="replace")[-1000:] if ff_log_path.exists() else ""
    try:
        ff_log_path.unlink(missing_ok=True)
    except OSError:
        pass

    if rc != 0:
        raise RuntimeError(f"FFmpeg encode failed (exit {rc}):\n{err_tail}")

    print(f"[AVS][Render] Done in {time.perf_counter() - t_start:.1f}s -> {output_path}", flush=True)
    return output_path


def render_reel_video(
    script: dict[str, Any],
    settings: dict[str, Any],
    output_dir: Path,
    scenes_dir: Path | None = None,
    fps: int = DEFAULT_FPS,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> Path | None:
    """Backward-compatible wrapper resolving `scenes/<name>.html` from a script dict."""
    audio_path_str = str(script.get("matched_audio", {}).get("file_path", "")).strip()
    if not audio_path_str:
        return None
    audio_path = Path(audio_path_str)
    s_dir = scenes_dir or (output_dir.parent / settings.get("scenes_dir", "scenes"))
    html_path = s_dir / f"{audio_path.stem}.html"
    if not html_path.exists():
        return None
    return render_html_scene(
        html_path=html_path,
        audio_path=audio_path,
        output_path=output_dir / f"{audio_path.stem}.mp4",
        width=width,
        height=height,
        fps=fps,
    )
