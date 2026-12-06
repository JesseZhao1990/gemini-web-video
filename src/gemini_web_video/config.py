"""Runtime settings and path layout for gemini-web-video."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
from typing import Iterable


DEFAULT_STATE_DIR = Path.home() / ".gemini-web-video"
DEFAULT_ACTIVE_PORT_PATH = (
    Path.home() / "Library/Application Support/Google/Chrome/DevToolsActivePort"
)
DEFAULT_GEMINI_URL = "https://gemini.google.com/app"
DEFAULT_CDP_HTTP_URL = "http://127.0.0.1:9222"
_EXTRA_BIN_DIRS = (
    Path("/opt/homebrew/bin"),
    Path("/usr/local/bin"),
)


def resolve_binary(
    name: str,
    *,
    env_var: str | None = None,
    extra_candidates: Iterable[Path] | None = None,
) -> str:
    """Resolve an external binary path via env override, PATH, and standard user locations."""
    if env_var:
        override = os.environ.get(env_var)
        if override and override.strip():
            return override.strip()

    from_path = shutil.which(name)
    if from_path:
        return from_path

    candidates = [Path.home() / ".local" / "bin" / name]
    dirs = _EXTRA_BIN_DIRS if extra_candidates is None else extra_candidates
    candidates.extend(d / name for d in dirs)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return name


def resolve_ffprobe_bin(
    *, extra_candidates: Iterable[Path] | None = None
) -> str:
    """Resolve the ffprobe binary path portably."""
    return resolve_binary(
        "ffprobe",
        env_var="FFPROBE_BIN",
        extra_candidates=extra_candidates,
    )


@dataclass(frozen=True)
class Settings:
    """Resolved runtime configuration for CDP, state storage, and media checks."""

    state_dir: Path
    cdp_url_override: str | None
    devtools_active_port_path: Path
    cdp_http_fallback_url: str
    ffprobe_bin: str
    gemini_url: str

    @property
    def jobs_dir(self) -> Path:
        return self.state_dir / "jobs"

    @property
    def lock_path(self) -> Path:
        return self.state_dir / "browser.lock"

    @property
    def selectors_override_path(self) -> Path:
        return self.state_dir / "selectors.json"

    @property
    def logs_dir(self) -> Path:
        return self.state_dir / "logs"


def load_settings() -> Settings:
    """Load runtime configuration from environment variables with portable defaults."""
    raw_state = os.environ.get("GEMINI_WEB_STATE_DIR")
    state_dir = Path(raw_state).expanduser() if raw_state else DEFAULT_STATE_DIR

    raw_cdp = os.environ.get("GEMINI_WEB_CDP_URL")
    cdp_override = raw_cdp.strip() if raw_cdp and raw_cdp.strip() else None

    raw_port_file = os.environ.get("GEMINI_WEB_ACTIVE_PORT_PATH")
    active_port_path = (
        Path(raw_port_file).expanduser() if raw_port_file else DEFAULT_ACTIVE_PORT_PATH
    )

    ffprobe_bin = resolve_ffprobe_bin()
    gemini_url = os.environ.get("GEMINI_WEB_BASE_URL") or DEFAULT_GEMINI_URL
    http_fallback = os.environ.get("GEMINI_WEB_CDP_HTTP_URL") or DEFAULT_CDP_HTTP_URL

    return Settings(
        state_dir=state_dir,
        cdp_url_override=cdp_override,
        devtools_active_port_path=active_port_path,
        cdp_http_fallback_url=http_fallback,
        ffprobe_bin=ffprobe_bin,
        gemini_url=gemini_url,
    )
