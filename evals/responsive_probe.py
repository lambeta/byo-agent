"""Re-runnable responsive-layout probe for the dashboard.

Mechanism: serve the offline scripted demo (evals/demo_dashboard.py) and drive a
real Chrome through Playwright at the widths the layout must survive. Every page
must show zero page-level horizontal overflow (scrollWidth == clientWidth), and
the two breakpoints must hold: at or below 900px the Overview renders the text
list first with the graphic map folded away, and below 1560px the chat dock
starts collapsed. Screenshots land in --out for eyeball review.

Playwright is not a project dependency; run this with any Python that has it
(and a Chrome install), e.g.:

    python3 evals/responsive_probe.py --out /tmp/byo-responsive

Rejected alternative: a pytest under evals/deterministic (the gate must stay
runnable with the project venv alone, which has no browser).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

WIDTHS = [320, 375, 420, 480, 640, 700, 800, 900, 901, 1024, 1280, 1440, 1559, 1560, 1561]
VIEWS = ["overview", "tools", "ontology"]
BREAKPOINT_DOCK = 1560
BREAKPOINT_MAP = 900
PORT = 7799

REPO = Path(__file__).resolve().parent.parent


def wait_for_server(url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except OSError:
            time.sleep(0.25)
    raise SystemExit(f"demo server did not answer at {url}")


def check_width(page, base: str, width: int, out: Path | None) -> list[str]:
    problems: list[str] = []
    page.set_viewport_size({"width": width, "height": 800})
    for view in VIEWS:
        page.goto(f"{base}/#{view}")
        page.wait_for_timeout(600)
        overflow = page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        if overflow > 0:
            problems.append(f"{view} @{width}px: page-level horizontal overflow {overflow}px")
        if out:
            page.screenshot(path=str(out / f"{view}-{width}px.png"))

    page.goto(f"{base}/#overview")
    page.wait_for_timeout(600)
    dock_closed = page.evaluate("document.body.classList.contains('dock-closed')")
    expect_closed = width < BREAKPOINT_DOCK
    if dock_closed != expect_closed:
        problems.append(
            f"@{width}px: dock closed={dock_closed}, expected {expect_closed} "
            f"(breakpoint {BREAKPOINT_DOCK})"
        )
    text_first = page.evaluate("!!document.querySelector('details.map-graphic')")
    expect_text_first = width <= BREAKPOINT_MAP
    if text_first != expect_text_first:
        problems.append(
            f"@{width}px: text-first map={text_first}, expected {expect_text_first} "
            f"(breakpoint {BREAKPOINT_MAP})"
        )
    if width <= BREAKPOINT_MAP:
        chevron_visible = page.evaluate(
            "getComputedStyle(document.getElementById('nav-collapse')).display !== 'none'"
        )
        if chevron_visible:
            problems.append(f"@{width}px: rail collapse chevron still visible on mobile")
    if out:
        page.screenshot(path=str(out / f"boundary-{width}px.png"))
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=None, help="screenshot directory")
    parser.add_argument("--url", default=None, help="use an already-running demo instead")
    args = parser.parse_args()

    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)

    server = None
    base = args.url
    if base is None:
        uv = shutil.which("uv")
        cmd = ([uv, "run", "python"] if uv else [sys.executable]) + [
            str(REPO / "evals" / "demo_dashboard.py"), "--port", str(PORT)
        ]
        server = subprocess.Popen(cmd, cwd=REPO)
        base = f"http://127.0.0.1:{PORT}"
    try:
        wait_for_server(base)
        from playwright.sync_api import sync_playwright

        problems: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            # A fresh context per width: no remembered dock choice leaking across checks.
            for width in WIDTHS:
                context = browser.new_context()
                page = context.new_page()
                problems += check_width(page, base, width, args.out)
                context.close()
            browser.close()
    finally:
        if server is not None:
            server.terminate()
            server.wait(timeout=10)

    for problem in problems:
        print(f"FAIL {problem}")
    if problems:
        return 1
    print(f"ok: {len(WIDTHS)} widths x {len(VIEWS)} views, no overflow, breakpoints hold")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
