import json
from unittest.mock import AsyncMock, MagicMock

from gemini_web_video import cli
from gemini_web_video.errors import ErrorCode, GeminiWebError, JobStatus
from gemini_web_video.jobs import JobRecord
from gemini_web_video.mcp_server import create_mcp_server


async def test_mcp_server_registers_five_tools():
    service = MagicMock()
    server = create_mcp_server(service)
    tools = await server.list_tools()
    names = {t.name for t in tools}
    assert names == {
        "gemini_web_status",
        "gemini_web_submit_video",
        "gemini_web_poll_video",
        "gemini_web_download_video",
        "gemini_web_list_jobs",
    }


async def test_mcp_poll_clamps_wait_seconds():
    service = MagicMock()
    service.poll_video = AsyncMock(
        return_value=JobRecord(
            job_id="gwv_1",
            status=JobStatus.GENERATING,
            prompt="test",
            conversation_url="https://gemini.google.com/app/c1",
        )
    )
    server = create_mcp_server(service)

    await server.call_tool("gemini_web_poll_video", {"job_id": "gwv_1", "wait_seconds": 300})
    service.poll_video.assert_awaited_with("gwv_1", wait_seconds=45)

    await server.call_tool("gemini_web_poll_video", {"job_id": "gwv_1", "wait_seconds": -5})
    service.poll_video.assert_awaited_with("gwv_1", wait_seconds=0)


async def test_mcp_submit_returns_structured_error_on_gemini_error():
    service = MagicMock()
    service.submit_video = AsyncMock(
        side_effect=GeminiWebError(
            ErrorCode.UNSUPPORTED_PARAMETER,
            "aspect_ratio '1:1' unsupported",
            details={"parameter": "aspect_ratio"},
        )
    )
    server = create_mcp_server(service)
    res = await server.call_tool(
        "gemini_web_submit_video",
        {"prompt": "hello", "aspect_ratio": "1:1"},
    )
    data = res.structured_content or json.loads(res.content[0].text)
    assert data["ok"] is False
    assert data["error_code"] == "unsupported_parameter"


def test_cli_status_json_output(capsys):
    service = MagicMock()
    service.status = AsyncMock(
        return_value={
            "ok": True,
            "ready": True,
            "url": "https://gemini.google.com/app",
            "capabilities": {"supports_aspect_ratio": True},
        }
    )
    rc = cli.main(["status", "--json"], service=service)
    assert rc == 0
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed["ok"] is True
    assert parsed["ready"] is True


def test_cli_generate_returns_nonzero_on_error(capsys, tmp_path):
    service = MagicMock()
    service.generate_video = AsyncMock(
        side_effect=GeminiWebError(
            ErrorCode.UNSUPPORTED_PARAMETER,
            "1:1 unsupported",
        )
    )
    rc = cli.main(
        [
            "generate",
            "--prompt",
            "hello",
            "--aspect",
            "1:1",
            "--out",
            str(tmp_path / "out.mp4"),
            "--json",
        ],
        service=service,
    )
    assert rc == 1
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["ok"] is False
    assert parsed["error_code"] == "unsupported_parameter"


async def test_mcp_returns_structured_error_on_unexpected_exception():
    service = MagicMock()
    service.status = AsyncMock(side_effect=RuntimeError("unexpected crash"))
    server = create_mcp_server(service)
    res = await server.call_tool("gemini_web_status", {})
    data = res.structured_content or json.loads(res.content[0].text)
    assert data["ok"] is False
    assert data["error_code"] == "ui_selector_mismatch"
    assert "unexpected crash" in data["error_message"]
