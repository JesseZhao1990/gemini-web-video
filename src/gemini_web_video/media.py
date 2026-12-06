"""ffprobe inspection and orientation validation for downloaded MP4 files."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

from gemini_web_video.errors import ErrorCode, GeminiWebError
from gemini_web_video.jobs import MediaInfo

MIN_VIDEO_BYTES = 10_240
_IMAGE_ONLY_CODECS = frozenset(
    {"mjpeg", "png", "webp", "bmp", "gif", "tiff", "apng", "ppm", "pgm"}
)


def _parse_fps(rate_text: str | None) -> float | None:
    if not rate_text or rate_text == "0/0":
        return None
    if "/" in rate_text:
        num_s, den_s = rate_text.split("/", 1)
        try:
            num = float(num_s)
            den = float(den_s)
            return round(num / den, 3) if den > 0 else None
        except ValueError:
            return None
    try:
        return float(rate_text)
    except ValueError:
        return None


def inspect_video(
    path: Path,
    ffprobe_bin: str,
    *,
    min_bytes: int = MIN_VIDEO_BYTES,
) -> MediaInfo:
    """Validate file size and extract stream metadata via ffprobe."""
    if not path.is_file():
        raise GeminiWebError(
            ErrorCode.DOWNLOAD_FAILED,
            f"Downloaded video file does not exist: {path}",
            details={"output_path": str(path)},
        )

    size_bytes = path.stat().st_size
    if size_bytes < min_bytes:
        raise GeminiWebError(
            ErrorCode.DOWNLOAD_FAILED,
            f"Downloaded file is too small ({size_bytes} bytes < {min_bytes} bytes): {path}",
            details={"output_path": str(path), "size_bytes": size_bytes},
        )

    try:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise GeminiWebError(
            ErrorCode.DOWNLOAD_FAILED,
            f"Failed to execute ffprobe at {ffprobe_bin}: {exc}",
            details={"output_path": str(path), "ffprobe_bin": ffprobe_bin},
        ) from exc

    if proc.returncode != 0:
        raise GeminiWebError(
            ErrorCode.DOWNLOAD_FAILED,
            f"ffprobe rejected downloaded file {path}: {proc.stderr.strip() or 'invalid media'}",
            details={"output_path": str(path), "size_bytes": size_bytes},
        )

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise GeminiWebError(
            ErrorCode.DOWNLOAD_FAILED,
            f"ffprobe produced invalid JSON for {path}: {exc}",
            details={"output_path": str(path)},
        ) from exc

    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video_stream:
        raise GeminiWebError(
            ErrorCode.DOWNLOAD_FAILED,
            f"No video stream found in downloaded file: {path}",
            details={"output_path": str(path)},
        )

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise GeminiWebError(
            ErrorCode.DOWNLOAD_FAILED,
            f"Invalid video dimensions ({width}x{height}) in {path}",
            details={"output_path": str(path)},
        )

    video_codec = (video_stream.get("codec_name") or "").lower() or None
    format_name = (fmt.get("format_name") or "").lower()
    raw_duration = fmt.get("duration") or video_stream.get("duration") or 0.0
    duration_sec = float(raw_duration)
    if (
        (video_codec in _IMAGE_ONLY_CODECS)
        or format_name == "image2"
        or duration_sec <= 0.0
    ):
        raise GeminiWebError(
            ErrorCode.DOWNLOAD_FAILED,
            (
                f"Downloaded file is not a playable video (codec={video_codec}, "
                f"format={format_name or 'unknown'}, duration={duration_sec}s): {path}"
            ),
            details={
                "output_path": str(path),
                "video_codec": video_codec,
                "format_name": format_name,
                "duration_sec": duration_sec,
            },
        )

    fps = _parse_fps(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate"))
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    return MediaInfo(
        width=width,
        height=height,
        duration_sec=duration_sec,
        fps=fps,
        video_codec=video_codec,
        audio_codec=audio_stream.get("codec_name") if audio_stream else None,
        has_audio=audio_stream is not None,
        size_bytes=size_bytes,
    )


def verify_video_file(
    path: Path,
    aspect_ratio: str | None,
    ffprobe_bin: str,
    *,
    min_bytes: int = MIN_VIDEO_BYTES,
) -> MediaInfo:
    """Verify video playability via ffprobe and enforce aspect_ratio orientation if given."""
    info = inspect_video(path, ffprobe_bin, min_bytes=min_bytes)
    if aspect_ratio == "9:16" and not (info.width < info.height):
        raise GeminiWebError(
            ErrorCode.ASPECT_RATIO_MISMATCH,
            f"Expected vertical 9:16 video, got {info.width}x{info.height} (file kept at {path}).",
            details={
                "expected": aspect_ratio,
                "output_path": str(path),
                "media_info": info.model_dump(),
            },
        )
    if aspect_ratio == "16:9" and not (info.width > info.height):
        raise GeminiWebError(
            ErrorCode.ASPECT_RATIO_MISMATCH,
            f"Expected landscape 16:9 video, got {info.width}x{info.height} (file kept at {path}).",
            details={
                "expected": aspect_ratio,
                "output_path": str(path),
                "media_info": info.model_dump(),
            },
        )
    if aspect_ratio == "1:1" and info.width != info.height:
        raise GeminiWebError(
            ErrorCode.ASPECT_RATIO_MISMATCH,
            f"Expected square 1:1 video, got {info.width}x{info.height} (file kept at {path}).",
            details={
                "expected": aspect_ratio,
                "output_path": str(path),
                "media_info": info.model_dump(),
            },
        )
    return info
