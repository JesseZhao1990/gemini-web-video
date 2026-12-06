"""Atomic JSON job store for tracking async Gemini Web video jobs."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from gemini_web_video.errors import ErrorCode, GeminiWebError, JobStatus

_SAFE_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_job_id() -> str:
    stamp = _utc_now().strftime("%Y%m%d_%H%M%S")
    return f"gwv_{stamp}_{uuid4().hex[:6]}"


class MediaInfo(BaseModel):
    """Verified ffprobe metadata for a downloaded MP4 output."""

    width: int
    height: int
    duration_sec: float
    fps: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    has_audio: bool = False
    size_bytes: int


class JobRecord(BaseModel):
    """Persisted metadata and state for a single video generation job."""

    job_id: str
    status: JobStatus = JobStatus.SUBMITTING
    error_code: ErrorCode | None = None
    error_message: str | None = None
    prompt: str
    ref_images: list[str] = Field(default_factory=list)
    aspect_ratio: str | None = None
    new_chat: bool = True
    conversation_url: str | None = None
    target_id: str | None = None
    video_src: str | None = None
    output_path: str | None = None
    media_info: MediaInfo | None = None
    created_at: datetime = Field(default_factory=_utc_now)
    updated_at: datetime = Field(default_factory=_utc_now)


class JobStore:
    """Disk-backed JSON store using atomic temp-file replacement."""

    def __init__(self, jobs_dir: Path) -> None:
        self.jobs_dir = jobs_dir

    def _job_path(self, job_id: str) -> Path:
        if not _SAFE_JOB_ID_RE.match(job_id):
            raise GeminiWebError(
                ErrorCode.JOB_NOT_FOUND,
                f"Invalid job_id format: {job_id!r}",
                details={"job_id": job_id},
            )
        return self.jobs_dir / f"{job_id}.json"

    def _write_record(self, record: JobRecord) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        target = self._job_path(record.job_id)
        payload = record.model_dump_json(indent=2)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.jobs_dir,
                prefix=f".{record.job_id}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
        finally:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def create(
        self,
        *,
        prompt: str,
        ref_images: list[str] | None = None,
        aspect_ratio: str | None = None,
        new_chat: bool = True,
        status: JobStatus = JobStatus.SUBMITTING,
    ) -> JobRecord:
        """Create and atomically persist a new job record."""
        now = _utc_now()
        record = JobRecord(
            job_id=_new_job_id(),
            status=status,
            prompt=prompt,
            ref_images=list(ref_images or []),
            aspect_ratio=aspect_ratio,
            new_chat=new_chat,
            created_at=now,
            updated_at=now,
        )
        self._write_record(record)
        return record

    def get(self, job_id: str) -> JobRecord:
        """Load a persisted job record or raise JOB_NOT_FOUND."""
        path = self._job_path(job_id)
        if not path.is_file():
            raise GeminiWebError(
                ErrorCode.JOB_NOT_FOUND,
                f"Job not found: {job_id}",
                details={"job_id": job_id},
            )
        return JobRecord.model_validate_json(path.read_text(encoding="utf-8"))

    def update(self, job_id: str, **fields: Any) -> JobRecord:
        """Update selected fields on an existing job atomically."""
        current = self.get(job_id)
        fields["updated_at"] = _utc_now()
        updated = current.model_copy(update=fields)
        self._write_record(updated)
        return updated

    def list_recent(self, limit: int = 10) -> list[JobRecord]:
        """Return recent jobs sorted newest-first."""
        if not self.jobs_dir.is_dir() or limit <= 0:
            return []
        records: list[JobRecord] = []
        for path in self.jobs_dir.glob("*.json"):
            try:
                records.append(
                    JobRecord.model_validate_json(path.read_text(encoding="utf-8"))
                )
            except Exception:
                continue
        records.sort(key=lambda r: r.created_at, reverse=True)
        return records[:limit]
