"""Typed error codes, job statuses, and exceptions for gemini-web-video."""

from __future__ import annotations

from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    """Structured failure codes surfaced by browser automation and verification."""

    CHROME_NOT_RUNNING = "chrome_not_running"
    CDP_NOT_ENABLED = "cdp_not_enabled"
    CDP_PERMISSION_REQUIRED = "cdp_permission_required"
    NOT_LOGGED_IN = "not_logged_in"
    NEED_CAPTCHA = "need_captcha"
    QUOTA_EXCEEDED = "quota_exceeded"
    SAFETY_BLOCKED = "safety_blocked"
    UNSUPPORTED_PARAMETER = "unsupported_parameter"
    ASPECT_RATIO_MISMATCH = "aspect_ratio_mismatch"
    UI_SELECTOR_MISMATCH = "ui_selector_mismatch"
    DOWNLOAD_FAILED = "download_failed"
    BROWSER_BUSY = "browser_busy"
    TIMEOUT = "timeout"
    JOB_NOT_FOUND = "job_not_found"


class JobStatus(str, Enum):
    """Lifecycle states for a persisted Gemini Web video generation job."""

    SUBMITTING = "submitting"
    GENERATING = "generating"
    READY = "ready"
    COMPLETED = "completed"
    FAILED = "failed"
    NEED_USER_ACTION = "need_user_action"


class GeminiWebError(Exception):
    """Application exception carrying a machine-readable ErrorCode."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details: dict[str, Any] = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        """Serialize error payload for CLI JSON and MCP tool responses."""
        return {
            "error_code": self.code.value,
            "error_message": self.message,
            "details": self.details,
        }
