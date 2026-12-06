import fcntl
import time
import pytest

from gemini_web_video.errors import ErrorCode, GeminiWebError, JobStatus
from gemini_web_video.jobs import JobStore, MediaInfo
from gemini_web_video.locking import BrowserLock


def test_job_store_atomic_create_update_and_list_order(tmp_path):
    store = JobStore(tmp_path / "jobs")
    first = store.create(
        prompt="scene 1",
        ref_images=["/tmp/a.jpg"],
        aspect_ratio="9:16",
        new_chat=True,
    )
    time.sleep(0.01)
    second = store.create(prompt="scene 2")

    assert first.status == JobStatus.SUBMITTING
    assert first.ref_images == ["/tmp/a.jpg"]
    assert first.aspect_ratio == "9:16"

    updated = store.update(
        first.job_id,
        status=JobStatus.COMPLETED,
        conversation_url="https://gemini.google.com/app/conv123",
        output_path="/tmp/out.mp4",
        media_info=MediaInfo(
            width=1080,
            height=1920,
            duration_sec=8.0,
            fps=24.0,
            video_codec="h264",
            audio_codec="aac",
            has_audio=True,
            size_bytes=1_000_000,
        ),
    )
    assert updated.status == JobStatus.COMPLETED
    assert updated.media_info is not None
    assert updated.media_info.height == 1920

    loaded = store.get(first.job_id)
    assert loaded.conversation_url == "https://gemini.google.com/app/conv123"

    recent = store.list_recent(limit=1)
    assert len(recent) == 1
    assert recent[0].job_id == second.job_id
    assert not list((tmp_path / "jobs").glob("*.tmp"))


def test_job_store_missing_job_raises(tmp_path):
    store = JobStore(tmp_path / "jobs")
    with pytest.raises(GeminiWebError) as exc:
        store.get("gwv_nonexistent")
    assert exc.value.code is ErrorCode.JOB_NOT_FOUND


def test_browser_lock_contention_raises_browser_busy(tmp_path):
    lock_path = tmp_path / "browser.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as holder:
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with pytest.raises(GeminiWebError) as exc:
                with BrowserLock(lock_path, timeout_sec=0.15):
                    pass
            assert exc.value.code is ErrorCode.BROWSER_BUSY
        finally:
            fcntl.flock(holder.fileno(), fcntl.LOCK_UN)

    with BrowserLock(lock_path, timeout_sec=0.2):
        pass


async def test_browser_lock_async_contention_and_release(tmp_path):
    lock_path = tmp_path / "browser.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as holder:
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with pytest.raises(GeminiWebError) as exc:
                async with BrowserLock(lock_path, timeout_sec=0.15):
                    pass
            assert exc.value.code is ErrorCode.BROWSER_BUSY
        finally:
            fcntl.flock(holder.fileno(), fcntl.LOCK_UN)

    async with BrowserLock(lock_path, timeout_sec=0.2):
        pass
