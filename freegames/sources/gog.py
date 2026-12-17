"""GOG: homepage giveaways plus any 100%-off games in the catalog.

1. Giveaways: GOG shows them as a banner on the homepage ("Claim ... for free").
   The page is server-rendered, so the banner link is in the raw HTML when a
   giveaway is running. GOG changes this markup now and then, so several
   known variants are matched.
2. Catalog: games that are discounted and whose final price is 0, via the same
   public catalog API the store's own search page uses.
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Optional

from ..models import FreeGame, http_get, http_get_json

STORE = "GOG"
HOME = "https://www.gog.com/en/"
CATALOG = (
    "https://catalog.gog.com/v1/catalog?limit=48&price=between:0,0&discounted=eq:true"
    "&productType=in:game,pack&countryCode={cc}&locale=en-US&currencyCode={currency}"
)

# Variants of the giveaway markup GOG has used: <a class="giveaway-banner" href=...>,
# <giveaway> component with <a class="giveaway__overlay-link" href=...>, and id="giveaway".
GIVEAWAY_LINK_RES = [
    re.compile(r'<a[^>]*class="[^"]*giveaway-banner[^"]*"[^>]*href="([^"]+)"', re.S),
    re.compile(r'<a[^>]*href="([^"]+)"[^>]*class="[^"]*giveaway-banner[^"]*"', re.S),
    re.compile(r'<a[^>]*class="[^"]*giveaway__overlay-link[^"]*"[^>]*href="([^"]+)"', re.S),
    re.compile(r'<a[^>]*href="([^"]+)"[^>]*class="[^"]*giveaway__overlay-link[^"]*"', re.S),
    re.compile(r'id="giveaway"[^>]*href="([^"]+)"', re.S),
]
GIVEAWAY_TITLE_RES = [
    re.compile(r'class="[^"]*giveaway-banner__title[^"]*"[^>]*>(.*?)</', re.S),
    re.compile(r'class="[^"]*giveaway__title[^"]*"[^>]*>(.*?)</', re.S),
]
END_RE = re.compile(r'<gog-countdown-timer[^>]*end-date="(\d+)"')
TAG_RE = re.compile(r"<[^>]+>")


def _clean_title(t: str) -> str:
    t = html.unescape(TAG_RE.sub("", t)).replace("\n", " ").strip()
    t = re.sub(r"^Claim\s+", "", t)
    t = re.sub(r"\s+and don't miss the best GOG offers in the future!?$", "", t)
    return re.sub(r"\s+", " ", t)


def _title_from_url(url: str) -> str:
    slug = url.rstrip("/").split("/")[-1]
    return slug.replace("_", " ").replace("-", " ").title()


def parse_homepage(page: str) -> list[FreeGame]:
    url = None
    for rx in GIVEAWAY_LINK_RES:
        m = rx.search(page)
        if m:
            url = html.unescape(m.group(1))
            break
    if not url:
        return []
    if url.startswith("/"):
        url = "https://www.gog.com" + url
    title: Optional[str] = None
    for rx in GIVEAWAY_TITLE_RES:
        m = rx.search(page)
        if m and _clean_title(m.group(1)):
            title = _clean_title(m.group(1))
            break
    ends_at = None
    m = END_RE.search(page)
    if m:
        ts = int(m.group(1))
        ends_at = datetime.fromtimestamp(ts / 1000 if ts > 10**11 else ts, tz=timezone.utc)
    slug = url.rstrip("/").split("/")[-1]
    return [
        FreeGame(
            store=STORE,
            key=f"gog:{slug}",
            title=title or _title_from_url(url),
            url=url,
            ends_at=ends_at,
            note="Claim it from the giveaway banner on the GOG homepage.",
        )
    ]


def parse_catalog(data: dict) -> list[FreeGame]:
    games = []
    for p in data.get("products") or []:
        price = p.get("price") or {}
        final = (price.get("finalMoney") or {}).get("amount")
        if final is None or float(final) != 0 or not price.get("discount"):
            continue
        games.append(
            FreeGame(
                store=STORE,
                key=f"gog:{p['slug']}",
                title=p["title"],
                url=p.get("storeLink") or f"https://www.gog.com/en/game/{p['slug']}",
                image=p.get("coverHorizontal"),
                original_price=price.get("base"),
            )
        )
    return games


def fetch(config: dict) -> list[FreeGame]:
    games = parse_homepage(http_get(HOME))
    games += parse_catalog(
        http_get_json(CATALOG.format(cc=config["country"], currency=config["currency"]))
    )
    # The giveaway game can also show up in the catalog; keep one per URL.
    seen, out = set(), []
    for g in games:
        u = g.url.rstrip("/").lower()
        if u not in seen:
            seen.add(u)
            out.append(g)
    return out
