"""Core async workflow service coordinating CDP, locking, jobs, and media checks."""

from __future__ import annotations

import asyncio
from pathlib import Path
import time
from typing import Any, Callable

from gemini_web_video.cdp import ChromeSession, resolve_cdp_endpoint
from gemini_web_video.config import Settings, load_settings
from gemini_web_video.errors import ErrorCode, GeminiWebError, JobStatus
from gemini_web_video.gemini_page import GeminiPageDriver
from gemini_web_video.jobs import JobRecord, JobStore, MediaInfo
from gemini_web_video.locking import BrowserLock
from gemini_web_video.media import verify_video_file
from gemini_web_video.selectors import (
    SelectorConfig,
    load_selector_config,
    validate_submission_params,
)


class GeminiVideoService:
    """High-level orchestration API shared by MCP, CLI, and Python callers."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        session_factory: Callable[[Settings], Any] = ChromeSession,
        driver_factory: Callable[[Any, SelectorConfig, Settings], Any] = GeminiPageDriver,
    ) -> None:
        self.settings = settings or load_settings()
        self.jobs = JobStore(self.settings.jobs_dir)
        self._session_factory = session_factory
        self._driver_factory = driver_factory

    def _selectors(self) -> SelectorConfig:
        return load_selector_config(self.settings)

    async def status(self) -> dict[str, Any]:
        """Inspect Chrome CDP readiness, login status, capabilities, and recent jobs."""
        selectors = self._selectors()
        recent = [j.model_dump(mode="json") for j in self.jobs.list_recent(limit=5)]
        try:
            endpoint = resolve_cdp_endpoint(self.settings)
        except GeminiWebError as exc:
            return {
                "ok": False,
                "ready": False,
                **exc.to_dict(),
                "capabilities": selectors.capabilities.model_dump(),
                "recent_jobs": recent,
            }

        try:
            async with BrowserLock(self.settings.lock_path, timeout_sec=5.0):
                async with self._session_factory(self.settings) as session:
                    existing = next(
                        (
                            p
                            for p in session.default_context.pages
                            if not p.is_closed() and "gemini.google.com" in (p.url or "")
                        ),
                        None,
                    )
                    if existing is not None:
                        page = existing
                        driver = self._driver_factory(page, selectors, self.settings)
                        readiness = await driver.check_ready(navigate=False)
                    else:
                        page, _ = await session.acquire_gemini_page(conversation_url=None)
                        try:
                            driver = self._driver_factory(page, selectors, self.settings)
                            readiness = await driver.check_ready(navigate=True)
                        finally:
                            if not page.is_closed():
                                await page.close()
        except GeminiWebError as exc:
            return {
                "ok": False,
                "ready": False,
                "cdp_endpoint": endpoint,
                **exc.to_dict(),
                "capabilities": selectors.capabilities.model_dump(),
                "recent_jobs": recent,
            }

        return {
            "ok": bool(readiness.get("ready")),
            "cdp_endpoint": endpoint,
            **readiness,
            "recent_jobs": recent,
        }

    async def submit_video(
        self,
        *,
        prompt: str,
        ref_images: list[str | Path] | None = None,
        aspect_ratio: str | None = None,
        new_chat: bool = True,
        lock_timeout_sec: float = 15.0,
    ) -> JobRecord:
        """Validate params strictly, submit video job on Gemini Web, and persist job state."""
        selectors = self._selectors()
        ref_paths = [Path(p).expanduser() for p in (ref_images or [])]
        validate_submission_params(
            aspect_ratio=aspect_ratio,
            ref_images=ref_paths,
            caps=selectors.capabilities,
        )

        record = self.jobs.create(
            prompt=prompt,
            ref_images=[str(p) for p in ref_paths],
            aspect_ratio=aspect_ratio,
            new_chat=new_chat,
            status=JobStatus.SUBMITTING,
        )

        try:
            async with BrowserLock(self.settings.lock_path, timeout_sec=lock_timeout_sec):
                async with self._session_factory(self.settings) as session:
                    page, target_id = await session.acquire_gemini_page(
                        conversation_url=None
                    )
                    driver = self._driver_factory(page, selectors, self.settings)
                    res = await driver.submit(
                        prompt=prompt,
                        ref_images=ref_paths,
                        aspect_ratio=aspect_ratio,
                        new_chat=new_chat,
                    )
                    return self.jobs.update(
                        record.job_id,
                        status=res.status,
                        conversation_url=res.conversation_url,
                        target_id=target_id,
                        error_code=res.error_code,
                        error_message=res.error_message,
                    )
        except GeminiWebError as exc:
            next_status = (
                JobStatus.NEED_USER_ACTION
                if exc.code
                in (
                    ErrorCode.NOT_LOGGED_IN,
                    ErrorCode.NEED_CAPTCHA,
                    ErrorCode.CDP_PERMISSION_REQUIRED,
                )
                else JobStatus.FAILED
            )
            self.jobs.update(
                record.job_id,
                status=next_status,
                error_code=exc.code,
                error_message=exc.message,
            )
            raise
        except Exception as exc:
            self.jobs.update(
                record.job_id,
                status=JobStatus.FAILED,
                error_code=ErrorCode.UI_SELECTOR_MISMATCH,
                error_message=f"Unexpected error during submit: {exc}",
            )
            raise GeminiWebError(
                ErrorCode.UI_SELECTOR_MISMATCH,
                f"Unexpected error during submit: {exc}",
                details={"job_id": record.job_id, "exception_type": type(exc).__name__},
            ) from exc

    async def poll_video(
        self,
        job_id: str,
        wait_seconds: int = 20,
        *,
        lock_timeout_sec: float = 15.0,
    ) -> JobRecord:
        """Poll a submitted job for up to wait_seconds without holding BrowserLock while sleeping."""
        job = self.jobs.get(job_id)
        if job.status in (JobStatus.COMPLETED, JobStatus.READY):
            return job

        wait_budget = max(0, wait_seconds)
        deadline = time.monotonic() + wait_budget
        selectors = self._selectors()

        try:
            async with self._session_factory(self.settings) as session:
                page: Any = None
                target_id: str | None = None
                driver: Any = None
                while True:
                    async with BrowserLock(
                        self.settings.lock_path, timeout_sec=lock_timeout_sec
                    ):
                        if page is None:
                            page, target_id = await session.acquire_gemini_page(
                                conversation_url=job.conversation_url
                            )
                            driver = self._driver_factory(page, selectors, self.settings)
                        res = await driver.inspect_generation(job.conversation_url)
                        job = self.jobs.update(
                            job_id,
                            status=res.status,
                            conversation_url=res.conversation_url or job.conversation_url,
                            target_id=target_id,
                            video_src=res.video_src or job.video_src,
                            error_code=res.error_code,
                            error_message=res.error_message,
                        )
                    if res.status in (
                        JobStatus.READY,
                        JobStatus.FAILED,
                        JobStatus.NEED_USER_ACTION,
                    ):
                        return job
                    if time.monotonic() >= deadline:
                        return job
                    await asyncio.sleep(min(2.0, max(0.2, deadline - time.monotonic())))
        except GeminiWebError as exc:
            self.jobs.update(
                job_id,
                status=(
                    JobStatus.NEED_USER_ACTION
                    if exc.code
                    in (
                        ErrorCode.NOT_LOGGED_IN,
                        ErrorCode.NEED_CAPTCHA,
                        ErrorCode.CDP_PERMISSION_REQUIRED,
                    )
                    else job.status
                ),
                error_code=exc.code,
                error_message=exc.message,
            )
            raise
        except Exception as exc:
            self.jobs.update(
                job_id,
                status=JobStatus.FAILED,
                error_code=ErrorCode.UI_SELECTOR_MISMATCH,
                error_message=f"Unexpected error during poll: {exc}",
            )
            raise GeminiWebError(
                ErrorCode.UI_SELECTOR_MISMATCH,
                f"Unexpected error during poll: {exc}",
                details={"job_id": job_id, "exception_type": type(exc).__name__},
            ) from exc

    async def download_video(
        self,
        job_id: str,
        output_path: str | Path,
        *,
        lock_timeout_sec: float = 15.0,
    ) -> JobRecord:
        """Download a ready video, verify via ffprobe, and update job record."""
        job = self.jobs.get(job_id)
        out = Path(output_path).expanduser()

        try:
            async with BrowserLock(self.settings.lock_path, timeout_sec=lock_timeout_sec):
                async with self._session_factory(self.settings) as session:
                    page, target_id = await session.acquire_gemini_page(
                        conversation_url=job.conversation_url
                    )
                    driver = self._driver_factory(page, self._selectors(), self.settings)
                    if job.status != JobStatus.READY:
                        res = await driver.inspect_generation(job.conversation_url)
                        job = self.jobs.update(
                            job_id,
                            status=res.status,
                            conversation_url=res.conversation_url or job.conversation_url,
                            target_id=target_id,
                            video_src=res.video_src or job.video_src,
                            error_code=res.error_code,
                            error_message=res.error_message,
                        )
                        if res.status == JobStatus.FAILED:
                            raise GeminiWebError(
                                res.error_code or ErrorCode.DOWNLOAD_FAILED,
                                res.error_message or "Video generation failed before download.",
                                details={"job_id": job_id},
                            )
                        if res.status == JobStatus.NEED_USER_ACTION:
                            raise GeminiWebError(
                                res.error_code or ErrorCode.NEED_CAPTCHA,
                                res.error_message or "User action required before download.",
                                details={"job_id": job_id},
                            )
                        if res.status != JobStatus.READY:
                            raise GeminiWebError(
                                ErrorCode.DOWNLOAD_FAILED,
                                f"Job {job_id} is not ready for download (status={res.status.value}).",
                                details={"job_id": job_id, "status": res.status.value},
                            )

                    video_src = await driver.download_video(
                        out, conversation_url=job.conversation_url
                    )
        except GeminiWebError as exc:
            self.jobs.update(
                job_id,
                status=(
                    JobStatus.NEED_USER_ACTION
                    if exc.code
                    in (
                        ErrorCode.NOT_LOGGED_IN,
                        ErrorCode.NEED_CAPTCHA,
                        ErrorCode.CDP_PERMISSION_REQUIRED,
                    )
                    else JobStatus.FAILED
                ),
                error_code=exc.code,
                error_message=exc.message,
            )
            raise
        except Exception as exc:
            self.jobs.update(
                job_id,
                status=JobStatus.FAILED,
                error_code=ErrorCode.DOWNLOAD_FAILED,
                error_message=f"Unexpected error during download: {exc}",
            )
            raise GeminiWebError(
                ErrorCode.DOWNLOAD_FAILED,
                f"Unexpected error during download: {exc}",
                details={"job_id": job_id, "exception_type": type(exc).__name__},
            ) from exc

        try:
            media_info = verify_video_file(
                out, job.aspect_ratio, self.settings.ffprobe_bin
            )
        except GeminiWebError as exc:
            raw_info = exc.details.get("media_info")
            parsed_info = MediaInfo.model_validate(raw_info) if raw_info else None
            self.jobs.update(
                job_id,
                status=JobStatus.FAILED,
                error_code=exc.code,
                error_message=exc.message,
                output_path=str(out),
                media_info=parsed_info,
            )
            raise

        return self.jobs.update(
            job_id,
            status=JobStatus.COMPLETED,
            error_code=None,
            error_message=None,
            video_src=video_src or job.video_src,
            output_path=str(out),
            media_info=media_info,
        )

    def list_jobs(self, limit: int = 10) -> list[JobRecord]:
        return self.jobs.list_recent(limit=limit)

    async def generate_video(
        self,
        *,
        prompt: str,
        output_path: str | Path,
        ref_images: list[str | Path] | None = None,
        aspect_ratio: str | None = None,
        new_chat: bool = True,
        timeout_sec: int = 300,
    ) -> JobRecord:
        """End-to-end async helper: submit -> poll loop -> download + ffprobe verify."""
        job = await self.submit_video(
            prompt=prompt,
            ref_images=ref_images,
            aspect_ratio=aspect_ratio,
            new_chat=new_chat,
            lock_timeout_sec=60.0,
        )
        deadline = time.monotonic() + max(10, timeout_sec)
        while job.status == JobStatus.GENERATING:
            remaining = int(deadline - time.monotonic())
            if remaining <= 0:
                self.jobs.update(
                    job.job_id,
                    status=JobStatus.FAILED,
                    error_code=ErrorCode.TIMEOUT,
                    error_message=f"Timed out after {timeout_sec}s waiting for Gemini Web video.",
                )
                raise GeminiWebError(
                    ErrorCode.TIMEOUT,
                    f"Job {job.job_id} timed out after {timeout_sec}s.",
                    details={"job_id": job.job_id},
                )
            job = await self.poll_video(
                job.job_id,
                wait_seconds=min(20, remaining),
                lock_timeout_sec=60.0,
            )
            if job.status == JobStatus.GENERATING:
                await asyncio.sleep(3.0)

        if job.status == JobStatus.NEED_USER_ACTION:
            raise GeminiWebError(
                job.error_code or ErrorCode.NEED_CAPTCHA,
                job.error_message or "User action required in Chrome.",
                details={"job_id": job.job_id},
            )
        if job.status == JobStatus.FAILED:
            raise GeminiWebError(
                job.error_code or ErrorCode.DOWNLOAD_FAILED,
                job.error_message or "Gemini Web video generation failed.",
                details={"job_id": job.job_id},
            )
        return await self.download_video(
            job.job_id, output_path, lock_timeout_sec=60.0
        )


def generate_video_sync(
    *,
    prompt: str,
    output_path: str | Path,
    ref_images: list[str | Path] | None = None,
    aspect_ratio: str | None = None,
    new_chat: bool = True,
    timeout_sec: int = 300,
    settings: Settings | None = None,
) -> JobRecord:
    """Synchronous Python API wrapper for scripts such as produce_scene*.py."""
    service = GeminiVideoService(settings=settings)
    return asyncio.run(
        service.generate_video(
            prompt=prompt,
            output_path=output_path,
            ref_images=ref_images,
            aspect_ratio=aspect_ratio,
            new_chat=new_chat,
            timeout_sec=timeout_sec,
        )
    )
