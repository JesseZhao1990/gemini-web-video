"""CDP endpoint discovery and Playwright tab session over running Chrome."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
from types import TracebackType
from typing import Any, Callable
import urllib.error
import urllib.request

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)

from gemini_web_video.config import Settings
from gemini_web_video.errors import ErrorCode, GeminiWebError


def _default_chrome_running_check() -> bool:
    proc = subprocess.run(
        ["pgrep", "-x", "Google Chrome"],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def _default_http_probe(base_url: str) -> str | None:
    url = f"{base_url.rstrip('/')}/json/version"
    try:
        with urllib.request.urlopen(url, timeout=1.5) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            if not raw:
                return None
            payload = json.loads(raw)
            ws_url = payload.get("webSocketDebuggerUrl")
            return str(ws_url) if ws_url else None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        return None


def _parse_devtools_active_port(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(lines) < 2:
            return None
        port = int(lines[0])
        ws_path = lines[1]
        if not (1 <= port <= 65535) or not ws_path.startswith("/devtools/"):
            return None
        return f"ws://127.0.0.1:{port}{ws_path}"
    except (OSError, ValueError):
        return None


def resolve_cdp_endpoint(
    settings: Settings,
    chrome_running_check: Callable[[], bool] | None = None,
    http_probe: Callable[[str], str | None] | None = None,
) -> str:
    """Resolve Chrome CDP WebSocket/HTTP endpoint using DevToolsActivePort first."""
    if settings.cdp_url_override:
        return settings.cdp_url_override

    ws_from_file = _parse_devtools_active_port(settings.devtools_active_port_path)
    if ws_from_file:
        return ws_from_file

    probe = http_probe or _default_http_probe
    ws_from_http = probe(settings.cdp_http_fallback_url)
    if ws_from_http:
        return ws_from_http

    is_running = chrome_running_check or _default_chrome_running_check
    if not is_running():
        raise GeminiWebError(
            ErrorCode.CHROME_NOT_RUNNING,
            "Google Chrome is not running. Start Chrome, log into gemini.google.com, and retry.",
        )

    raise GeminiWebError(
        ErrorCode.CDP_NOT_ENABLED,
        (
            "Google Chrome is running without an accessible CDP endpoint. "
            "Enable remote debugging in chrome://inspect/#remote-debugging (or launch Chrome with "
            "--remote-debugging-port=9222) and retry."
        ),
        details={"devtools_active_port": str(settings.devtools_active_port_path)},
    )


async def _get_target_id(context: BrowserContext, page: Page) -> str:
    try:
        cdp = await context.new_cdp_session(page)
        try:
            info = await cdp.send("Target.getTargetInfo")
            target_id = info.get("targetInfo", {}).get("targetId")
            if target_id:
                return str(target_id)
        finally:
            await cdp.detach()
    except Exception:
        pass
    return f"page-{id(page)}"


class ChromeSession:
    """Async context manager attaching Playwright to the user's running Chrome."""

    def __init__(self, settings: Settings, connect_timeout_sec: float = 25.0) -> None:
        self.settings = settings
        self.connect_timeout_sec = connect_timeout_sec
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self.endpoint: str | None = None

    async def __aenter__(self) -> ChromeSession:
        endpoint = resolve_cdp_endpoint(self.settings)
        self.endpoint = endpoint
        pw = await async_playwright().start()
        self._playwright = pw
        try:
            self._browser = await asyncio.wait_for(
                pw.chromium.connect_over_cdp(
                    endpoint,
                    timeout=self.connect_timeout_sec * 1000,
                ),
                timeout=self.connect_timeout_sec + 1.0,
            )
        except (asyncio.TimeoutError, TimeoutError, PlaywrightTimeoutError) as exc:
            await self._cleanup()
            raise GeminiWebError(
                ErrorCode.CDP_PERMISSION_REQUIRED,
                (
                    "Timed out connecting to Chrome CDP. Check Google Chrome for an "
                    "'Allow remote debugging?' prompt and approve it, then retry."
                ),
                details={"endpoint": endpoint},
            ) from exc
        except Exception as exc:
            msg = str(exc)
            await self._cleanup()
            lowered = msg.lower()
            if "refused" in lowered or "econnrefused" in lowered:
                if (
                    self.settings.cdp_url_override is None
                    and not _default_chrome_running_check()
                ):
                    raise GeminiWebError(
                        ErrorCode.CHROME_NOT_RUNNING,
                        "Google Chrome is not running (found stale DevToolsActivePort). Start Chrome and retry.",
                        details={"endpoint": endpoint},
                    ) from exc
                raise GeminiWebError(
                    ErrorCode.CDP_NOT_ENABLED,
                    f"Chrome refused CDP connection at {endpoint}: {msg}",
                    details={"endpoint": endpoint},
                ) from exc
            if any(
                tok in lowered
                for tok in ("403", "permission", "denied", "rejected", "unauthorized")
            ):
                raise GeminiWebError(
                    ErrorCode.CDP_PERMISSION_REQUIRED,
                    f"Chrome denied remote debugging access: {msg}",
                    details={"endpoint": endpoint},
                ) from exc
            raise GeminiWebError(
                ErrorCode.CDP_NOT_ENABLED,
                f"Failed to attach to Chrome CDP ({endpoint}): {msg}",
                details={"endpoint": endpoint},
            ) from exc
        return self

    async def _cleanup(self) -> None:
        # Never call browser.close() on an attached user Chrome instance; stop() only detaches.
        self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            finally:
                self._playwright = None

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._cleanup()

    @property
    def default_context(self) -> BrowserContext:
        if self._browser is None or not self._browser.contexts:
            raise GeminiWebError(
                ErrorCode.CDP_NOT_ENABLED,
                "Connected Chrome exposed no default browser context.",
            )
        return self._browser.contexts[0]

    async def acquire_gemini_page(
        self, conversation_url: str | None = None
    ) -> tuple[Page, str]:
        """Locate an existing tab matching conversation_url or open a background tab."""
        context = self.default_context
        if conversation_url:
            target_prefix = conversation_url.split("?")[0].rstrip("/")
            for page in context.pages:
                if page.is_closed():
                    continue
                current = (page.url or "").split("?")[0].rstrip("/")
                if current == target_prefix or (
                    "/app/" in target_prefix and target_prefix in current
                ):
                    target_id = await _get_target_id(context, page)
                    return page, target_id

        page = await context.new_page()
        target_id = await _get_target_id(context, page)
        return page, target_id
