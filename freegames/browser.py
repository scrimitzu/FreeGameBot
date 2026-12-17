"""Headless browser helper for stores whose pages only render with JavaScript
(Amazon Luna, Humble). Uses Playwright, which is only installed and loaded when
one of those stores is enabled:

    pip install playwright && python -m playwright install --with-deps chromium
"""
from __future__ import annotations

from contextlib import contextmanager

from .models import USER_AGENT


@contextmanager
def open_page(url: str, *, wait_for: str | None = None, timeout_ms: int = 45_000):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise RuntimeError(
            "This store needs Playwright: pip install playwright && "
            "python -m playwright install --with-deps chromium"
        ) from e
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(user_agent=USER_AGENT.replace(" free-games-alerter", ""),
                                      locale="en-US", viewport={"width": 1366, "height": 900})
            page = ctx.new_page()
            page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
            if wait_for:
                page.wait_for_selector(wait_for, timeout=timeout_ms)
            yield page
        finally:
            browser.close()
