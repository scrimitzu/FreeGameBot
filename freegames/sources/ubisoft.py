"""Ubisoft Store: giveaways and 100%-off games.

Two public endpoints that ubisoft.com itself uses:
1. The store's product search (Algolia, public read-only key from the page),
   filtered to games with a 100% promotion. Free-to-play games and demos are
   not discounted, so they never match.
2. The news feed behind ubisoft.com/games/free, which is where Ubisoft posts
   "Giveaway" campaigns (sometimes claimable only there, not in the store).
If Ubisoft rotates the IDs/key below, update them from the network requests
of https://www.ubisoft.com/en-gb/games/free.
"""
from __future__ import annotations

import json
import re
import urllib.request
from datetime import datetime, timezone
from typing import Optional

from ..models import USER_AGENT, FreeGame, http_get_json

STORE = "Ubisoft Store"
ALGOLIA_APP = "XELY3U4LOD"
ALGOLIA_KEY = "c24a86e73b4be6638b99d45a6b2d3a84"
ALGOLIA_INDEX = "production__uk_ubisoft__products__en_GB__best_sellers__global"
NEWS_URL = "https://public-ubiservices.ubi.com/v1/spaces/news?spaceId=6d0af36b-8226-44b6-a03b-4660073a6349"
NEWS_APP_ID = "5c5d3b21-e1fc-4460-9213-87b4cd440d44"
ORIGIN = {"Origin": "https://www.ubisoft.com", "Referer": "https://www.ubisoft.com/"}
NON_KEEP_RE = re.compile(
    r"\b(demo|trial|free weekend|playtest|open beta|closed beta|ubisoft\+|sweepstakes|contest|merch|wallpaper|soundtrack)\b",
    re.I,
)


def _algolia(params: str) -> dict:
    url = f"https://{ALGOLIA_APP.lower()}-dsn.algolia.net/1/indexes/{ALGOLIA_INDEX}/query"
    req = urllib.request.Request(
        url,
        data=json.dumps({"params": params}).encode(),
        headers={
            "x-algolia-api-key": ALGOLIA_KEY,
            "x-algolia-application-id": ALGOLIA_APP,
            "content-type": "application/json",
            "User-Agent": USER_AGENT,
            **ORIGIN,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def parse_store_hits(hits: list[dict]) -> list[FreeGame]:
    games = []
    for h in hits:
        if (h.get("promotion_percentage") or 0) < 100:
            continue
        if h.get("product_type") not in (None, "Games"):
            continue
        prices = h.get("price") or {}
        if any(float(v) > 0 for v in prices.values() if v is not None):
            continue
        title = (h.get("name") or h.get("title") or "").strip()
        url = (h.get("link") or h.get("linkWeb") or "").strip()
        if not title or not url or NON_KEEP_RE.search(title):
            continue
        base = h.get("default_price") or {}
        orig = next((f"{v} {k}" for k, v in base.items() if v), None)
        games.append(
            FreeGame(
                store=STORE,
                key=f"ubisoft:{h.get('id') or h.get('objectID')}",
                title=title,
                url=url,
                image=h.get("image_link"),
                original_price=orig,
            )
        )
    return games


def _parse_dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_news(data: dict, now: Optional[datetime] = None) -> list[FreeGame]:
    now = now or datetime.now(timezone.utc)
    games = []
    for n in data.get("news") or []:
        blob = " ".join(str(n.get(k) or "") for k in ("type", "tag", "title"))
        if not re.search(r"giveaway", blob, re.I):
            continue
        if NON_KEEP_RE.search(blob):
            continue
        ends_at = _parse_dt(n.get("expirationDate"))
        if ends_at and ends_at <= now:
            continue
        link = next((l.get("param") for l in n.get("links") or [] if str(l.get("param", "")).startswith("http")), None)
        games.append(
            FreeGame(
                store=STORE,
                key=f"ubisoft:news:{n.get('newsId') or n.get('id') or n.get('title')}",
                title=re.sub(r"<[^>]+>", "", n.get("title") or "Ubisoft giveaway").strip(),
                url=link or "https://www.ubisoft.com/en-gb/games/free",
                image=n.get("mediaURL"),
                ends_at=ends_at,
            )
        )
    return games


def fetch(config: dict) -> list[FreeGame]:
    store = _algolia("query=&hitsPerPage=50&numericFilters=%5B%22promotion_percentage%3E%3D100%22%5D")
    news = http_get_json(NEWS_URL, headers={"Ubi-AppId": NEWS_APP_ID, "Ubi-LocaleCode": "en-GB", **ORIGIN})
    games = parse_news(news) + parse_store_hits(store.get("hits") or [])
    seen, out = set(), []
    for g in games:
        if g.title.lower() not in seen:
            seen.add(g.title.lower())
            out.append(g)
    return out
