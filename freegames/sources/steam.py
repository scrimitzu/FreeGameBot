"""Steam: limited-time 100%-off promotions ("Free to keep").

Steam has no official feed for these, so this uses the store search
(price: free, specials only). Every hit is then confirmed on its store page by
the "Free to keep when you get it before ..." line, which rules out
free-to-play games, free weekends and demos.
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from ..models import FreeGame, http_get, http_get_json

STORE = "Steam"
SEARCH = (
    "https://store.steampowered.com/search/results/"
    "?maxprice=free&specials=1&infinite=1&cc={cc}&l=english{category}"
)
APP_PAGE = "https://store.steampowered.com/app/{appid}/?cc={cc}&l=english"
# Skip the age gate on mature games' store pages.
# timezoneOffset=0 makes Steam print the end time in UTC, so we can parse it.
COOKIES = {"Cookie": "birthtime=0; mature_content=1; wants_mature_content=1; lastagecheckage=1-0-1990; timezoneOffset=0,0"}

ROW_RE = re.compile(r'<a href="(?P<url>[^"]+)"\s+data-ds-appid="(?P<appid>[^"]+)"(?P<body>.*?)</a>', re.S)
TITLE_RE = re.compile(r'<span class="title">(.*?)</span>', re.S)
IMG_RE = re.compile(r'<div class="search_capsule"><img src="([^"]+)"')
DISCOUNT_RE = re.compile(r'data-discount="(\d+)"')
PRICE_FINAL_RE = re.compile(r'data-price-final="(\d+)"')
KEEP_RE = re.compile(r"Free to keep when you get it before ([^.<]+)\.", re.S)


def parse_search(results_html: str) -> list[dict]:
    rows = []
    for m in ROW_RE.finditer(results_html):
        body = m.group("body")
        disc = DISCOUNT_RE.search(body)
        final = PRICE_FINAL_RE.search(body)
        if not (disc and disc.group(1) == "100") and not (final and final.group(1) == "0"):
            continue
        title = TITLE_RE.search(body)
        img = IMG_RE.search(body)
        appid = m.group("appid").split(",")[0]
        rows.append(
            {
                "appid": appid,
                "title": html.unescape(title.group(1).strip()) if title else f"App {appid}",
                "url": m.group("url").split("?")[0],
                "image": img.group(1) if img else None,
            }
        )
    return rows


def free_to_keep_note(app_html: str) -> Optional[str]:
    m = KEEP_RE.search(app_html)
    return " ".join(m.group(0).split()) if m else None


def parse_end(note: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """'Free to keep when you get it before 25 Dec @ 10:00am.' -> UTC datetime (year guessed)."""
    m = re.search(r"before (\d{1,2} \w{3}) @ (\d{1,2}:\d{2}\s*[ap]m)", note, re.I)
    if not m:
        return None
    now = now or datetime.now(timezone.utc)
    for year in (now.year, now.year + 1):
        try:
            dt = datetime.strptime(f"{m.group(1)} {year} {m.group(2).replace(' ', '').lower()}", "%d %b %Y %I:%M%p")
        except ValueError:
            return None
        dt = dt.replace(tzinfo=timezone.utc)
        if dt >= now - timedelta(days=1):
            return dt
    return None


def fetch(config: dict) -> list[FreeGame]:
    cc = config["country"].lower()
    category = "" if config.get("steam_include_dlc") else "&category1=998"  # 998 = games
    data = http_get_json(SEARCH.format(cc=cc, category=category))
    games = []
    for row in parse_search(data.get("results_html", "")):
        note = free_to_keep_note(http_get(APP_PAGE.format(appid=row["appid"], cc=cc), headers=COOKIES))
        if not note:
            continue  # free, but not a free-to-keep promotion
        games.append(
            FreeGame(
                store=STORE,
                key=f"steam:{row['appid']}",
                title=row["title"],
                url=row["url"],
                image=f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{row['appid']}/header.jpg",
                ends_at=parse_end(note),
                note=None if parse_end(note) else note,
            )
        )
    return games
