import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from gemini_web_video.cdp import ChromeSession, resolve_cdp_endpoint
from gemini_web_video.config import Settings
from gemini_web_video.errors import ErrorCode, GeminiWebError


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    defaults = dict(
        state_dir=tmp_path / "state",
        cdp_url_override=None,
        devtools_active_port_path=tmp_path / "DevToolsActivePort",
        cdp_http_fallback_url="http://127.0.0.1:9222",
        ffprobe_bin="ffprobe",
        gemini_url="https://gemini.google.com/app",
    )
    defaults.update(overrides)
    return Settings(**defaults)


def test_resolve_cdp_prefers_env_override(tmp_path):
    port_file = tmp_path / "DevToolsActivePort"
    port_file.write_text("9222\n/devtools/browser/abc\n", encoding="utf-8")
    settings = _make_settings(
        tmp_path,
        cdp_url_override="ws://127.0.0.1:9555/devtools/browser/override",
        devtools_active_port_path=port_file,
    )
    assert resolve_cdp_endpoint(settings) == "ws://127.0.0.1:9555/devtools/browser/override"


def test_resolve_cdp_reads_devtools_active_port_ws(tmp_path):
    port_file = tmp_path / "DevToolsActivePort"
    port_file.write_text("9222\n/devtools/browser/uuid-1\n", encoding="utf-8")
    settings = _make_settings(tmp_path, devtools_active_port_path=port_file)
    endpoint = resolve_cdp_endpoint(
        settings,
        chrome_running_check=lambda: True,
        http_probe=lambda _url: None,
    )
    assert endpoint == "ws://127.0.0.1:9222/devtools/browser/uuid-1"


def test_resolve_cdp_falls_back_to_http_when_active_port_missing(tmp_path):
    settings = _make_settings(tmp_path)
    endpoint = resolve_cdp_endpoint(
        settings,
        chrome_running_check=lambda: True,
        http_probe=lambda _url: "ws://127.0.0.1:9222/devtools/browser/http-1",
    )
    assert endpoint == "ws://127.0.0.1:9222/devtools/browser/http-1"


def test_resolve_cdp_raises_chrome_not_running_vs_cdp_not_enabled(tmp_path):
    settings = _make_settings(tmp_path)

    with pytest.raises(GeminiWebError) as exc_stopped:
        resolve_cdp_endpoint(
            settings,
            chrome_running_check=lambda: False,
            http_probe=lambda _url: None,
        )
    assert exc_stopped.value.code is ErrorCode.CHROME_NOT_RUNNING

    with pytest.raises(GeminiWebError) as exc_disabled:
        resolve_cdp_endpoint(
            settings,
            chrome_running_check=lambda: True,
            http_probe=lambda _url: None,
        )
    assert exc_disabled.value.code is ErrorCode.CDP_NOT_ENABLED


def test_resolve_cdp_malformed_active_port_falls_back_or_errors(tmp_path):
    port_file = tmp_path / "DevToolsActivePort"
    port_file.write_text("not-a-port\n", encoding="utf-8")
    settings = _make_settings(tmp_path, devtools_active_port_path=port_file)
    with pytest.raises(GeminiWebError) as exc:
        resolve_cdp_endpoint(
            settings,
            chrome_running_check=lambda: True,
            http_probe=lambda _url: None,
        )
    assert exc.value.code is ErrorCode.CDP_NOT_ENABLED


async def test_chrome_session_handshake_timeout_maps_to_cdp_permission_required(
    tmp_path, monkeypatch
):
    port_file = tmp_path / "DevToolsActivePort"
    port_file.write_text("9222\n/devtools/browser/uuid-1\n", encoding="utf-8")
    settings = _make_settings(tmp_path, devtools_active_port_path=port_file)

    fake_playwright = MagicMock()
    fake_playwright.chromium.connect_over_cdp = AsyncMock(
        side_effect=asyncio.TimeoutError("handshake timed out")
    )
    fake_cm = MagicMock()
    fake_cm.start = AsyncMock(return_value=fake_playwright)
    fake_playwright.stop = AsyncMock()

    monkeypatch.setattr("gemini_web_video.cdp.async_playwright", lambda: fake_cm)

    session = ChromeSession(settings, connect_timeout_sec=0.1)
    with pytest.raises(GeminiWebError) as exc:
        async with session:
            pass
    assert exc.value.code is ErrorCode.CDP_PERMISSION_REQUIRED
    fake_playwright.stop.assert_awaited_once()


async def test_chrome_session_playwright_timeout_maps_to_cdp_permission_required(
    tmp_path, monkeypatch
):
    port_file = tmp_path / "DevToolsActivePort"
    port_file.write_text("9222\n/devtools/browser/uuid-1\n", encoding="utf-8")
    settings = _make_settings(tmp_path, devtools_active_port_path=port_file)

    fake_playwright = MagicMock()
    fake_playwright.chromium.connect_over_cdp = AsyncMock(
        side_effect=PlaywrightTimeoutError("Timeout 30000ms exceeded.")
    )
    fake_cm = MagicMock()
    fake_cm.start = AsyncMock(return_value=fake_playwright)
    fake_playwright.stop = AsyncMock()

    monkeypatch.setattr("gemini_web_video.cdp.async_playwright", lambda: fake_cm)

    session = ChromeSession(settings, connect_timeout_sec=0.1)
    with pytest.raises(GeminiWebError) as exc:
        async with session:
            pass
    assert exc.value.code is ErrorCode.CDP_PERMISSION_REQUIRED
    fake_playwright.stop.assert_awaited_once()


async def test_stale_active_port_with_stopped_chrome_maps_econnrefused_to_chrome_not_running(
    tmp_path, monkeypatch
):
    port_file = tmp_path / "DevToolsActivePort"
    port_file.write_text("9222\n/devtools/browser/stale-uuid\n", encoding="utf-8")
    settings = _make_settings(tmp_path, devtools_active_port_path=port_file)

    fake_playwright = MagicMock()
    fake_playwright.chromium.connect_over_cdp = AsyncMock(
        side_effect=RuntimeError("connect ECONNREFUSED 127.0.0.1:9222")
    )
    fake_cm = MagicMock()
    fake_cm.start = AsyncMock(return_value=fake_playwright)
    fake_playwright.stop = AsyncMock()

    monkeypatch.setattr("gemini_web_video.cdp.async_playwright", lambda: fake_cm)
    monkeypatch.setattr("gemini_web_video.cdp._default_chrome_running_check", lambda: False)

    session = ChromeSession(settings, connect_timeout_sec=0.5)
    with pytest.raises(GeminiWebError) as exc:
        async with session:
            pass
    assert exc.value.code is ErrorCode.CHROME_NOT_RUNNING
    fake_playwright.stop.assert_awaited_once()


async def test_chrome_session_reuses_matching_tab_or_creates_new_without_close(
    tmp_path, monkeypatch
):
    port_file = tmp_path / "DevToolsActivePort"
    port_file.write_text("9222\n/devtools/browser/uuid-1\n", encoding="utf-8")
    settings = _make_settings(tmp_path, devtools_active_port_path=port_file)

    existing_page = MagicMock()
    existing_page.url = "https://gemini.google.com/app/conv999"
    existing_page.is_closed.return_value = False
    existing_page.bring_to_front = AsyncMock()

    new_page = MagicMock()
    new_page.url = "about:blank"
    new_page.is_closed.return_value = False
    new_page.bring_to_front = AsyncMock()

    fake_context = MagicMock()
    fake_context.pages = [existing_page]
    fake_context.new_page = AsyncMock(return_value=new_page)

    fake_browser = MagicMock()
    fake_browser.contexts = [fake_context]
    fake_browser.close = AsyncMock()

    fake_playwright = MagicMock()
    fake_playwright.chromium.connect_over_cdp = AsyncMock(return_value=fake_browser)
    fake_playwright.stop = AsyncMock()

    fake_cm = MagicMock()
    fake_cm.start = AsyncMock(return_value=fake_playwright)
    monkeypatch.setattr("gemini_web_video.cdp.async_playwright", lambda: fake_cm)

    async with ChromeSession(settings) as session:
        page1, _ = await session.acquire_gemini_page(
            conversation_url="https://gemini.google.com/app/conv999"
        )
        assert page1 is existing_page
        existing_page.bring_to_front.assert_not_awaited()

        page2, _ = await session.acquire_gemini_page(conversation_url=None)
        assert page2 is new_page
        new_page.bring_to_front.assert_not_awaited()

    fake_browser.close.assert_not_awaited()
    fake_playwright.stop.assert_awaited_once()
