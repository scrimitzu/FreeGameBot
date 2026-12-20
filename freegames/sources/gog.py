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
from urllib.parse import urlsplit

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
GIVEAWAY_BLOCK_RE = re.compile(r"<giveaway\b[^>]*>(.*?)</giveaway>", re.S | re.I)
GIVEAWAY_ALT_RE = re.compile(r'\balt="([^"]+?)\s+giveaway"', re.I)
GIVEAWAY_IMG_RE = re.compile(r'(https?://images\.gog-statics\.com/[^\s,"]+?\.(?:jpg|jpeg|png))', re.I)
END_RE = re.compile(r'<gog-countdown-timer[^>]*end-date="(\d+)"')
TAG_RE = re.compile(r"<[^>]+>")
NON_GAME_RE = re.compile(r"\b(demo|prologue|playtest|soundtrack|ost|artbook|art book|wallpaper|goodies)\b", re.I)
GENERIC_SLUGS = frozenset({"", "en", "giveaway", "#giveaway"})


def _clean_title(t: str) -> str:
    t = html.unescape(TAG_RE.sub("", t)).replace("\n", " ").strip()
    t = re.sub(r"^Claim\s+", "", t)
    t = re.sub(r"\s+and don't miss the best GOG offers in the future!?$", "", t)
    return re.sub(r"\s+", " ", t)


def _title_from_url(url: str) -> str:
    slug = urlsplit(url).path.rstrip("/").split("/")[-1]
    return slug.replace("_", " ").replace("-", " ").title()


def _abs_url(url: Optional[str], default: str) -> str:
    if not url:
        return default
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return "https://www.gog.com" + url
    return url


def _abs_image(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return "https://www.gog.com" + url
    return url


def _slug_from_url_or_title(url: str, title: Optional[str]) -> str:
    path_part = urlsplit(url).path.rstrip("/").split("/")[-1].lower()
    if path_part and path_part not in GENERIC_SLUGS:
        return path_part
    if title:
        return re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "giveaway"
    return "giveaway"


def _giveaway_image(page: str) -> Optional[str]:
    block = GIVEAWAY_BLOCK_RE.search(page)
    haystack = block.group(1) if block else ""
    if not haystack:
        return None
    imgs = GIVEAWAY_IMG_RE.findall(haystack)
    if not imgs:
        return None
    # Prefer the wide banner (943x418) or 2x banner when available.
    for preferred in ("943x418_2x", "943x418", "465w_2x", "567x333"):
        for u in imgs:
            if preferred in u:
                return u
    return imgs[0]


def parse_homepage(page: str) -> list[FreeGame]:
    url = None
    for rx in GIVEAWAY_LINK_RES:
        m = rx.search(page)
        if m:
            url = html.unescape(m.group(1))
            break
    if not url:
        return []
    url = _abs_url(url, HOME)
    title: Optional[str] = None
    for rx in GIVEAWAY_TITLE_RES:
        m = rx.search(page)
        if m and _clean_title(m.group(1)):
            title = _clean_title(m.group(1))
            break
    if not title:
        block = GIVEAWAY_BLOCK_RE.search(page)
        alt = GIVEAWAY_ALT_RE.search(block.group(1)) if block else None
        if alt:
            title = html.unescape(alt.group(1)).strip()
    ends_at = None
    m = END_RE.search(page)
    if m:
        ts = int(m.group(1))
        ends_at = datetime.fromtimestamp(ts / 1000 if ts > 10**11 else ts, tz=timezone.utc)
    final_title = title or _title_from_url(url)
    slug = _slug_from_url_or_title(url, final_title)
    return [
        FreeGame(
            store=STORE,
            key=f"gog:{slug}",
            title=final_title,
            url=url,
            image=_giveaway_image(page),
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
        title = (p.get("title") or "").strip()
        slug = (p.get("slug") or "").strip()
        if not title or not slug:
            continue
        if NON_GAME_RE.search(title) or NON_GAME_RE.search(slug.replace("_", " ").replace("-", " ")):
            continue
        games.append(
            FreeGame(
                store=STORE,
                key=f"gog:{slug}",
                title=title,
                url=_abs_url(p.get("storeLink"), f"https://www.gog.com/en/game/{slug}"),
                image=_abs_image(p.get("coverHorizontal")),
                original_price=price.get("base"),
            )
        )
    return games


def fetch(config: dict) -> list[FreeGame]:
    games = parse_homepage(http_get(HOME))
    games += parse_catalog(
        http_get_json(CATALOG.format(cc=config["country"], currency=config["currency"]))
    )
    # The giveaway game can also show up in the catalog; deduplicate by URL, key, or normalized title.
    seen_urls, seen_keys, seen_titles, out = set(), set(), set(), []
    for g in games:
        u = g.url.rstrip("/").lower()
        t = re.sub(r"[^a-z0-9]+", "", g.title.lower())
        if u in seen_urls or g.key in seen_keys or (t and t in seen_titles):
            continue
        seen_urls.add(u)
        seen_keys.add(g.key)
        if t:
            seen_titles.add(t)
        out.append(g)
    return out
