"""Simplified Video Renderer Agent: Renders paired `scenes/<name>.html` + `audio_bank/<name>.mp3|.wav`.

Features:
- Logs browser console errors and page errors so JS issues never fail silently
- Validates canvas dimensions (>0 x >0) and supports `window.renderFrame(t)` or `window.seekTo(t)`
- Saves a debug snapshot `output/debug_frame.png` at t=2s and checks pixel brightness
- Encodes frames via FFmpeg with `-pix_fmt yuv420p` and `-shortest` to match exact audio duration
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
    for channel in ("chrome", "msedge", None):
        try:
            kwargs: dict[str, Any] = {
                "headless": True,
                "args": [
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-extensions",
                    "--use-gl=angle",
                    "--use-angle=swiftshader",
                    "--enable-unsafe-swiftshader",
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


def _sample_canvas_stats(page: Any) -> tuple[float, float]:
    """Return (mean_brightness, std_contrast) sampled across the canvas."""
    try:
        res = page.evaluate(
            """() => {
              const c = document.getElementById('reelCanvas') || document.getElementById('c') || document.querySelector('canvas');
              if (!c || c.width === 0 || c.height === 0) return [-1, -1];
              const ctx = c.getContext('2d');
              if (!ctx) return [-1, -1];
              const stepX = Math.max(1, Math.floor(c.width / 24));
              const stepY = Math.max(1, Math.floor(c.height / 24));
              const vals = [];
              let sum = 0;
              for (let y = 0; y < c.height; y += stepY) {
                for (let x = 0; x < c.width; x += stepX) {
                  const d = ctx.getImageData(x, y, 1, 1).data;
                  const l = (d[0] + d[1] + d[2]) / 3;
                  vals.push(l);
                  sum += l;
                }
              }
              if (!vals.length) return [0, 0];
              const mean = sum / vals.length;
              let vSum = 0;
              for (const l of vals) vSum += (l - mean) * (l - mean);
              return [mean, Math.sqrt(vSum / vals.length)];
            }"""
        )
        return float(res[0]), float(res[1])
    except Exception:
        return -1.0, -1.0


def _sample_canvas_brightness(page: Any) -> float:
    """Return average pixel brightness (0.0-255.0) sampled across the canvas."""
    mean, _ = _sample_canvas_stats(page)
    return mean


def render_html_scene(
    html_path: Path,
    audio_path: Path,
    output_path: Path,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    fps: int = DEFAULT_FPS,
    jpeg_quality: float = 0.96,
    max_duration: float | None = None,
    ffmpeg_bin: str | None = None,
    preset: str = "medium",
    crf: int = 18,
    maxrate: str = "8M",
    bufsize: str = "16M",
    add_grain: bool = True,
    grain_strength: int = 3,
    loudnorm: bool = True,
    target_lufs: float = -14.0,
    generate_cover: bool = True,
    cover_output_path: Path | None = None,
    render_meta: dict[str, Any] | None = None,
) -> Path:
    """Render `scenes/<name>.html` synced to `audio_bank/<name>.mp3|.wav` -> `output/<name>.mp4`.

    Reach-optimized defaults:
    - High-quality H.264 (`medium` preset, CRF 18, High@4.1) + subtle anti-banding grain
      so dark gradients/glow survive Instagram/YouTube re-encoding cleanly.
    - EBU R128 loudness normalization (`-14 LUFS`) for consistent scroll-stopping audio.
    - Auto best-frame 9:16 cover thumbnail (`output/<name>_cover.jpg`).
    """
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
    debug_frame_t = min(2.0, duration_sec * 0.5)
    debug_frame_idx = min(total_frames - 1, max(0, int(round(debug_frame_t * fps))))

    # Sample 4 dramatic mid-reel candidate frames for the Instagram cover thumbnail.
    cover_candidates: set[int] = set()
    if generate_cover:
        for frac in (0.22, 0.36, 0.52, 0.68):
            cover_candidates.add(min(total_frames - 1, max(0, int(round(duration_sec * frac * fps)))))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    debug_png_path = output_path.parent / "debug_frame.png"
    cover_path = cover_output_path or (output_path.parent / f"{output_path.stem}_cover.jpg")
    ff_log_file = tempfile.NamedTemporaryFile(mode="w+", prefix="avs_ff_", suffix=".log", delete=False)
    ff_log_path = Path(ff_log_file.name)

    vf_parts = [
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
    ]
    if add_grain and grain_strength > 0:
        vf_parts.append(f"noise=alls={int(grain_strength)}:allf=t+u")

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
        ",".join(vf_parts),
        "-c:v",
        "libx264",
        "-preset",
        str(preset),
        "-crf",
        str(int(crf)),
        "-profile:v",
        "high",
        "-level",
        "4.1",
        "-maxrate",
        str(maxrate),
        "-bufsize",
        str(bufsize),
        "-pix_fmt",
        "yuv420p",
    ]
    if loudnorm:
        cmd.extend(["-af", f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11"])
    cmd.extend(
        [
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-shortest",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    )

    print(
        f"[AVS][Render] {html_path.name} + {audio_path.name} -> {output_path.name} "
        f"({width}x{height} @ {fps}fps, {duration_sec:.2f}s, {total_frames} frames, "
        f"preset={preset}, crf={crf}, grain={'on' if add_grain else 'off'}, loudnorm={'on' if loudnorm else 'off'})",
        flush=True,
    )
    ff_proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=ff_log_file, stdout=subprocess.DEVNULL)
    assert ff_proc.stdin is not None

    console_errors: list[str] = []
    page_errors: list[str] = []
    best_cover_score = -1.0
    best_cover_bytes: bytes | None = None
    best_cover_t = 0.0
    t_loop = time.perf_counter()

    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": width, "height": height})

            # Surface all browser JS errors immediately
            page.on("pageerror", lambda err: (page_errors.append(str(err)), print(f"[AVS][PAGEERROR] {err}", flush=True)))
            page.on(
                "console",
                lambda msg: (
                    console_errors.append(msg.text),
                    print(f"[AVS][CONSOLE {msg.type.upper()}] {msg.text}", flush=True),
                )
                if msg.type in ("error", "warning")
                else None,
            )

            page.goto(html_path.resolve().as_uri(), wait_until="networkidle")

            info = page.evaluate(
                """() => {
                  const c = document.getElementById('reelCanvas') || document.getElementById('c') || document.querySelector('canvas');
                  return {
                    hasCanvas: Boolean(c),
                    canvasId: c ? c.id : '',
                    canvasW: c ? c.width : 0,
                    canvasH: c ? c.height : 0,
                    hasRenderFrame: typeof window.renderFrame === 'function',
                    hasSeekTo: typeof window.seekTo === 'function',
                  };
                }"""
            )
            print(f"[AVS][Render] Page info: {info}", flush=True)

            if info.get("hasCanvas") and (info.get("canvasW", 0) <= 0 or info.get("canvasH", 0) <= 0):
                raise RuntimeError(f"Canvas in {html_path.name} has invalid size: {info}")

            hook_name = "renderFrame" if info.get("hasRenderFrame") else ("seekTo" if info.get("hasSeekTo") else None)
            if not hook_name:
                print(
                    "[AVS][Render][WARNING] Scene does not expose window.renderFrame(t) or window.seekTo(t). "
                    "Capturing live page screenshots instead.",
                    flush=True,
                )

            for frame_idx in range(total_frames):
                t = frame_idx / fps

                if hook_name and info.get("hasCanvas"):
                    data_url = page.evaluate(
                        """(arg) => {
                          const c = document.getElementById('reelCanvas') || document.getElementById('c') || document.querySelector('canvas');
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
                          window[arg.hook](arg.t);
                          return c.toDataURL('image/jpeg', arg.q);
                        }""",
                        {"hook": hook_name, "t": t, "q": jpeg_quality},
                    )
                    frame_bytes = base64.b64decode(data_url.split(",", 1)[1])
                else:
                    if hook_name:
                        page.evaluate("(arg) => window[arg.hook](arg.t)", {"hook": hook_name, "t": t})
                    frame_bytes = page.screenshot(type="jpeg", quality=int(jpeg_quality * 100))

                # Save debug snapshot & check brightness at t=2s
                if frame_idx == debug_frame_idx:
                    brightness = _sample_canvas_brightness(page)
                    page.screenshot(path=str(debug_png_path), type="png")
                    print(
                        f"[AVS][Debug] Saved {debug_png_path.name} at t={t:.2f}s | mean brightness={brightness:.2f}/255",
                        flush=True,
                    )
                    if 0 <= brightness < 1.0:
                        print(
                            f"[AVS][Debug][WARNING] Frame at t={t:.2f}s looks nearly/completely BLACK "
                            f"(brightness={brightness:.2f}). Check page errors above!",
                            flush=True,
                        )

                # Score candidate frame for the best 9:16 cover thumbnail (contrast + non-black exposure)
                if frame_idx in cover_candidates:
                    mean_b, std_c = _sample_canvas_stats(page)
                    if mean_b > 4.0:
                        # Prefer moody cinematic exposure (~25-110) with high contrast/glow detail.
                        exposure_bonus = max(0.0, 1.0 - abs(mean_b - 48.0) / 110.0)
                        score = std_c * (0.65 + 0.35 * exposure_bonus)
                        if score > best_cover_score:
                            best_cover_score = score
                            best_cover_bytes = frame_bytes
                            best_cover_t = t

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

    if page_errors:
        print(f"[AVS][Render] Total page errors encountered: {len(page_errors)}", flush=True)
    if rc != 0:
        raise RuntimeError(f"FFmpeg encode failed (exit {rc}):\n{err_tail}")

    if generate_cover and best_cover_bytes:
        cover_path.write_bytes(best_cover_bytes)
        cover_offset_ms = int(round(max(0.0, min(best_cover_t, max(0.0, duration_sec - 0.05))) * 1000))
        if render_meta is not None:
            render_meta["cover_offset_ms"] = cover_offset_ms
            render_meta["cover_time_sec"] = round(best_cover_t, 3)
            render_meta["cover_score"] = round(best_cover_score, 3)
        print(
            f"[AVS][Cover] Saved {cover_path.name} (best frame at t={best_cover_t:.2f}s / "
            f"{cover_offset_ms}ms, score={best_cover_score:.2f})",
            flush=True,
        )
    elif generate_cover and render_meta is not None:
        # Ultra-dark scene fallback so Make.com still gets a valid Cover Frame timestamp (ms).
        fallback_t = min(duration_sec * 0.35, max(0.0, duration_sec - 0.1))
        render_meta["cover_offset_ms"] = int(round(fallback_t * 1000))
        render_meta["cover_time_sec"] = round(fallback_t, 3)
        render_meta["cover_score"] = 0.0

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
