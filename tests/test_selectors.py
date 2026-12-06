from pathlib import Path
import json

import pytest

from gemini_web_video.config import Settings
from gemini_web_video.errors import ErrorCode, GeminiWebError
from gemini_web_video.selectors import (
    SelectorConfig,
    UiCapabilities,
    load_selector_config,
    validate_submission_params,
)


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        state_dir=tmp_path / "state",
        cdp_url_override=None,
        devtools_active_port_path=tmp_path / "DevToolsActivePort",
        cdp_http_fallback_url="http://127.0.0.1:9222",
        ffprobe_bin="ffprobe",
        gemini_url="https://gemini.google.com/app",
    )


def test_validate_params_fails_fast_when_aspect_ratio_unsupported():
    caps = UiCapabilities(
        supports_aspect_ratio=False,
        supported_aspect_ratios=[],
        supports_ref_images=True,
        max_ref_images=1,
    )
    with pytest.raises(GeminiWebError) as exc:
        validate_submission_params(aspect_ratio="9:16", ref_images=[], caps=caps)
    assert exc.value.code is ErrorCode.UNSUPPORTED_PARAMETER


def test_validate_params_fails_fast_when_specific_ratio_not_supported():
    caps = UiCapabilities(
        supports_aspect_ratio=True,
        supported_aspect_ratios=["16:9"],
        supports_ref_images=True,
        max_ref_images=1,
    )
    validate_submission_params(aspect_ratio="16:9", ref_images=[], caps=caps)
    with pytest.raises(GeminiWebError) as exc:
        validate_submission_params(aspect_ratio="9:16", ref_images=[], caps=caps)
    assert exc.value.code is ErrorCode.UNSUPPORTED_PARAMETER


def test_validate_params_fails_fast_when_ref_images_exceed_limit(tmp_path):
    img1 = tmp_path / "a.jpg"
    img2 = tmp_path / "b.jpg"
    img1.write_bytes(b"img1")
    img2.write_bytes(b"img2")

    caps = UiCapabilities(
        supports_aspect_ratio=False,
        supported_aspect_ratios=[],
        supports_ref_images=True,
        max_ref_images=1,
    )
    validate_submission_params(aspect_ratio=None, ref_images=[img1], caps=caps)
    with pytest.raises(GeminiWebError) as exc:
        validate_submission_params(aspect_ratio=None, ref_images=[img1, img2], caps=caps)
    assert exc.value.code is ErrorCode.UNSUPPORTED_PARAMETER


def test_validate_params_rejects_missing_ref_image_file(tmp_path):
    caps = UiCapabilities(
        supports_aspect_ratio=False,
        supported_aspect_ratios=[],
        supports_ref_images=True,
        max_ref_images=2,
    )
    with pytest.raises(GeminiWebError) as exc:
        validate_submission_params(
            aspect_ratio=None,
            ref_images=[tmp_path / "missing.jpg"],
            caps=caps,
        )
    assert exc.value.code is ErrorCode.UNSUPPORTED_PARAMETER


def test_default_selectors_reflect_probed_gemini_capabilities(tmp_path):
    cfg = load_selector_config(_make_settings(tmp_path))
    assert cfg.capabilities.supports_aspect_ratio is True
    assert cfg.capabilities.supported_aspect_ratios == ["16:9", "9:16"]
    assert cfg.capabilities.supports_ref_images is True
    assert cfg.capabilities.max_ref_images == 3
    assert "16:9" in cfg.aspect_ratio_controls
    assert "9:16" in cfg.aspect_ratio_controls


def test_load_selector_config_merges_user_override_json(tmp_path):
    settings = _make_settings(tmp_path)
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    override = {
        "capabilities": {
            "supports_aspect_ratio": True,
            "supported_aspect_ratios": ["16:9", "9:16"],
            "max_ref_images": 3,
        },
        "composer": ["div[aria-label='Custom prompt']"],
    }
    settings.selectors_override_path.write_text(
        json.dumps(override), encoding="utf-8"
    )
    cfg = load_selector_config(settings)
    assert isinstance(cfg, SelectorConfig)
    assert cfg.capabilities.supports_aspect_ratio is True
    assert cfg.capabilities.supported_aspect_ratios == ["16:9", "9:16"]
    assert cfg.capabilities.max_ref_images == 3
    assert cfg.composer == ["div[aria-label='Custom prompt']"]
    assert cfg.send_button  # default non-overridden fields stay intact
