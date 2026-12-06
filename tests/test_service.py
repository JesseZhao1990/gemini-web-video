from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from gemini_web_video.config import Settings
from gemini_web_video.errors import ErrorCode, GeminiWebError, JobStatus
from gemini_web_video.gemini_page import PollResult, SubmitResult
from gemini_web_video.jobs import MediaInfo
from gemini_web_video.service import GeminiVideoService


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        state_dir=tmp_path / "state",
        cdp_url_override="ws://127.0.0.1:9222/devtools/browser/test",
        devtools_active_port_path=tmp_path / "DevToolsActivePort",
        cdp_http_fallback_url="http://127.0.0.1:9222",
        ffprobe_bin="ffprobe",
        gemini_url="https://gemini.google.com/app",
    )


class _FakeSession:
    def __init__(self, page: MagicMock, target_id: str = "target-1"):
        self.page = page
        self.target_id = target_id
        self.endpoint = "ws://127.0.0.1:9222/devtools/browser/test"
        self.acquired_urls: list[str | None] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def acquire_gemini_page(self, conversation_url: str | None = None):
        self.acquired_urls.append(conversation_url)
        return self.page, self.target_id


async def test_submit_rejects_unsupported_parameter_before_opening_browser(tmp_path):
    settings = _make_settings(tmp_path)
    session_called = False

    def session_factory(*_args, **_kwargs):
        nonlocal session_called
        session_called = True
        raise AssertionError("Browser session should not be opened")

    service = GeminiVideoService(settings, session_factory=session_factory)
    with pytest.raises(GeminiWebError) as exc:
        await service.submit_video(prompt="hello", aspect_ratio="1:1")

    assert exc.value.code is ErrorCode.UNSUPPORTED_PARAMETER
    assert session_called is False
    assert service.jobs.list_recent() == []


async def test_submit_and_poll_reopens_conversation_url_and_surfaces_captcha(tmp_path):
    settings = _make_settings(tmp_path)
    fake_page = MagicMock()
    session = _FakeSession(fake_page, target_id="tab-42")

    driver = MagicMock()
    driver.submit = AsyncMock(
        return_value=SubmitResult(
            conversation_url="https://gemini.google.com/app/conv777",
            status=JobStatus.GENERATING,
        )
    )
    driver.inspect_generation = AsyncMock(
        return_value=PollResult(
            status=JobStatus.NEED_USER_ACTION,
            conversation_url="https://gemini.google.com/app/conv777",
            error_code=ErrorCode.NEED_CAPTCHA,
            error_message="CAPTCHA detected on gemini.google.com",
        )
    )

    service = GeminiVideoService(
        settings,
        session_factory=lambda _s: session,
        driver_factory=lambda _page, _sel, _settings: driver,
    )

    submitted = await service.submit_video(prompt="generate cat", aspect_ratio="9:16")
    assert submitted.status == JobStatus.GENERATING
    assert submitted.conversation_url == "https://gemini.google.com/app/conv777"

    polled = await service.poll_video(submitted.job_id, wait_seconds=0)
    assert session.acquired_urls[-1] == "https://gemini.google.com/app/conv777"
    assert polled.status == JobStatus.NEED_USER_ACTION
    assert polled.error_code == ErrorCode.NEED_CAPTCHA


async def test_download_sets_aspect_ratio_mismatch_without_deleting_file(
    tmp_path, monkeypatch
):
    settings = _make_settings(tmp_path)
    fake_page = MagicMock()
    session = _FakeSession(fake_page)
    out_file = tmp_path / "out" / "clip.mp4"

    driver = MagicMock()
    driver.submit = AsyncMock(
        return_value=SubmitResult(
            conversation_url="https://gemini.google.com/app/conv888",
            status=JobStatus.GENERATING,
        )
    )
    driver.inspect_generation = AsyncMock(
        return_value=PollResult(
            status=JobStatus.READY,
            conversation_url="https://gemini.google.com/app/conv888",
            video_src="https://example.com/v.mp4",
        )
    )

    async def fake_download(target: Path, **_kwargs):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"0" * 20_000)
        return "https://example.com/v.mp4"

    driver.download_video = AsyncMock(side_effect=fake_download)

    mismatch_info = MediaInfo(
        width=1280,
        height=720,
        duration_sec=8.0,
        fps=24.0,
        video_codec="h264",
        audio_codec="aac",
        has_audio=True,
        size_bytes=20_000,
    )

    def fake_verify(path: Path, aspect_ratio: str | None, _ffprobe: str):
        raise GeminiWebError(
            ErrorCode.ASPECT_RATIO_MISMATCH,
            f"Expected {aspect_ratio}, got 1280x720",
            details={"media_info": mismatch_info.model_dump(), "output_path": str(path)},
        )

    monkeypatch.setattr("gemini_web_video.service.verify_video_file", fake_verify)

    service = GeminiVideoService(
        settings,
        session_factory=lambda _s: session,
        driver_factory=lambda _page, _sel, _settings: driver,
    )
    submitted = await service.submit_video(prompt="vertical scene", aspect_ratio="9:16")
    await service.poll_video(submitted.job_id, wait_seconds=0)

    with pytest.raises(GeminiWebError) as exc:
        await service.download_video(submitted.job_id, out_file)

    assert exc.value.code is ErrorCode.ASPECT_RATIO_MISMATCH
    assert out_file.exists()

    stored = service.jobs.get(submitted.job_id)
    assert stored.status == JobStatus.FAILED
    assert stored.error_code == ErrorCode.ASPECT_RATIO_MISMATCH
    assert stored.output_path == str(out_file)
    assert stored.media_info is not None
    assert stored.media_info.width == 1280


async def test_selector_mismatch_saves_diagnostic_artifact(tmp_path):
    settings = _make_settings(tmp_path)
    fake_page = MagicMock()
    fake_page.url = "https://gemini.google.com/app"
    fake_page.screenshot = AsyncMock()
    fake_page.content = AsyncMock(return_value="<html><body>broken ui</body></html>")
    session = _FakeSession(fake_page)

    from gemini_web_video.gemini_page import GeminiPageDriver
    from gemini_web_video.selectors import SelectorConfig

    bad_locator = MagicMock()
    bad_locator.first = bad_locator
    bad_locator.count = AsyncMock(return_value=0)
    bad_locator.is_visible = AsyncMock(return_value=False)
    fake_page.locator = MagicMock(return_value=bad_locator)

    cfg = SelectorConfig(
        sign_in_markers=[],
        captcha_markers=[],
        composer=["div.nonexistent"],
    )
    driver = GeminiPageDriver(fake_page, cfg, settings=settings)

    with pytest.raises(GeminiWebError) as exc:
        await driver.submit(
            prompt="hello",
            ref_images=[],
            aspect_ratio=None,
            new_chat=False,
        )

    assert exc.value.code is ErrorCode.UI_SELECTOR_MISMATCH
    diag_path = Path(exc.value.details["diagnostic_html"])
    assert diag_path.is_file()
    assert settings.logs_dir in diag_path.parents


async def test_download_ready_job_navigates_when_tab_reopened_blank(
    tmp_path, monkeypatch
):
    from gemini_web_video.gemini_page import GeminiPageDriver
    from gemini_web_video.selectors import SelectorConfig

    settings = _make_settings(tmp_path)
    out_file = tmp_path / "out" / "recovered.mp4"

    blank_page = MagicMock()
    blank_page.url = "about:blank"
    blank_page.goto = AsyncMock(
        side_effect=lambda u, **_kw: setattr(blank_page, "url", u)
    )
    blank_page.evaluate = AsyncMock(return_value="https://example.com/recovered.mp4")

    empty_loc = MagicMock()
    empty_loc.count = AsyncMock(return_value=0)
    blank_page.locator = MagicMock(return_value=empty_loc)

    fake_resp = MagicMock()
    fake_resp.ok = True
    fake_resp.body = AsyncMock(return_value=b"V" * 15_000)
    blank_page.context = MagicMock()
    blank_page.context.request = MagicMock()
    blank_page.context.request.get = AsyncMock(return_value=fake_resp)

    session = _FakeSession(blank_page)
    monkeypatch.setattr(
        "gemini_web_video.service.verify_video_file",
        lambda path, _ar, _ff: MediaInfo(
            width=720,
            height=1280,
            duration_sec=10.0,
            fps=24.0,
            video_codec="h264",
            audio_codec="aac",
            has_audio=True,
            size_bytes=path.stat().st_size,
        ),
    )

    service = GeminiVideoService(
        settings,
        session_factory=lambda _s: session,
        driver_factory=lambda p, sel, st: GeminiPageDriver(p, sel, st),
    )
    job = service.jobs.create(prompt="recover download", aspect_ratio="9:16")
    service.jobs.update(
        job.job_id,
        status=JobStatus.READY,
        conversation_url="https://gemini.google.com/app/conv-ready",
    )

    completed = await service.download_video(job.job_id, out_file)
    blank_page.goto.assert_awaited_once()
    assert completed.status == JobStatus.COMPLETED
    assert out_file.is_file()


async def test_upload_ref_images_ignores_sidebar_words_and_fails_on_preview_timeout(
    tmp_path, monkeypatch
):
    from gemini_web_video.gemini_page import GeminiPageDriver
    from gemini_web_video.selectors import SelectorConfig

    settings = _make_settings(tmp_path)
    img = tmp_path / "ref.jpg"
    img.write_bytes(b"jpg-bytes")

    page = MagicMock()
    page.url = "https://gemini.google.com/app"
    page.screenshot = AsyncMock()
    page.content = AsyncMock(return_value="<html></html>")

    file_input_loc = MagicMock()
    file_input_loc.count = AsyncMock(return_value=1)
    file_input_loc.set_input_files = AsyncMock()
    file_input_loc.first = file_input_loc

    alert_loc = MagicMock()
    alert_loc.count = AsyncMock(return_value=0)

    preview_loc = MagicMock()
    preview_loc.count = AsyncMock(return_value=0)

    body_loc = MagicMock()
    body_loc.inner_text = AsyncMock(return_value="历史对话：最多支持多少张 / maximum test")

    def fake_locator(sel: str):
        if "input[type='file']" in sel:
            return file_input_loc
        if "role='alert'" in sel or "snack" in sel or "error" in sel:
            return alert_loc
        if sel == "body":
            return body_loc
        return preview_loc

    page.locator = MagicMock(side_effect=fake_locator)
    cfg = SelectorConfig(attachment_preview=["uploader-file-preview"])
    driver = GeminiPageDriver(page, cfg, settings=settings)

    with pytest.raises(GeminiWebError) as exc:
        await driver._upload_ref_images([img], timeout_sec=0.2)
    assert exc.value.code is ErrorCode.UI_SELECTOR_MISMATCH


async def test_poll_video_releases_lock_between_wait_iterations(tmp_path):
    import asyncio
    from gemini_web_video.locking import BrowserLock

    settings = _make_settings(tmp_path)
    fake_page = MagicMock()
    session = _FakeSession(fake_page)

    calls = 0
    lock_held_during_inspect: list[bool] = []

    async def fake_inspect(_url):
        nonlocal calls
        calls += 1
        # Lock should currently be held by poll_video during inspect_generation
        try:
            with BrowserLock(settings.lock_path, timeout_sec=0.0):
                lock_held_during_inspect.append(False)
        except GeminiWebError:
            lock_held_during_inspect.append(True)
        if calls == 1:
            return PollResult(status=JobStatus.GENERATING, conversation_url="https://gemini.google.com/app/c1")
        return PollResult(status=JobStatus.READY, conversation_url="https://gemini.google.com/app/c1")

    driver = MagicMock()
    driver.inspect_generation = AsyncMock(side_effect=fake_inspect)

    service = GeminiVideoService(
        settings,
        session_factory=lambda _s: session,
        driver_factory=lambda _p, _sel, _st: driver,
    )
    job = service.jobs.create(prompt="lock check")
    service.jobs.update(job.job_id, status=JobStatus.GENERATING, conversation_url="https://gemini.google.com/app/c1")

    contender_acquired = False

    async def contender():
        nonlocal contender_acquired
        await asyncio.sleep(0.3)
        async with BrowserLock(settings.lock_path, timeout_sec=0.5):
            contender_acquired = True

    polled, _ = await asyncio.gather(
        service.poll_video(job.job_id, wait_seconds=4),
        contender(),
    )
    assert polled.status == JobStatus.READY
    assert lock_held_during_inspect == [True, True]
    assert contender_acquired is True


async def test_submit_unexpected_playwright_error_persists_failed_job(tmp_path):
    from playwright.async_api import Error as PlaywrightError

    settings = _make_settings(tmp_path)
    fake_page = MagicMock()
    session = _FakeSession(fake_page)

    driver = MagicMock()
    driver.submit = AsyncMock(side_effect=PlaywrightError("Target closed"))

    service = GeminiVideoService(
        settings,
        session_factory=lambda _s: session,
        driver_factory=lambda _p, _sel, _st: driver,
    )
    with pytest.raises(GeminiWebError) as exc:
        await service.submit_video(prompt="crash test")
    assert exc.value.code is ErrorCode.UI_SELECTOR_MISMATCH
    recent = service.jobs.list_recent()
    assert len(recent) == 1
    assert recent[0].status == JobStatus.FAILED
    assert recent[0].error_code == ErrorCode.UI_SELECTOR_MISMATCH


async def test_apply_aspect_ratio_polls_briefly_before_failing(tmp_path):
    from gemini_web_video.gemini_page import GeminiPageDriver
    from gemini_web_video.selectors import SelectorConfig

    settings = _make_settings(tmp_path)
    page = MagicMock()
    page.keyboard = MagicMock()
    page.keyboard.press = AsyncMock()

    ar_btn = MagicMock()
    ar_btn.get_attribute = AsyncMock(return_value="宽高比，横向 (16:9)")
    ar_btn.click = AsyncMock()
    ar_btn.is_visible = AsyncMock(return_value=True)

    opt_loc = MagicMock()
    opt_loc.is_visible = AsyncMock(return_value=True)
    opt_loc.click = AsyncMock()

    btn_checks = 0
    opt_checks = 0

    def fake_locator(sel: str):
        nonlocal btn_checks, opt_checks
        m = MagicMock()
        if "宽高比" in sel:
            btn_checks += 1
            m.count = AsyncMock(return_value=1 if btn_checks >= 2 else 0)
            m.first = ar_btn
            return m
        if "9:16" in sel:
            opt_checks += 1
            m.count = AsyncMock(return_value=1 if opt_checks >= 2 else 0)
            m.first = opt_loc
            return m
        m.count = AsyncMock(return_value=0)
        m.first = m
        return m

    page.locator = MagicMock(side_effect=fake_locator)
    driver = GeminiPageDriver(page, SelectorConfig(), settings=settings)
    await driver._apply_aspect_ratio("9:16")
    ar_btn.click.assert_awaited_once()
    opt_loc.click.assert_awaited_once()
