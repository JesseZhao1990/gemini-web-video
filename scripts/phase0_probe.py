"""Phase 0 non-destructive live CDP probe for https://gemini.google.com/app."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from gemini_web_video.cdp import ChromeSession
from gemini_web_video.config import load_settings
from gemini_web_video.errors import GeminiWebError
from gemini_web_video.selectors import load_selector_config

_INSPECT_CONTROLS_JS = """
() => {
  const pick = (el) => {
    const rect = el.getBoundingClientRect();
    return {
      tag: el.tagName.toLowerCase(),
      role: el.getAttribute('role'),
      type: el.getAttribute('type'),
      ariaLabel: el.getAttribute('aria-label'),
      dataTestId: el.getAttribute('data-test-id'),
      text: (el.innerText || '').trim().slice(0, 120),
      visible: rect.width > 0 && rect.height > 0,
      accept: el.getAttribute('accept'),
      multiple: el.hasAttribute('multiple'),
    };
  };
  const nodes = Array.from(document.querySelectorAll(
    "button, gem-menu-item, input-companion-item, [role='button'], [role='menuitem'], [role='menuitemcheckbox'], [role='menuitemradio'], [role='textbox'], [contenteditable='true'], input[type='file'], a[href]"
  ));
  return nodes.map(pick).filter(x => x.visible || x.tag === 'input');
}
"""


async def run_probe() -> dict[str, Any]:
    settings = load_settings()
    selectors = load_selector_config(settings)
    async with ChromeSession(settings, connect_timeout_sec=30.0) as session:
        page, _ = await session.acquire_gemini_page(conversation_url=None)
        try:
            await page.goto(settings.gemini_url, wait_until="domcontentloaded", timeout=30_000)
            await asyncio.sleep(2.5)

            async def has_any(cands: list[str]) -> str | None:
                for sel in cands:
                    loc = page.locator(sel).first
                    if await loc.count() > 0:
                        return sel
                return None

            composer_match = await has_any(selectors.composer)
            video_chip_match = await has_any(selectors.video_tool_active_chip)
            plus_match = await has_any(selectors.tools_menu_button)

            if not video_chip_match and plus_match:
                await page.locator(plus_match).first.click()
                await asyncio.sleep(0.8)
                vid_match = await has_any(selectors.video_tool_item)
                if vid_match:
                    await page.locator(vid_match).first.click()
                    await asyncio.sleep(0.8)
                    video_chip_match = await has_any(selectors.video_tool_active_chip)
                else:
                    await page.keyboard.press("Escape")

            ar_button_match = await has_any(selectors.aspect_ratio_button)
            file_input_match = await has_any(selectors.file_input)
            controls = await page.evaluate(_INSPECT_CONTROLS_JS)

            return {
                "cdp_endpoint": session.endpoint,
                "url": page.url,
                "title": await page.title(),
                "matched_selectors": {
                    "composer": composer_match,
                    "tools_menu_button": plus_match,
                    "video_tool_active_chip": video_chip_match,
                    "aspect_ratio_button": ar_button_match,
                    "file_input": file_input_match,
                },
                "control_count": len(controls),
            }
        finally:
            if not page.is_closed():
                await page.close()


def main() -> int:
    try:
        report = asyncio.run(run_probe())
    except GeminiWebError as exc:
        print(json.dumps({"ok": False, **exc.to_dict()}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps({"ok": True, **report}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
