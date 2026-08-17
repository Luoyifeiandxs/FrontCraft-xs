"""FrontCraft-xs desktop client entry point."""

from __future__ import annotations

import argparse
import logging
import threading
from typing import Any

from frontcraft import __version__
from frontcraft.ui import WORKBENCH_HTML, WorkbenchApi

logger = logging.getLogger(__name__)

APP_TITLE = "FrontCraft-xs"
BLANK_HTML = (
    "<!doctype html><html><head><meta charset=\"utf-8\">"
    "</head><body></body></html>"
)


def create_window(
    *,
    title: str = APP_TITLE,
    html: str = WORKBENCH_HTML,
    width: int = 1200,
    height: int = 800,
    js_api: Any | None = None,
    **kwargs: Any,
):
    """Create the pywebview project workbench with its bridge API."""
    import webview

    bridge = js_api if js_api is not None else WorkbenchApi()
    return webview.create_window(
        title,
        html=html,
        width=width,
        height=height,
        js_api=bridge,
        **kwargs,
    )


def _schedule_close(window: Any, seconds: float) -> None:
    threading.Timer(seconds, window.destroy).start()


def run_app(
    *,
    title: str = APP_TITLE,
    html: str = WORKBENCH_HTML,
    width: int = 1200,
    height: int = 800,
    js_api: Any | None = None,
    close_after_seconds: float | None = None,
    debug: bool = False,
):
    """Run the pywebview event loop until the window is closed."""
    import webview

    bridge = js_api if js_api is not None else WorkbenchApi()
    window = create_window(
        title=title,
        html=html,
        width=width,
        height=height,
        js_api=bridge,
    )
    try:
        if close_after_seconds is None:
            webview.start(debug=debug)
        else:
            webview.start(
                lambda: _schedule_close(window, close_after_seconds),
                debug=debug,
            )
    finally:
        close = getattr(bridge, "close", None)
        if callable(close):
            close()
    return window


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="FrontCraft-xs desktop client")
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument("--title", default=APP_TITLE, help="Window title")
    parser.add_argument(
        "--width",
        type=int,
        default=1200,
        help="Window width in pixels",
    )
    parser.add_argument(
        "--height",
        type=int,
        default=800,
        help="Window height in pixels",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable pywebview debug mode",
    )
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Open the window and close it automatically",
    )
    parser.add_argument(
        "--close-after",
        type=float,
        default=1.0,
        help="Seconds to keep the smoke-test window open",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    close_after = args.close_after if args.smoke_test else None
    run_app(
        title=args.title,
        width=args.width,
        height=args.height,
        close_after_seconds=close_after,
        debug=args.debug,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())