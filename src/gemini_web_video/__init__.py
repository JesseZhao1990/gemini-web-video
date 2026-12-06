"""CDP-based automation, MCP server, and CLI for Gemini Web video generation."""

from gemini_web_video.errors import ErrorCode, GeminiWebError, JobStatus
from gemini_web_video.jobs import JobRecord, MediaInfo
from gemini_web_video.service import GeminiVideoService, generate_video_sync

__all__ = [
    "ErrorCode",
    "GeminiVideoService",
    "GeminiWebError",
    "JobRecord",
    "JobStatus",
    "MediaInfo",
    "generate_video_sync",
]
