# gemini-web-video

CDP-based automation, MCP server, CLI, and Agent Skill for generating videos via the web version of Google Gemini (`https://gemini.google.com/app`) using your already-logged-in macOS Chrome session.

## Features

- **Zero separate login**: Attaches via Chrome DevTools Protocol (CDP) to your running Google Chrome (`GEMINI_WEB_CDP_URL` -> `DevToolsActivePort` WebSocket -> HTTP `/json/version` fallback).
- **Timeout-safe async job workflow**: Persists job state under `~/.gemini-web-video/jobs/` with `submit` -> `poll` -> `download` so 1–3 minute video generation never hits MCP tool-call timeouts.
- **Strict parameter validation**: Fails fast (`unsupported_parameter`) before clicking Send when `aspect_ratio` or `ref_images` exceeds what the live Gemini Web UI supports—never silently burns daily quota.
- **Verified `.mp4` output**: Captures the real downloaded video and checks playability, duration, codec, and requested `9:16` / `16:9` orientation via `ffprobe`.
- **Unified interfaces**:
  - **MCP Server (`gemini-web-video-mcp`)** for Codex, Orca / Antigravity, Claude Code, etc.
  - **CLI (`gemini-web-video`) & Python API (`generate_video_sync`)** for scripts and batch pipelines.
  - **Agent Skill (`skill/SKILL.md`)** compatible with Codex and `.agents/skills`.

## Prerequisites

- macOS with Google Chrome logged into `https://gemini.google.com/app`
- Remote debugging enabled in Chrome (`chrome://inspect/#remote-debugging`, or Chrome launched with `--remote-debugging-port=9222`)
- Python 3.11+
- `ffprobe` (and `ffmpeg` if running media tests), resolved from `FFPROBE_BIN`, `PATH`, `~/.local/bin`, `/opt/homebrew/bin`, or `/usr/local/bin`

## Installation

```bash
git clone https://github.com/JesseZhao1990/gemini-web-video.git
cd gemini-web-video
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

> Note: You do **not** need `playwright install chromium`; Playwright attaches over CDP to your existing Chrome installation.

Optional global symlinks:

```bash
mkdir -p ~/.local/bin ~/.agents/skills ~/.codex/skills
ln -sfn "$PWD/.venv/bin/gemini-web-video" ~/.local/bin/gemini-web-video
ln -sfn "$PWD/.venv/bin/gemini-web-video-mcp" ~/.local/bin/gemini-web-video-mcp
ln -sfn "$PWD/skill" ~/.agents/skills/gemini-web-video
ln -sfn "$PWD/skill" ~/.codex/skills/gemini-web-video
```

## MCP Configuration

### Codex (`~/.codex/config.toml`)

```toml
[mcp_servers.gemini_web_video]
command = "/path/to/gemini-web-video/.venv/bin/gemini-web-video-mcp"
args = []
tool_timeout_sec = 120
```

### Antigravity / Orca (`~/.gemini/config/mcp_config.json`)

```json
{
  "mcpServers": {
    "gemini-web-video": {
      "command": "/path/to/gemini-web-video/.venv/bin/gemini-web-video-mcp",
      "args": []
    }
  }
}
```

## CLI & Python Usage

```bash
# Check CDP connection and Gemini Web login readiness
gemini-web-video status --json

# Generate a 9:16 video end-to-end from a keyframe image
gemini-web-video generate \
  --prompt "Slow cinematic camera push-in, gentle wind, zero text." \
  --ref /abs/path/keyframe.jpg \
  --aspect 9:16 \
  --out /abs/path/output.mp4 \
  --json
```

```python
from gemini_web_video import generate_video_sync

job = generate_video_sync(
    prompt="Slow cinematic camera push-in, gentle wind, zero text.",
    ref_images=["/abs/path/keyframe.jpg"],
    aspect_ratio="9:16",
    output_path="/abs/path/output.mp4",
)
print(job.output_path, job.media_info)
```

## Environment Variables

- `GEMINI_WEB_CDP_URL`: Explicit `ws://` or `http://` CDP endpoint override.
- `GEMINI_WEB_ACTIVE_PORT_PATH`: Override path to Chrome's `DevToolsActivePort` file.
- `GEMINI_WEB_STATE_DIR`: Override state directory (default `~/.gemini-web-video`).
- `FFPROBE_BIN`: Explicit path to `ffprobe`.

## Development & Tests

```bash
.venv/bin/pytest -v
```
