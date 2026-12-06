---
name: gemini-web-video
description: Generate videos via the user's logged-in web Gemini (gemini.google.com) in Chrome over CDP. Use when asked to generate or render a video clip through Gemini Web from Orca or Codex, with optional reference images and aspect ratio ("16:9" or "9:16").
---

# Gemini Web Video

Drive `https://gemini.google.com/app` in the user's running Chrome via CDP (`gemini-web-video` MCP server or CLI) to generate `.mp4` videos and verify them with `ffprobe`.

## Preferred Workflow (MCP)

1. **Pre-flight**: Call `gemini_web_status` to confirm Chrome CDP connectivity, Google login state, and UI capabilities.
2. **Submit**: Call `gemini_web_submit_video(prompt=..., ref_images=[...], aspect_ratio="9:16" | "16:9", new_chat=True)`.
   - Supported `aspect_ratio`: `"16:9"` or `"9:16"` (or omit `aspect_ratio` for UI default). Unsupported values or excess `ref_images` (> 3) fail fast with `unsupported_parameter` before sending.
   - Returns `job_id` and `conversation_url` immediately without blocking for minutes.
3. **Poll loop**: Call `gemini_web_poll_video(job_id=..., wait_seconds=20)` (clamped `0..45`) until `status` is `"ready"`, `"failed"`, or `"need_user_action"`.
4. **Download & verify**: Call `gemini_web_download_video(job_id=..., output_path="/abs/path/clip.mp4")`, which saves the `.mp4` and returns `ffprobe` `media_info` (`width`, `height`, `duration_sec`, `has_audio`).

## CLI / Python Fallback

For batch scripts or environments without MCP enabled:

```bash
gemini-web-video generate \
  --prompt "..." \
  --ref /abs/path/keyframe.jpg \
  --aspect 9:16 \
  --out /abs/path/output.mp4 \
  --json
```

Or in Python: `from gemini_web_video import generate_video_sync`.

## Failure & Human-in-the-Loop Rules

Never attempt to solve or bypass CAPTCHAs, force-kill Chrome, or retry blindly in a loop. When any of these `error_code` values occur, stop and tell the user clearly what to do in Chrome:

- `chrome_not_running`: Ask the user to start Google Chrome and log into `gemini.google.com`.
- `cdp_not_enabled`: Ask the user to enable remote debugging at `chrome://inspect/#remote-debugging`.
- `cdp_permission_required`: Ask the user to click **Allow** on Chrome's "Allow remote debugging?" prompt, then retry.
- `not_logged_in` / `need_captcha`: Ask the user to sign in or complete the verification in Chrome, then retry `poll` or `submit`.
- `quota_exceeded` / `safety_blocked`: Report the Gemini Web message verbatim to the user; adjust prompt or wait for quota reset.
- `unsupported_parameter`: Do not work around by rewriting parameters silently; fix the caller's parameter or omit `aspect_ratio`.
- `aspect_ratio_mismatch`: Report the actual `ffprobe` resolution (the downloaded file is preserved at `output_path` for inspection).
