from pathlib import Path

from gemini_web_video.config import load_settings, resolve_ffprobe_bin
from gemini_web_video.errors import ErrorCode, GeminiWebError, JobStatus


def test_load_settings_defaults_and_env_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_WEB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_WEB_CDP_URL", "ws://127.0.0.1:9333/devtools/browser/abc")
    monkeypatch.setenv("FFPROBE_BIN", "/custom/bin/ffprobe")
    s = load_settings()
    assert s.state_dir == tmp_path / "state"
    assert s.cdp_url_override == "ws://127.0.0.1:9333/devtools/browser/abc"
    assert s.jobs_dir == tmp_path / "state" / "jobs"
    assert s.lock_path == tmp_path / "state" / "browser.lock"
    assert s.ffprobe_bin == "/custom/bin/ffprobe"


def test_load_settings_defaults_when_env_unset(monkeypatch):
    for var in (
        "GEMINI_WEB_STATE_DIR",
        "GEMINI_WEB_CDP_URL",
        "GEMINI_WEB_ACTIVE_PORT_PATH",
        "FFPROBE_BIN",
    ):
        monkeypatch.delenv(var, raising=False)
    s = load_settings()
    assert s.state_dir == Path.home() / ".gemini-web-video"
    assert s.cdp_url_override is None
    assert (
        s.devtools_active_port_path
        == Path.home() / "Library/Application Support/Google/Chrome/DevToolsActivePort"
    )
    assert s.selectors_override_path == s.state_dir / "selectors.json"
    assert s.logs_dir == s.state_dir / "logs"
    assert s.ffprobe_bin


def test_resolve_ffprobe_bin_uses_path_and_home_fallbacks(tmp_path, monkeypatch):
    monkeypatch.delenv("FFPROBE_BIN", raising=False)
    monkeypatch.setattr("gemini_web_video.config.shutil.which", lambda _name: "/opt/bin/ffprobe")
    assert resolve_ffprobe_bin() == "/opt/bin/ffprobe"

    local_bin = tmp_path / ".local" / "bin" / "ffprobe"
    local_bin.parent.mkdir(parents=True)
    local_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr("gemini_web_video.config.shutil.which", lambda _name: None)
    monkeypatch.setattr("gemini_web_video.config.Path.home", lambda: tmp_path)
    assert resolve_ffprobe_bin(extra_candidates=()) == str(local_bin)


def test_error_codes_and_exception_attributes():
    err = GeminiWebError(
        ErrorCode.UNSUPPORTED_PARAMETER,
        "aspect_ratio not supported",
        details={"parameter": "aspect_ratio"},
    )
    assert err.code is ErrorCode.UNSUPPORTED_PARAMETER
    assert err.message == "aspect_ratio not supported"
    assert err.details == {"parameter": "aspect_ratio"}
    assert JobStatus.NEED_USER_ACTION.value == "need_user_action"
