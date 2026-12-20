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

ROW_RE = re.compile(r"<a\b(?P<attrs>[^>]*)>(?P<body>.*?)</a>", re.S)
HREF_RE = re.compile(r'\bhref="([^"]+)"')
APPID_RE = re.compile(r'\bdata-ds-appid="([^"]+)"')
TITLE_RE = re.compile(r'<span class="title">(.*?)</span>', re.S)
IMG_RE = re.compile(r'<div class="search_capsule"><img[^>]*src="([^"]+)"')
OG_IMG_RE = re.compile(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', re.S)
OG_IMG_ALT_RE = re.compile(r'<meta[^>]+content="([^"]+)"[^>]+property="og:image"', re.S)
HEADER_IMG_RE = re.compile(r'<img[^>]+class="[^"]*game_header_image_full[^"]*"[^>]+src="([^"]+)"', re.S)
DISCOUNT_RE = re.compile(r'data-discount="(\d+)"')
PRICE_FINAL_RE = re.compile(r'data-price-final="(\d+)"')
KEEP_RE = re.compile(r"Free to keep when you get it before ([^.<]+)\.", re.S)


def parse_search(results_html: str) -> list[dict]:
    rows = []
    seen_ids: set[str] = set()
    for m in ROW_RE.finditer(results_html):
        attrs = m.group("attrs")
        aid = APPID_RE.search(attrs)
        href = HREF_RE.search(attrs)
        if not aid or not href:
            continue
        body = m.group("body")
        disc = DISCOUNT_RE.search(body)
        final = PRICE_FINAL_RE.search(body)
        if not (disc and disc.group(1) == "100") and not (final and final.group(1) == "0"):
            continue
        title = TITLE_RE.search(body)
        img = IMG_RE.search(body)
        appid = aid.group(1).split(",")[0].strip()
        if not appid or appid in seen_ids:
            continue
        seen_ids.add(appid)
        rows.append(
            {
                "appid": appid,
                "title": html.unescape(title.group(1).strip()) if title else f"App {appid}",
                "url": html.unescape(href.group(1)).split("?")[0],
                "image": html.unescape(img.group(1)) if img else None,
            }
        )
    return rows


def app_image(app_html: str, fallback: Optional[str] = None, appid: Optional[str] = None) -> Optional[str]:
    """Extract real cover art from the app page (newer apps use content-hashed URLs)."""
    for rx in (OG_IMG_RE, OG_IMG_ALT_RE, HEADER_IMG_RE):
        m = rx.search(app_html)
        if m:
            return html.unescape(m.group(1)).strip()
    if fallback:
        return fallback
    if appid:
        return f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/header.jpg"
    return None


def free_to_keep_note(app_html: str) -> Optional[str]:
    m = KEEP_RE.search(app_html)
    return " ".join(m.group(0).split()) if m else None


def parse_end(note: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """'Free to keep when you get it before 25 Dec @ 10:00am.' -> UTC datetime (year guessed)."""
    m = re.search(
        r"before (?:(\d{1,2}) ([A-Za-z]{3})|([A-Za-z]{3}) (\d{1,2}))(?:,?\s*(\d{4}))? @ (\d{1,2}:\d{2}\s*[ap]m)",
        note,
        re.I,
    )
    if not m:
        return None
    day, mon = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
    explicit_year = int(m.group(5)) if m.group(5) else None
    clock = m.group(6).replace(" ", "").lower()
    now = now or datetime.now(timezone.utc)
    years = (explicit_year,) if explicit_year else (now.year, now.year + 1)
    for year in years:
        try:
            dt = datetime.strptime(f"{day} {mon} {year} {clock}", "%d %b %Y %I:%M%p")
        except ValueError:
            return None
        dt = dt.replace(tzinfo=timezone.utc)
        if explicit_year or dt >= now - timedelta(days=1):
            return dt
    return None


def fetch(config: dict) -> list[FreeGame]:
    cc = config["country"].lower()
    category = "" if config.get("steam_include_dlc") else "&category1=998"  # 998 = games
    data = http_get_json(SEARCH.format(cc=cc, category=category))
    games = []
    for row in parse_search(data.get("results_html", "")):
        app_html = http_get(APP_PAGE.format(appid=row["appid"], cc=cc), headers=COOKIES)
        note = free_to_keep_note(app_html)
        if not note:
            continue  # free, but not a free-to-keep promotion
        ends_at = parse_end(note)
        games.append(
            FreeGame(
                store=STORE,
                key=f"steam:{row['appid']}",
                title=row["title"],
                url=row["url"],
                image=app_image(app_html, fallback=row.get("image"), appid=row["appid"]),
                ends_at=ends_at,
                note=None if ends_at else note,
            )
        )
    return games
