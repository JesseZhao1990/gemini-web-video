"""Command-line interface for gemini-web-video."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, Sequence

from gemini_web_video.cdp import ChromeSession
from gemini_web_video.config import load_settings
from gemini_web_video.errors import ErrorCode, GeminiWebError
from gemini_web_video.selectors import load_selector_config
from gemini_web_video.service import GeminiVideoService


def _emit(payload: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    if not payload.get("ok", True):
        print(
            f"[{payload.get('error_code', 'error')}] {payload.get('error_message', 'Unknown error')}",
            file=sys.stderr,
        )
        return
    if "job_id" in payload:
        print(
            f"{payload['job_id']} status={payload.get('status')} "
            f"url={payload.get('conversation_url') or '-'} out={payload.get('output_path') or '-'}"
        )
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


async def _run_probe(open_tab: bool) -> dict[str, Any]:
    settings = load_settings()
    selectors = load_selector_config(settings)
    async with ChromeSession(settings) as session:
        existing = next(
            (
                p
                for p in session.default_context.pages
                if not p.is_closed() and "gemini.google.com" in (p.url or "")
            ),
            None,
        )
        created = False
        if existing is not None and not open_tab:
            page = existing
        else:
            page, _ = await session.acquire_gemini_page(conversation_url=None)
            created = True
            await page.goto(settings.gemini_url, wait_until="domcontentloaded", timeout=30_000)
            await asyncio.sleep(2.5)
        try:
            matched: dict[str, str | None] = {}
            for name, cands in (
                ("composer", selectors.composer),
                ("tools_menu_button", selectors.tools_menu_button),
                ("video_tool_active_chip", selectors.video_tool_active_chip),
                ("aspect_ratio_button", selectors.aspect_ratio_button),
                ("file_input", selectors.file_input),
            ):
                found = None
                for sel in cands:
                    if await page.locator(sel).count() > 0:
                        found = sel
                        break
                matched[name] = found
            return {
                "ok": True,
                "cdp_endpoint": session.endpoint,
                "url": page.url,
                "title": await page.title(),
                "matched_selectors": matched,
                "capabilities": selectors.capabilities.model_dump(),
            }
        finally:
            if created and not open_tab and not page.is_closed():
                await page.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gemini-web-video",
        description="Generate videos via Gemini Web (gemini.google.com) over Chrome CDP.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Check Chrome CDP & Gemini Web readiness")
    p_status.add_argument("--json", action="store_true", dest="as_json")

    p_probe = sub.add_parser("probe", help="Inspect live Gemini Web UI selectors")
    p_probe.add_argument("--open", action="store_true", help="Keep opened tab open")
    p_probe.add_argument("--json", action="store_true", dest="as_json")

    p_submit = sub.add_parser("submit", help="Submit a video job asynchronously")
    p_submit.add_argument("--prompt", required=True)
    p_submit.add_argument("--ref", action="append", default=[], dest="ref_images")
    p_submit.add_argument("--aspect", dest="aspect_ratio", default=None)
    p_submit.add_argument("--no-new-chat", action="store_true")
    p_submit.add_argument("--json", action="store_true", dest="as_json")

    p_poll = sub.add_parser("poll", help="Poll an existing job")
    p_poll.add_argument("job_id")
    p_poll.add_argument("--wait", type=int, default=20)
    p_poll.add_argument("--json", action="store_true", dest="as_json")

    p_dl = sub.add_parser("download", help="Download a ready job to an MP4 path")
    p_dl.add_argument("job_id")
    p_dl.add_argument("--out", required=True)
    p_dl.add_argument("--json", action="store_true", dest="as_json")

    p_gen = sub.add_parser("generate", help="Submit, poll, and download end-to-end")
    p_gen.add_argument("--prompt", required=True)
    p_gen.add_argument("--ref", action="append", default=[], dest="ref_images")
    p_gen.add_argument("--aspect", dest="aspect_ratio", default=None)
    p_gen.add_argument("--no-new-chat", action="store_true")
    p_gen.add_argument("--out", required=True)
    p_gen.add_argument("--timeout", type=int, default=300)
    p_gen.add_argument("--json", action="store_true", dest="as_json")

    p_jobs = sub.add_parser("jobs", help="List recent jobs")
    p_jobs.add_argument("--limit", type=int, default=10)
    p_jobs.add_argument("--json", action="store_true", dest="as_json")

    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    service: GeminiVideoService | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    svc = service or GeminiVideoService()

    try:
        if args.command == "status":
            res = asyncio.run(svc.status())
            _emit(res, as_json=args.as_json)
            return 0 if res.get("ok") else 1

        if args.command == "probe":
            res = asyncio.run(_run_probe(open_tab=args.open))
            _emit(res, as_json=args.as_json)
            return 0

        if args.command == "submit":
            job = asyncio.run(
                svc.submit_video(
                    prompt=args.prompt,
                    ref_images=args.ref_images,
                    aspect_ratio=args.aspect_ratio,
                    new_chat=not args.no_new_chat,
                )
            )
            _emit({"ok": True, **job.model_dump(mode="json")}, as_json=args.as_json)
            return 0

        if args.command == "poll":
            job = asyncio.run(svc.poll_video(args.job_id, wait_seconds=args.wait))
            ok = job.status.value not in ("failed", "need_user_action")
            _emit({"ok": ok, **job.model_dump(mode="json")}, as_json=args.as_json)
            return 0 if ok else 1

        if args.command == "download":
            job = asyncio.run(svc.download_video(args.job_id, args.out))
            _emit({"ok": True, **job.model_dump(mode="json")}, as_json=args.as_json)
            return 0

        if args.command == "generate":
            job = asyncio.run(
                svc.generate_video(
                    prompt=args.prompt,
                    output_path=args.out,
                    ref_images=args.ref_images,
                    aspect_ratio=args.aspect_ratio,
                    new_chat=not args.no_new_chat,
                    timeout_sec=args.timeout,
                )
            )
            _emit({"ok": True, **job.model_dump(mode="json")}, as_json=args.as_json)
            return 0

        if args.command == "jobs":
            jobs = [j.model_dump(mode="json") for j in svc.list_jobs(limit=args.limit)]
            _emit({"ok": True, "jobs": jobs}, as_json=args.as_json)
            return 0
    except GeminiWebError as exc:
        _emit({"ok": False, **exc.to_dict()}, as_json=args.as_json)
        return 1
    except Exception as exc:
        _emit(
            {
                "ok": False,
                "error_code": ErrorCode.UI_SELECTOR_MISMATCH.value,
                "error_message": str(exc),
                "details": {"exception_type": type(exc).__name__},
            },
            as_json=args.as_json,
        )
        return 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
