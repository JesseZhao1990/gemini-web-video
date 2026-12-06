from pathlib import Path
import subprocess

import pytest

from gemini_web_video.config import resolve_binary, resolve_ffprobe_bin
from gemini_web_video.errors import ErrorCode, GeminiWebError
from gemini_web_video.media import verify_video_file

FFMPEG_BIN = resolve_binary("ffmpeg", env_var="FFMPEG_BIN")
FFPROBE_BIN = resolve_ffprobe_bin()


def test_verify_rejects_tiny_or_html_file(tmp_path):
    tiny_html = tmp_path / "tiny.mp4"
    tiny_html.write_text("<html><body>Sign in</body></html>" * 10, encoding="utf-8")
    with pytest.raises(GeminiWebError) as exc:
        verify_video_file(tiny_html, aspect_ratio=None, ffprobe_bin=FFPROBE_BIN)
    assert exc.value.code is ErrorCode.DOWNLOAD_FAILED

    large_html = tmp_path / "large_html.mp4"
    large_html.write_text("<html><body>Error</body></html>" * 600, encoding="utf-8")
    with pytest.raises(GeminiWebError) as exc_large:
        verify_video_file(large_html, aspect_ratio=None, ffprobe_bin=FFPROBE_BIN)
    assert exc_large.value.code is ErrorCode.DOWNLOAD_FAILED


def test_verify_real_mp4_via_ffmpeg_and_orientation_check(tmp_path):
    sample = tmp_path / "sample_16x9.mp4"
    subprocess.run(
        [
            FFMPEG_BIN,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=24",
            "-t",
            "1.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(sample),
        ],
        check=True,
        capture_output=True,
    )
    assert sample.stat().st_size >= 10_240

    info = verify_video_file(sample, aspect_ratio="16:9", ffprobe_bin=FFPROBE_BIN)
    assert info.width == 320
    assert info.height == 180
    assert info.duration_sec >= 0.9
    assert info.has_audio is False

    with pytest.raises(GeminiWebError) as exc:
        verify_video_file(sample, aspect_ratio="9:16", ffprobe_bin=FFPROBE_BIN)
    assert exc.value.code is ErrorCode.ASPECT_RATIO_MISMATCH
    assert sample.exists()


def test_verify_rejects_static_image_saved_as_mp4(tmp_path):
    fake_mp4 = tmp_path / "still_image.mp4"
    subprocess.run(
        [
            FFMPEG_BIN,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=1",
            "-frames:v",
            "1",
            "-f",
            "image2",
            "-c:v",
            "mjpeg",
            "-q:v",
            "2",
            str(fake_mp4),
        ],
        check=True,
        capture_output=True,
    )
    assert fake_mp4.stat().st_size >= 10_240
    with pytest.raises(GeminiWebError) as exc:
        verify_video_file(fake_mp4, aspect_ratio=None, ffprobe_bin=FFPROBE_BIN)
    assert exc.value.code is ErrorCode.DOWNLOAD_FAILED
