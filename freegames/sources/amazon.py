"""Amazon Luna (formerly Prime Gaming): monthly games to keep for Prime members.

The claims page only renders in a browser. Selectors follow the open-source
LootScraper project, which tracks this page. Needs Playwright
(see freegames/browser.py). Claiming needs an Amazon Prime membership.

Luna always lists some games to keep, so an empty result is treated as a
failure (page changed or blocked) rather than "nothing free".
"""
from __future__ import annotations

from ..browser import open_page
from ..models import FreeGame

STORE = "Amazon Luna (Prime)"
BASE = "https://luna.amazon.com"
CLAIMS = BASE + "/claims/home"
GAMES_TAB = 'button[data-a-target="offer-filter-button-Game"]'
OFFER_LINKS = '[data-a-target="offer-list-FGWP_FULL"] .item-card__action > a:first-child'

READ_OFFERS_JS = """
(sel) => [...document.querySelectorAll(sel)].map(a => ({
  href: a.getAttribute('href'),
  title: (a.querySelector('.item-card-details__body__primary h3') || {}).textContent || '',
  image: (a.querySelector('[data-a-target="card-image"] img') || {}).src || null,
}))
"""


def parse_offers(offers: list[dict]) -> list[FreeGame]:
    games = []
    seen_keys: set[str] = set()
    for o in offers:
        title = " ".join((o.get("title") or "").split())
        if not title:
            continue
        href = (o.get("href") or "").strip()
        url = href if href.startswith("http") else (BASE + href if href else CLAIMS)
        # Strip ?ingress=...&ref_=... tracking params so key stays stable across ref rotations.
        clean_path = href.split("?", 1)[0].split("#", 1)[0].rstrip("/")
        slug = clean_path.split("/")[-1] or title.lower().replace(" ", "-")
        key = f"amazon:{slug}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        games.append(
            FreeGame(
                store=STORE,
                key=key,
                title=title,
                url=url,
                image=o.get("image"),
                note="Needs Amazon Prime. Claim it on Luna.",
            )
        )
    return games


def fetch(config: dict) -> list[FreeGame]:
    with open_page(CLAIMS, wait_for=".offer-list__content") as page:
        tab = page.locator(GAMES_TAB)
        if tab.count():
            tab.first.click()
            page.wait_for_timeout(1500)
        # Cards load lazily; scroll to the bottom a few times.
        for _ in range(8):
            page.evaluate("""() => { for (const el of [document.scrollingElement, document.getElementById('root')])
                                       if (el) el.scrollTop = el.scrollHeight; }""")
            page.wait_for_timeout(500)
        offers = page.evaluate(READ_OFFERS_JS, OFFER_LINKS)
    games = parse_offers(offers)
    if not games:
        raise RuntimeError("No Luna games found; the page layout may have changed or Amazon blocked the request")
    return games
