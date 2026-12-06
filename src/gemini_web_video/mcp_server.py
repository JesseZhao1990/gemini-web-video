"""Stdio MCP server exposing Gemini Web video generation tools."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from gemini_web_video.errors import ErrorCode, GeminiWebError
from gemini_web_video.service import GeminiVideoService


def _serialize_job(job: Any) -> dict[str, Any]:
    data = job.model_dump(mode="json")
    return {"ok": True, **data}


def _unexpected_error(exc: Exception) -> dict[str, Any]:
    return {
        "ok": False,
        "error_code": ErrorCode.UI_SELECTOR_MISMATCH.value,
        "error_message": str(exc),
        "details": {"exception_type": type(exc).__name__},
    }


def create_mcp_server(service: GeminiVideoService | None = None) -> MCPServer:
    """Create an MCPServer bound to a GeminiVideoService instance."""
    svc = service or GeminiVideoService()
    mcp = MCPServer("gemini-web-video")

    @mcp.tool()
    async def gemini_web_status() -> dict[str, Any]:
        """Check Chrome CDP connectivity, gemini.google.com login state, UI capabilities, and recent jobs."""
        try:
            return await svc.status()
        except GeminiWebError as exc:
            return {"ok": False, **exc.to_dict()}
        except Exception as exc:
            return _unexpected_error(exc)

    @mcp.tool()
    async def gemini_web_submit_video(
        prompt: str,
        ref_images: list[str] | None = None,
        aspect_ratio: str | None = None,
        new_chat: bool = True,
    ) -> dict[str, Any]:
        """Submit a video generation job on gemini.google.com (strictly rejects unsupported UI params)."""
        try:
            job = await svc.submit_video(
                prompt=prompt,
                ref_images=ref_images,
                aspect_ratio=aspect_ratio,
                new_chat=new_chat,
            )
            return _serialize_job(job)
        except GeminiWebError as exc:
            return {"ok": False, **exc.to_dict()}
        except Exception as exc:
            return _unexpected_error(exc)

    @mcp.tool()
    async def gemini_web_poll_video(
        job_id: str,
        wait_seconds: int = 20,
    ) -> dict[str, Any]:
        """Poll a submitted Gemini Web video job for up to 45s without hitting MCP timeouts."""
        bounded_wait = max(0, min(45, int(wait_seconds)))
        try:
            job = await svc.poll_video(job_id, wait_seconds=bounded_wait)
            return _serialize_job(job)
        except GeminiWebError as exc:
            return {"ok": False, **exc.to_dict()}
        except Exception as exc:
            return _unexpected_error(exc)

    @mcp.tool()
    async def gemini_web_download_video(
        job_id: str,
        output_path: str,
    ) -> dict[str, Any]:
        """Download a ready Gemini Web video to output_path and verify it with ffprobe."""
        try:
            job = await svc.download_video(job_id, output_path)
            return _serialize_job(job)
        except GeminiWebError as exc:
            return {"ok": False, **exc.to_dict()}
        except Exception as exc:
            return _unexpected_error(exc)

    @mcp.tool()
    async def gemini_web_list_jobs(limit: int = 10) -> dict[str, Any]:
        """List recent persisted Gemini Web video jobs."""
        bounded_limit = max(1, min(50, int(limit)))
        jobs = [j.model_dump(mode="json") for j in svc.list_jobs(limit=bounded_limit)]
        return {"ok": True, "jobs": jobs}

    return mcp


def main() -> None:
    server = create_mcp_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
