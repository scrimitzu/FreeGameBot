"""Epic Games Store: the official free-games promotions feed.

A game counts when it has an *active* promotional offer with a 0% "discount
setting" (Epic's way of saying the final price is 0). Upcoming mystery games are
skipped until they unlock, since their title and link are hidden.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Optional

from ..models import FreeGame, http_get_json

STORE = "Epic Games Store"
FEED = (
    "https://store-site-backend-static-ipv4.ak.epicgames.com/freeGamesPromotions"
    "?locale=en-US&country={country}&allowCountries={country}"
)
FREE_PAGE = "https://store.epicgames.com/en-US/free-games"
MYSTERY_RE = re.compile(r"^mystery game\b", re.I)


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _slug_and_kind(e: dict) -> tuple[Optional[str], str]:
    for m in (e.get("catalogNs") or {}).get("mappings") or []:
        if m.get("pageSlug"):
            kind = "bundles" if m.get("pageType") == "bundle" else "p"
            return m["pageSlug"], kind
    for m in e.get("offerMappings") or []:
        if m.get("pageSlug"):
            kind = "bundles" if m.get("pageType") == "bundle" else "p"
            return m["pageSlug"], kind
    slug = e.get("productSlug")
    if slug and slug not in ("[]", "") and not re.fullmatch(r"[0-9a-f]{32}", slug):
        kind = "bundles" if e.get("offerType") == "BUNDLE" else "p"
        return slug.removesuffix("/home"), kind
    return None, "p"


def _slug(e: dict) -> Optional[str]:
    return _slug_and_kind(e)[0]


def _image(e: dict) -> Optional[str]:
    imgs = {i.get("type"): i.get("url") for i in e.get("keyImages") or []}
    for t in ("OfferImageWide", "DieselStoreFrontWide", "Thumbnail", "OfferImageTall"):
        if imgs.get(t):
            return imgs[t]
    return None


def parse(data: dict, now: Optional[datetime] = None) -> list[FreeGame]:
    now = now or datetime.now(timezone.utc)
    games = []
    seen_keys: set[str] = set()
    for e in data["data"]["Catalog"]["searchStore"]["elements"]:
        title = (e.get("title") or "").strip()
        if not title or MYSTERY_RE.match(title):
            continue  # wait until Epic reveals the actual title
        price = (e.get("price") or {}).get("totalPrice") or {}
        if price.get("discountPrice") not in (None, 0):
            continue
        promos = (e.get("promotions") or {}).get("promotionalOffers") or []
        for block in promos:
            for offer in block.get("promotionalOffers") or []:
                pct = (offer.get("discountSetting") or {}).get("discountPercentage")
                start, end = _dt(offer["startDate"]), _dt(offer["endDate"])
                if pct != 0 or not (start <= now < end):
                    continue
                key = f"epic:{e['id']}:{offer['startDate'][:10]}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                slug, kind = _slug_and_kind(e)
                fmt = (price.get("fmtPrice") or {}).get("originalPrice")
                games.append(
                    FreeGame(
                        store=STORE,
                        key=key,
                        title=title,
                        url=f"https://store.epicgames.com/en-US/{kind}/{slug}" if slug else FREE_PAGE,
                        image=_image(e),
                        ends_at=end,
                        original_price=fmt if fmt and fmt not in ("0", "Free") else None,
                    )
                )
    return games


def fetch(config: dict) -> list[FreeGame]:
    return parse(http_get_json(FEED.format(country=config["country"])))
