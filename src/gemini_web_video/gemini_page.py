"""Playwright page driver for https://gemini.google.com/app video generation."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any

from playwright.async_api import (
    Error as PlaywrightError,
    Locator,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)

from gemini_web_video.config import Settings, load_settings
from gemini_web_video.errors import ErrorCode, GeminiWebError, JobStatus
from gemini_web_video.selectors import SelectorConfig


@dataclass(frozen=True)
class SubmitResult:
    """Result from submitting a video prompt on gemini.google.com."""

    conversation_url: str | None
    status: JobStatus
    error_code: ErrorCode | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class PollResult:
    """Observed state of an in-flight or finished video turn."""

    status: JobStatus
    conversation_url: str | None = None
    video_src: str | None = None
    error_code: ErrorCode | None = None
    error_message: str | None = None


class GeminiPageDriver:
    """Encapsulates DOM interactions and video download on gemini.google.com/app."""

    def __init__(
        self,
        page: Page,
        selectors: SelectorConfig,
        settings: Settings | None = None,
    ) -> None:
        self.page = page
        self.selectors = selectors
        self.settings = settings or load_settings()

    async def _find_first(
        self,
        candidates: list[str],
        *,
        visible: bool = True,
        pick_last: bool = False,
    ) -> tuple[Locator | None, str | None]:
        for sel in candidates:
            loc = self.page.locator(sel)
            try:
                count = await loc.count()
            except Exception:
                continue
            if count <= 0:
                continue
            target = loc.last if pick_last else loc.first
            if not visible:
                return target, sel
            try:
                if await target.is_visible():
                    return target, sel
            except Exception:
                continue
        return None, None

    async def _capture_diagnostic(self, stage: str) -> dict[str, str]:
        logs_dir = self.settings.logs_dir
        logs_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        html_path = logs_dir / f"diag_{stage}_{stamp}.html"
        png_path = logs_dir / f"diag_{stage}_{stamp}.png"

        try:
            html = await self.page.content()
        except Exception as exc:
            html = f"<!-- failed to capture HTML: {exc} -->"
        html_path.write_text(html, encoding="utf-8")

        try:
            await self.page.screenshot(path=str(png_path), full_page=False)
        except Exception:
            pass

        return {
            "stage": stage,
            "diagnostic_html": str(html_path),
            "diagnostic_png": str(png_path),
            "url": str(self.page.url or ""),
        }

    async def _require(
        self,
        candidates: list[str],
        stage: str,
        *,
        visible: bool = True,
        timeout_sec: float = 8.0,
    ) -> Locator:
        deadline = asyncio.get_running_loop().time() + timeout_sec
        while True:
            loc, _ = await self._find_first(candidates, visible=visible)
            if loc is not None:
                return loc
            if asyncio.get_running_loop().time() >= deadline:
                details = await self._capture_diagnostic(stage)
                details["candidates"] = candidates
                raise GeminiWebError(
                    ErrorCode.UI_SELECTOR_MISMATCH,
                    f"Could not find Gemini Web UI element for {stage}; saved diagnostics to {details['diagnostic_html']}.",
                    details=details,
                )
            await asyncio.sleep(0.3)

    async def _detect_auth_or_captcha(self) -> tuple[ErrorCode, str] | None:
        url = (self.page.url or "").lower()
        if "accounts.google.com" in url:
            return (
                ErrorCode.NOT_LOGGED_IN,
                "Google redirected to Sign-In; log into gemini.google.com in Chrome and retry.",
            )
        if "/sorry/" in url:
            return (
                ErrorCode.NEED_CAPTCHA,
                "Google triggered an anti-bot verification page; complete it in Chrome and retry.",
            )

        captcha_loc, _ = await self._find_first(self.selectors.captcha_markers, visible=True)
        if captcha_loc is not None:
            return (
                ErrorCode.NEED_CAPTCHA,
                "CAPTCHA detected on Gemini Web; solve it manually in Chrome and retry.",
            )

        signin_loc, _ = await self._find_first(self.selectors.sign_in_markers, visible=True)
        if signin_loc is not None:
            return (
                ErrorCode.NOT_LOGGED_IN,
                "Gemini Web is not logged in; sign in inside Chrome and retry.",
            )
        return None

    async def check_ready(self, *, navigate: bool = False) -> dict[str, Any]:
        """Inspect current or fresh Gemini Web page readiness without submitting."""
        try:
            if navigate or "gemini.google.com" not in (self.page.url or ""):
                await self.page.goto(
                    self.settings.gemini_url, wait_until="domcontentloaded", timeout=30_000
                )
                await asyncio.sleep(2.0)

            auth_issue = await self._detect_auth_or_captcha()
        except (PlaywrightTimeoutError, PlaywrightError) as exc:
            details = await self._capture_diagnostic("check_ready_playwright_error")
            return {
                "ready": False,
                "url": self.page.url,
                "error_code": ErrorCode.UI_SELECTOR_MISMATCH.value,
                "error_message": f"Playwright error while checking Gemini readiness: {exc}",
                "details": details,
                "capabilities": self.selectors.capabilities.model_dump(),
            }
        if auth_issue:
            code, msg = auth_issue
            return {
                "ready": False,
                "url": self.page.url,
                "error_code": code.value,
                "error_message": msg,
                "capabilities": self.selectors.capabilities.model_dump(),
            }

        composer, _ = await self._find_first(self.selectors.composer, visible=True)
        if composer is None:
            details = await self._capture_diagnostic("check_ready_composer")
            return {
                "ready": False,
                "url": self.page.url,
                "error_code": ErrorCode.UI_SELECTOR_MISMATCH.value,
                "error_message": f"Gemini composer not found; diagnostics saved to {details['diagnostic_html']}",
                "details": details,
                "capabilities": self.selectors.capabilities.model_dump(),
            }

        return {
            "ready": True,
            "url": self.page.url,
            "capabilities": self.selectors.capabilities.model_dump(),
        }

    async def _ensure_video_mode(self) -> None:
        active_chip, _ = await self._find_first(
            self.selectors.video_tool_active_chip, visible=True
        )
        if active_chip is not None:
            return

        tools_btn = await self._require(
            self.selectors.tools_menu_button, "tools_menu_button", timeout_sec=8.0
        )
        await tools_btn.click()
        await asyncio.sleep(0.5)

        vid_item = await self._require(
            self.selectors.video_tool_item, "video_tool_item", timeout_sec=5.0
        )
        await vid_item.click()
        await self._require(
            self.selectors.video_tool_active_chip,
            "video_tool_active_chip",
            timeout_sec=8.0,
        )

    async def _ensure_conversation_page(self, conversation_url: str | None) -> bool:
        if not conversation_url:
            return False
        want_base = conversation_url.split("?")[0].rstrip("/")
        curr_base = (self.page.url or "").split("?")[0].rstrip("/")
        if want_base and (curr_base == want_base or curr_base.startswith(want_base + "/")):
            return False
        await self.page.goto(
            conversation_url, wait_until="domcontentloaded", timeout=30_000
        )
        await asyncio.sleep(2.0)
        return True

    async def _apply_aspect_ratio(
        self, aspect_ratio: str, *, timeout_sec: float = 2.0
    ) -> None:
        deadline = asyncio.get_running_loop().time() + timeout_sec
        ar_btn: Locator | None = None
        while True:
            ar_btn, _ = await self._find_first(
                self.selectors.aspect_ratio_button, visible=True
            )
            if ar_btn is not None or asyncio.get_running_loop().time() >= deadline:
                break
            await asyncio.sleep(0.2)

        if ar_btn is None:
            raise GeminiWebError(
                ErrorCode.UNSUPPORTED_PARAMETER,
                (
                    f"Requested aspect_ratio={aspect_ratio!r}, but no aspect-ratio button is "
                    "available in the current Gemini Web video UI."
                ),
                details={"parameter": "aspect_ratio", "aspect_ratio": aspect_ratio},
            )
        current_label = (await ar_btn.get_attribute("aria-label")) or ""
        try:
            current_text = (await ar_btn.inner_text()) or ""
        except Exception:
            current_text = ""
        if aspect_ratio in current_label or aspect_ratio in current_text:
            return

        await ar_btn.click()
        option_candidates = self.selectors.aspect_ratio_controls.get(aspect_ratio) or []
        opt_deadline = asyncio.get_running_loop().time() + timeout_sec
        option_loc: Locator | None = None
        while True:
            option_loc, _ = await self._find_first(option_candidates, visible=True)
            if option_loc is not None or asyncio.get_running_loop().time() >= opt_deadline:
                break
            await asyncio.sleep(0.2)

        if option_loc is None:
            await self.page.keyboard.press("Escape")
            raise GeminiWebError(
                ErrorCode.UNSUPPORTED_PARAMETER,
                f"Aspect ratio {aspect_ratio!r} option is not present in Gemini Web UI.",
                details={"parameter": "aspect_ratio", "aspect_ratio": aspect_ratio},
            )
        await option_loc.click()
        await asyncio.sleep(0.4)

    async def _upload_ref_images(
        self, ref_images: list[Path], *, timeout_sec: float = 20.0
    ) -> None:
        file_input, _ = await self._find_first(self.selectors.file_input, visible=False)
        if file_input is None:
            menu_btn = await self._require(
                self.selectors.upload_menu_button, "upload_menu_button", timeout_sec=6.0
            )
            await menu_btn.click()
            await asyncio.sleep(0.5)
            file_input, _ = await self._find_first(
                self.selectors.file_input, visible=False
            )
            await self.page.keyboard.press("Escape")
            await asyncio.sleep(0.2)

        if file_input is None:
            raise GeminiWebError(
                ErrorCode.UNSUPPORTED_PARAMETER,
                "Gemini Web video UI exposed no file upload input for reference images.",
                details={"parameter": "ref_images"},
            )

        try:
            await file_input.set_input_files([str(p) for p in ref_images])
        except PlaywrightError as exc:
            msg = str(exc)
            if "multiple" in msg.lower():
                raise GeminiWebError(
                    ErrorCode.UNSUPPORTED_PARAMETER,
                    f"Gemini Web file input rejected multiple reference images: {msg}",
                    details={"parameter": "ref_images", "count": len(ref_images)},
                ) from exc
            details = await self._capture_diagnostic("upload_set_input_files")
            raise GeminiWebError(
                ErrorCode.UI_SELECTOR_MISMATCH,
                f"Failed to attach reference images via file input: {msg}",
                details=details,
            ) from exc

        alert_selectors = (
            "[role='alert']",
            "mat-snack-bar-container",
            "[aria-live='assertive']",
            ".error-message",
        )
        deadline = asyncio.get_running_loop().time() + timeout_sec
        while asyncio.get_running_loop().time() < deadline:
            for alert_sel in alert_selectors:
                loc = self.page.locator(alert_sel)
                try:
                    cnt = await loc.count()
                except Exception:
                    cnt = 0
                if cnt > 0:
                    for idx in range(cnt):
                        try:
                            text = (await loc.nth(idx).inner_text()).lower()
                        except Exception:
                            continue
                        for marker in (
                            "maximum",
                            "too many",
                            "最多",
                            "超出限制",
                            "unsupported",
                        ):
                            if marker in text:
                                raise GeminiWebError(
                                    ErrorCode.UNSUPPORTED_PARAMETER,
                                    f"Gemini Web rejected uploaded reference images ({marker}).",
                                    details={
                                        "parameter": "ref_images",
                                        "count": len(ref_images),
                                        "alert": text[:200],
                                    },
                                )
            for sel in self.selectors.attachment_preview:
                try:
                    if await self.page.locator(sel).count() >= len(ref_images):
                        return
                except Exception:
                    continue
            await asyncio.sleep(0.1 if timeout_sec < 1.0 else 0.5)

        details = await self._capture_diagnostic("upload_ref_images_timeout")
        raise GeminiWebError(
            ErrorCode.UI_SELECTOR_MISMATCH,
            (
                f"Timed out waiting for {len(ref_images)} reference image preview(s) to attach; "
                f"saved diagnostics to {details['diagnostic_html']}."
            ),
            details=details,
        )

    async def submit(
        self,
        *,
        prompt: str,
        ref_images: list[Path],
        aspect_ratio: str | None,
        new_chat: bool,
    ) -> SubmitResult:
        """Open Gemini app, configure video mode/ratio/attachments, and submit prompt."""
        try:
            current_url = self.page.url or ""
            if "gemini.google.com" not in current_url or (new_chat and "/app/" in current_url):
                await self.page.goto(
                    self.settings.gemini_url, wait_until="domcontentloaded", timeout=30_000
                )
                await asyncio.sleep(2.0)

            auth_issue = await self._detect_auth_or_captcha()
            if auth_issue:
                code, msg = auth_issue
                raise GeminiWebError(code, msg)

            composer = await self._require(
                self.selectors.composer, "composer", timeout_sec=10.0
            )
            await self._ensure_video_mode()

            if aspect_ratio is not None:
                await self._apply_aspect_ratio(aspect_ratio)

            if ref_images:
                await self._upload_ref_images(ref_images)

            await composer.click()
            await composer.fill(prompt)
            try:
                filled = (await composer.inner_text()).strip()
            except Exception:
                filled = ""
            if not filled:
                await self.page.keyboard.insert_text(prompt)

            send_btn = await self._require(
                self.selectors.send_button, "send_button", timeout_sec=6.0
            )
            await send_btn.click()

            deadline = asyncio.get_running_loop().time() + 15.0
            while asyncio.get_running_loop().time() < deadline:
                auth_issue = await self._detect_auth_or_captcha()
                if auth_issue:
                    code, msg = auth_issue
                    return SubmitResult(
                        conversation_url=self.page.url,
                        status=JobStatus.NEED_USER_ACTION,
                        error_code=code,
                        error_message=msg,
                    )
                url_now = self.page.url or ""
                gen_loc, _ = await self._find_first(
                    self.selectors.generating_markers, visible=True
                )
                if "/app/" in url_now and url_now.rstrip("/") != self.settings.gemini_url.rstrip("/"):
                    if gen_loc is not None:
                        return SubmitResult(
                            conversation_url=url_now,
                            status=JobStatus.GENERATING,
                        )
                await asyncio.sleep(0.5)

            return SubmitResult(
                conversation_url=self.page.url,
                status=JobStatus.GENERATING,
            )
        except GeminiWebError:
            raise
        except (PlaywrightTimeoutError, PlaywrightError) as exc:
            details = await self._capture_diagnostic("submit_playwright_error")
            raise GeminiWebError(
                ErrorCode.UI_SELECTOR_MISMATCH,
                f"Playwright error during Gemini Web submit: {exc}",
                details=details,
            ) from exc

    async def _latest_response_text(self) -> str:
        for sel in ("model-response", ".response-container", "message-content"):
            loc = self.page.locator(sel)
            try:
                if await loc.count() > 0:
                    return (await loc.last.inner_text()).strip()
            except Exception:
                continue
        try:
            return (await self.page.locator("body").inner_text()).strip()
        except Exception:
            return ""

    async def inspect_generation(self, conversation_url: str | None) -> PollResult:
        """Inspect the active or saved Gemini conversation for video completion or failure."""
        try:
            await self._ensure_conversation_page(conversation_url)
        except (PlaywrightTimeoutError, PlaywrightError) as exc:
            details = await self._capture_diagnostic("inspect_navigation_error")
            raise GeminiWebError(
                ErrorCode.UI_SELECTOR_MISMATCH,
                f"Failed navigating to conversation for poll: {exc}",
                details=details,
            ) from exc

        auth_issue = await self._detect_auth_or_captcha()
        if auth_issue:
            code, msg = auth_issue
            return PollResult(
                status=JobStatus.NEED_USER_ACTION,
                conversation_url=self.page.url,
                error_code=code,
                error_message=msg,
            )

        latest_text = await self._latest_response_text()
        lowered = latest_text.lower()
        for pat in self.selectors.quota_patterns:
            if pat.lower() in lowered:
                return PollResult(
                    status=JobStatus.FAILED,
                    conversation_url=self.page.url,
                    error_code=ErrorCode.QUOTA_EXCEEDED,
                    error_message=f"Gemini Web video quota exceeded: {latest_text[:240]}",
                )
        for pat in self.selectors.safety_patterns:
            if pat.lower() in lowered:
                return PollResult(
                    status=JobStatus.FAILED,
                    conversation_url=self.page.url,
                    error_code=ErrorCode.SAFETY_BLOCKED,
                    error_message=f"Gemini Web refused video generation: {latest_text[:240]}",
                )

        gen_loc, _ = await self._find_first(self.selectors.generating_markers, visible=True)
        if gen_loc is not None:
            return PollResult(
                status=JobStatus.GENERATING,
                conversation_url=self.page.url,
            )

        video_src = await self._extract_video_src()
        dl_btn, _ = await self._find_first(
            self.selectors.download_video_button, visible=True, pick_last=True
        )
        if video_src or dl_btn is not None:
            return PollResult(
                status=JobStatus.READY,
                conversation_url=self.page.url,
                video_src=video_src,
            )

        return PollResult(
            status=JobStatus.GENERATING,
            conversation_url=self.page.url,
        )

    async def _extract_video_src(self) -> str | None:
        try:
            src = await self.page.evaluate(
                """() => {
                  const vids = Array.from(document.querySelectorAll('video'));
                  if (!vids.length) return null;
                  const last = vids[vids.length - 1];
                  if (last.currentSrc) return last.currentSrc;
                  if (last.src) return last.src;
                  const source = last.querySelector('source[src]');
                  return source ? source.src : null;
                }"""
            )
            return str(src) if src else None
        except Exception:
            return None

    async def download_video(
        self,
        output_path: Path,
        *,
        conversation_url: str | None = None,
    ) -> str | None:
        """Download generated video via native download button or authenticated fetch."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_part = output_path.with_name(f".{output_path.name}.part")
        tmp_part.unlink(missing_ok=True)
        video_src: str | None = None

        try:
            navigated = await self._ensure_conversation_page(conversation_url)
            if navigated:
                wait_deadline = asyncio.get_running_loop().time() + 6.0
                while asyncio.get_running_loop().time() < wait_deadline:
                    dl_probe, _ = await self._find_first(
                        self.selectors.download_video_button, visible=True, pick_last=True
                    )
                    src_probe = await self._extract_video_src()
                    if dl_probe is not None or src_probe:
                        break
                    await asyncio.sleep(0.4)

            video_src = await self._extract_video_src()
            dl_btn, _ = await self._find_first(
                self.selectors.download_video_button, visible=True, pick_last=True
            )
            if dl_btn is not None:
                try:
                    async with self.page.expect_download(timeout=45_000) as dl_info:
                        await dl_btn.click()
                    download = await dl_info.value
                    await download.save_as(str(tmp_part))
                    os.replace(tmp_part, output_path)
                    return video_src
                except Exception:
                    tmp_part.unlink(missing_ok=True)

            if video_src:
                if video_src.startswith("http"):
                    resp = await self.page.context.request.get(video_src, timeout=60_000)
                    if resp.ok:
                        data = await resp.body()
                        if data:
                            tmp_part.write_bytes(data)
                            os.replace(tmp_part, output_path)
                            return video_src

                b64_data = await self.page.evaluate(
                    """async (url) => {
                      const resp = await fetch(url, { credentials: 'include' });
                      if (!resp.ok) throw new Error('HTTP ' + resp.status);
                      const buf = await resp.arrayBuffer();
                      const bytes = new Uint8Array(buf);
                      let bin = '';
                      const chunk = 0x8000;
                      for (let i = 0; i < bytes.length; i += chunk) {
                        bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
                      }
                      return btoa(bin);
                    }""",
                    video_src,
                )
                if b64_data:
                    tmp_part.write_bytes(base64.b64decode(b64_data))
                    os.replace(tmp_part, output_path)
                    return video_src

            raise GeminiWebError(
                ErrorCode.DOWNLOAD_FAILED,
                "Could not locate a download button or video stream URL on the Gemini response.",
                details={"url": self.page.url, "video_src": video_src},
            )
        except GeminiWebError:
            raise
        except Exception as exc:
            raise GeminiWebError(
                ErrorCode.DOWNLOAD_FAILED,
                f"Failed to download video from Gemini Web: {exc}",
                details={"url": self.page.url, "video_src": video_src},
            ) from exc
        finally:
            tmp_part.unlink(missing_ok=True)
