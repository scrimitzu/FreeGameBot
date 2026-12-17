"""Humble Store: games discounted by 100% (free to keep).

Humble's store search only renders in a browser, so this loads the search
sorted by biggest discount and keeps the tiles marked -100%.
Needs Playwright (see freegames/browser.py).
"""
from __future__ import annotations

from ..browser import open_page
from ..models import FreeGame

STORE = "Humble Store"
BASE = "https://www.humblebundle.com"
SEARCH = BASE + "/search?sort=top-discounts"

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
    for t in tiles:
        lines = [l.strip() for l in t["text"].splitlines() if l.strip()]
        if "-100%" not in lines:
            continue
        slug = t["href"].rstrip("/").split("/")[-1]
        games.append(
            FreeGame(
                store=STORE,
                key=f"humble:{slug}",
                title=lines[0],
                url=BASE + t["href"] if t["href"].startswith("/") else t["href"],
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
