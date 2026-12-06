"""Declarative selector registry, UI capability model, and strict parameter validator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from gemini_web_video.config import Settings
from gemini_web_video.errors import ErrorCode, GeminiWebError


class UiCapabilities(BaseModel):
    """Probed native capabilities of gemini.google.com video creation UI."""

    supports_aspect_ratio: bool = True
    supported_aspect_ratios: list[str] = Field(default_factory=lambda: ["16:9", "9:16"])
    supports_ref_images: bool = True
    max_ref_images: int = 3


class SelectorConfig(BaseModel):
    """Candidate selector lists (evaluated in order) and UI capability flags."""

    capabilities: UiCapabilities = Field(default_factory=UiCapabilities)
    composer: list[str] = Field(
        default_factory=lambda: [
            "div.ql-editor[contenteditable='true']",
            "div[role='textbox'][aria-label*='输入提示']",
            "div[role='textbox'][contenteditable='true']",
        ]
    )
    send_button: list[str] = Field(
        default_factory=lambda: [
            "button[aria-label='发送']",
            "button[aria-label*='Send' i]",
            "button.send-button",
        ]
    )
    new_chat_button: list[str] = Field(
        default_factory=lambda: [
            "a[aria-label='发起新对话']:has-text('发起新对话')",
            "a[aria-label*='New chat' i]",
            "button[aria-label*='New chat' i]",
            "[data-test-id='side-nav-sparkle-button']",
        ]
    )
    tools_menu_button: list[str] = Field(
        default_factory=lambda: [
            "button[aria-label='上传和工具']",
            "button[aria-label*='Upload and tools' i]",
            "button[aria-label*='Tools' i]",
            "button[aria-label*='工具']",
        ]
    )
    video_tool_item: list[str] = Field(
        default_factory=lambda: [
            "gem-menu-item[role='menuitemcheckbox']:has-text('制作视频')",
            "[role='menuitemcheckbox']:has-text('制作视频')",
            "gem-menu-item[role='menuitemcheckbox']:has-text('Create video')",
            "[role='menuitemcheckbox']:has-text('Create video')",
            "[role='menuitem']:has-text('制作视频')",
            "[role='menuitem']:has-text('Create video')",
        ]
    )
    video_tool_active_chip: list[str] = Field(
        default_factory=lambda: [
            "button[aria-label*='取消选择“视频”']",
            "button[aria-label*='Deselect'][aria-label*='video' i]",
            "button[aria-label*='取消选择']:has-text('视频')",
        ]
    )
    upload_menu_button: list[str] = Field(
        default_factory=lambda: [
            "button[aria-label='上传和工具']",
            "button[aria-label*='Upload and tools' i]",
            "button[aria-label*='Add files' i]",
            "button[aria-label*='Upload' i]",
        ]
    )
    upload_file_item: list[str] = Field(
        default_factory=lambda: [
            "button[data-test-id='local-images-files-uploader-button']",
            "gem-menu-item[role='menuitem']:has-text('上传文件')",
            "[role='menuitem']:has-text('Upload files')",
            "[role='menuitem']:has-text('Upload image')",
        ]
    )
    file_input: list[str] = Field(
        default_factory=lambda: [
            "input[type='file'][accept*='image/*']",
            "input[type='file']",
        ]
    )
    attachment_preview: list[str] = Field(
        default_factory=lambda: [
            "[data-test-id*='file-preview']",
            "uploader-file-preview",
            "img[alt*='Preview' i]",
            "button[aria-label*='移除' i]",
            "button[aria-label*='Remove' i]",
        ]
    )
    aspect_ratio_button: list[str] = Field(
        default_factory=lambda: [
            "button[aria-label^='宽高比']",
            "button[aria-label^='Aspect ratio' i]",
        ]
    )
    aspect_ratio_controls: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "16:9": [
                "input-companion-item[role='menuitemradio']:has-text('16:9')",
                "[role='menuitemradio'][aria-label*='16:9']",
                "[role='menuitemradio']:has-text('16:9')",
            ],
            "9:16": [
                "input-companion-item[role='menuitemradio']:has-text('9:16')",
                "[role='menuitemradio'][aria-label*='9:16']",
                "[role='menuitemradio']:has-text('9:16')",
            ],
        }
    )
    sign_in_markers: list[str] = Field(
        default_factory=lambda: [
            "a[href*='accounts.google.com/ServiceLogin']",
            "button:has-text('Sign in')",
            "button:has-text('登录')",
        ]
    )
    captcha_markers: list[str] = Field(
        default_factory=lambda: [
            "iframe[src*='recaptcha']",
            "iframe[title*='reCAPTCHA' i]",
            "form[action*='sorry']",
        ]
    )
    generating_markers: list[str] = Field(
        default_factory=lambda: [
            "button[aria-label*='停止生成']",
            "button[aria-label*='Stop response' i]",
            "button[aria-label*='Stop' i]",
            "button[aria-label*='停止']",
            "[aria-busy='true']",
        ]
    )
    video_element: list[str] = Field(
        default_factory=lambda: [
            "video[src]",
            "video source[src]",
            "video",
        ]
    )
    download_video_button: list[str] = Field(
        default_factory=lambda: [
            "button[aria-label*='下载视频']",
            "button[aria-label*='下载']",
            "button[aria-label*='Download video' i]",
            "button[aria-label*='Download' i]",
            "a[download][href]",
        ]
    )
    quota_patterns: list[str] = Field(
        default_factory=lambda: [
            "reached your limit",
            "video generation limit",
            "daily limit",
            "try again later",
            "已达到",
            "上限",
            "次数已用完",
        ]
    )
    safety_patterns: list[str] = Field(
        default_factory=lambda: [
            "can't generate that video",
            "cannot generate a video",
            "violates",
            "unable to create that video",
            "无法生成该视频",
            "无法为你生成",
            "安全政策",
        ]
    )


DEFAULT_SELECTORS = SelectorConfig()


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = val
    return merged


def load_selector_config(settings: Settings) -> SelectorConfig:
    """Load default selector configuration merged with optional user selectors.json."""
    base_dict = DEFAULT_SELECTORS.model_dump()
    override_path = settings.selectors_override_path
    if not override_path.is_file():
        return DEFAULT_SELECTORS
    try:
        raw = json.loads(override_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GeminiWebError(
            ErrorCode.UI_SELECTOR_MISMATCH,
            f"Failed to parse selector override file {override_path}: {exc}",
            details={"selectors_override_path": str(override_path)},
        ) from exc
    if not isinstance(raw, dict):
        raise GeminiWebError(
            ErrorCode.UI_SELECTOR_MISMATCH,
            f"Selector override file {override_path} must contain a JSON object.",
            details={"selectors_override_path": str(override_path)},
        )
    return SelectorConfig.model_validate(_deep_merge(base_dict, raw))


def validate_submission_params(
    *,
    aspect_ratio: str | None,
    ref_images: list[Path],
    caps: UiCapabilities,
) -> None:
    """Fail fast before sending if requested parameters exceed live UI capabilities."""
    for path in ref_images:
        if not path.is_file():
            raise GeminiWebError(
                ErrorCode.UNSUPPORTED_PARAMETER,
                f"Reference image does not exist or is not a file: {path}",
                details={"parameter": "ref_images", "path": str(path)},
            )

    if ref_images:
        if not caps.supports_ref_images or caps.max_ref_images <= 0:
            raise GeminiWebError(
                ErrorCode.UNSUPPORTED_PARAMETER,
                "Gemini Web video UI does not support reference image attachments in the probed rollout.",
                details={"parameter": "ref_images", "count": len(ref_images)},
            )
        if len(ref_images) > caps.max_ref_images:
            raise GeminiWebError(
                ErrorCode.UNSUPPORTED_PARAMETER,
                (
                    f"Requested {len(ref_images)} reference images, exceeding the probed "
                    f"Gemini Web limit of {caps.max_ref_images}."
                ),
                details={
                    "parameter": "ref_images",
                    "requested": len(ref_images),
                    "max_ref_images": caps.max_ref_images,
                },
            )

    if aspect_ratio is not None:
        if not caps.supports_aspect_ratio:
            raise GeminiWebError(
                ErrorCode.UNSUPPORTED_PARAMETER,
                (
                    f"Requested aspect_ratio={aspect_ratio!r}, but Gemini Web UI exposes no "
                    "native aspect-ratio control (strict fail-fast; omit aspect_ratio to proceed)."
                ),
                details={"parameter": "aspect_ratio", "aspect_ratio": aspect_ratio},
            )
        if (
            caps.supported_aspect_ratios
            and aspect_ratio not in caps.supported_aspect_ratios
        ):
            raise GeminiWebError(
                ErrorCode.UNSUPPORTED_PARAMETER,
                (
                    f"Requested aspect_ratio={aspect_ratio!r} is not supported by Gemini Web UI "
                    f"(supported: {caps.supported_aspect_ratios})."
                ),
                details={
                    "parameter": "aspect_ratio",
                    "aspect_ratio": aspect_ratio,
                    "supported": caps.supported_aspect_ratios,
                },
            )
