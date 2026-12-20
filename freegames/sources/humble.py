"""Humble Store: games discounted by 100% (free to keep).

Humble's store search only renders in a browser, so this loads the search
sorted by biggest discount and keeps the tiles marked -100%.
Needs Playwright (see freegames/browser.py).
"""
from __future__ import annotations

import re

from ..browser import open_page
from ..models import FreeGame

STORE = "Humble Store"
BASE = "https://www.humblebundle.com"
SEARCH = BASE + "/search?sort=top-discounts"
NON_GAME_RE = re.compile(
    r"\b(demo|prologue|trial|playtest|beta|soundtrack|ost|artbook|art book|wallpaper|dlc|season pass|starter pack)\b",
    re.I,
)
BADGE_OR_PRICE_RE = re.compile(
    r"^(?:-\d+%|new|sale|free|dlc|bundle|pre-order|incl\.?\s*tax|[€$£¥]\s*[\d.,]+|[\d.,]+\s*[€$£¥])$",
    re.I,
)

# Runs in the page: one entry per product tile.
READ_TILES_JS = """
() => {
  const out = {};
  for (const a of document.querySelectorAll('a[data-testid="product-link"]')) {
    let card = a;
    while (card && !(card.innerText && /\\S/.test(card.innerText) && card.querySelector('img'))) card = card.parentElement;
    if (!card) continue;
    const href = a.getAttribute('href');
    const img = card.querySelector('img');
    let src = img && (img.currentSrc || img.src) || null;
    const m = src && src.match(/[?&]url=([^&]+)/);   // unwrap Next.js image proxy
    if (m) src = decodeURIComponent(m[1]);
    out[href] = {href, text: card.innerText, image: src};
  }
  return Object.values(out);
}
"""


def parse_tiles(tiles: list[dict]) -> list[FreeGame]:
    games = []
    seen_keys: set[str] = set()
    for t in tiles:
        href = (t.get("href") or "").strip()
        if not href:
            continue
        clean_href = href.split("?", 1)[0].split("#", 1)[0]
        if "/store/" not in clean_href:
            continue  # skip non-store results (books, software, bundles)
        lines = [l.strip() for l in (t.get("text") or "").splitlines() if l.strip()]
        if "-100%" not in lines:
            continue
        title = next((l for l in lines if not BADGE_OR_PRICE_RE.match(l)), None)
        if not title:
            continue
        slug = clean_href.rstrip("/").split("/")[-1]
        if not slug:
            continue
        if NON_GAME_RE.search(title) or NON_GAME_RE.search(slug.replace("-", " ").replace("_", " ")):
            continue
        key = f"humble:{slug}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        games.append(
            FreeGame(
                store=STORE,
                key=key,
                title=title,
                url=BASE + clean_href if clean_href.startswith("/") else clean_href,
                image=t.get("image"),
            )
        )
    return games


def fetch(config: dict) -> list[FreeGame]:
    with open_page(SEARCH, wait_for='a[data-testid="product-link"]') as page:
        page.wait_for_timeout(1500)
        tiles = page.evaluate(READ_TILES_JS)
    if not tiles:
        raise RuntimeError("Humble search page showed no products; the page layout may have changed")
    return parse_tiles(tiles)
