#!/usr/bin/env python3
"""Regenerate the dashboard screenshots used in the README.

Starts the demo server (``scripts/dashboard_demo.py``, simulated data only,
no OANDA credentials, no database), opens every dashboard tab in a headless
Chromium with Playwright and saves PNG files to ``docs/images/``.

Setup (once)::

    pip install playwright
    playwright install chromium

Run::

    python scripts/capture_dashboard.py

To use a Chromium you already have, set ``CHROMIUM_PATH`` to its executable.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dashboard_demo import serve  # noqa: E402
from playwright.sync_api import Page, sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images"
PORT = int(os.getenv("DEMO_PORT", "8765"))

# (file name, main tab, sub tab or None, wait in ms)
SHOTS = [
    ("dashboard-overview.png", "overview", None, 1500),
    ("dashboard-trades-open.png", "trades", "trades-open", 1200),
    ("dashboard-trades-closed.png", "trades", "trades-closed", 1200),
    ("dashboard-orders.png", "orders", None, 1200),
    ("dashboard-errors.png", "errors", None, 1200),
    ("dashboard-requests.png", "requests", None, 1200),
    ("dashboard-account.png", "account", None, 1200),
    ("dashboard-prices.png", "prices", None, 6000),
]


def open_tab(page: Page, tab: str, sub: str | None) -> None:
    page.click(f"#mainNav button[onclick*=\"showTab('{tab}'\"]")
    if sub:
        page.click(f"#tab-{tab} .subtab[onclick*=\"showSub('{sub}'\"]")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    httpd = serve(PORT)
    url = f"http://127.0.0.1:{PORT}/dashboard"
    launch: dict = {"headless": True}
    if os.getenv("CHROMIUM_PATH"):
        launch["executable_path"] = os.environ["CHROMIUM_PATH"]
        launch["args"] = [
            "--no-sandbox",
            "--no-zygote",
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--in-process-gpu",
        ]
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(**launch)
            for name, tab, sub, wait_ms in SHOTS:
                page = browser.new_page(
                    viewport={"width": 1440, "height": 640}, device_scale_factor=1
                )
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_timeout(1200)
                open_tab(page, tab, sub)
                page.wait_for_timeout(wait_ms)
                page.screenshot(path=str(OUT / name), full_page=True)
                page.close()
                print(f"saved docs/images/{name}")
            browser.close()
    finally:
        httpd.shutdown()


if __name__ == "__main__":
    main()
