"""Cross-process advisory file lock for serializing Chrome CDP mutations."""

from __future__ import annotations

import asyncio
import fcntl
import io
from pathlib import Path
import time
from types import TracebackType

from gemini_web_video.errors import ErrorCode, GeminiWebError


class BrowserLock:
    """Advisory fcntl.flock context manager supporting sync and async callers."""

    def __init__(self, lock_path: Path, timeout_sec: float = 15.0) -> None:
        self.lock_path = lock_path
        self.timeout_sec = max(0.0, timeout_sec)
        self._handle: io.TextIOWrapper | None = None

    def _open_handle(self) -> io.TextIOWrapper:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        return open(self.lock_path, "a+", encoding="utf-8")

    def _try_flock(self, handle: io.TextIOWrapper) -> bool:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def _busy_error(self) -> GeminiWebError:
        return GeminiWebError(
            ErrorCode.BROWSER_BUSY,
            "Another gemini-web-video operation is currently driving Chrome; retry shortly.",
            details={
                "lock_path": str(self.lock_path),
                "timeout_sec": self.timeout_sec,
            },
        )

    def acquire_sync(self) -> None:
        handle = self._open_handle()
        deadline = time.monotonic() + self.timeout_sec
        try:
            while not self._try_flock(handle):
                if time.monotonic() >= deadline:
                    raise self._busy_error()
                time.sleep(0.05)
        except Exception:
            handle.close()
            raise
        self._handle = handle

    async def acquire_async(self) -> None:
        handle = self._open_handle()
        deadline = time.monotonic() + self.timeout_sec
        try:
            while not self._try_flock(handle):
                if time.monotonic() >= deadline:
                    raise self._busy_error()
                await asyncio.sleep(0.05)
        except Exception:
            handle.close()
            raise
        self._handle = handle

    def release(self) -> None:
        if self._handle is not None:
            try:
                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
            finally:
                self._handle.close()
                self._handle = None

    def __enter__(self) -> BrowserLock:
        self.acquire_sync()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()

    async def __aenter__(self) -> BrowserLock:
        await self.acquire_async()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()
