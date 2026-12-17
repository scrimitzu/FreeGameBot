"""itch.io daily digest.

itch.io has thousands of free games, so instead of one ping per game the bot
posts ONE message a day with:

1. The top 5 paid games that are currently 100% off (time-limited sales),
   rated at least ITCH_MIN_RATING stars from at least ITCH_MIN_RATINGS ratings,
   best rated first. A game/sale is only ever included once.
2. Free games that newly entered itch.io's top 10 free games, by rating and by
   "top sellers" (itch.io's closest thing to most downloaded). Each game is
   only ever announced once, even if it drops out of the top 10 and comes back.
   On the very first run the current top 10s are remembered silently, so you
   only hear about newcomers from then on. Demos are skipped.

Uses itch.io's own browse pages (`?format=json`), no login.
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Optional

from ..models import FreeGame, http_get, http_get_json

STORE = "itch.io"
BASE = "https://itch.io"
ON_SALE = BASE + "/games/top-rated/on-sale?format=json&page={page}"
TOP_LISTS = {
    "top rated": BASE + "/games/top-rated/free?format=json&page=1",
    "top sellers": BASE + "/games/top-sellers/free?format=json&page=1",
}
SALE_PAGES = 3  # 36 games per page, sorted by rating

CELL_RE = re.compile(r'<div data-game_id="(\d+)" class="game_cell[^"]*"(.*?)(?=<div data-game_id="|\Z)', re.S)
TITLE_RE = re.compile(r'<a href="([^"]+)"[^>]*class="title game_link"[^>]*>(.*?)</a>', re.S)
SALE_RE = re.compile(r'<a href="(/s/(\d+)/[^"]*)" class="price_tag meta_tag sale"[^>]*>.*?<div class="sale_tag">-(\d+)%</div>', re.S)
RATING_RE = re.compile(r'data-tooltip="([\d.]+) average rating from ([\d,]+) total ratings"')
IMG_RE = re.compile(r'data-lazy_src="([^"]+)"')
TEXT_RE = re.compile(r'class="game_text">(.*?)</div>', re.S)
AUTHOR_RE = re.compile(r'<div class="game_author"><a[^>]*>(.*?)</a>', re.S)
END_RE = re.compile(r'"end_date"\s*:\s*"([0-9T:\-]+)')
DEMO_RE = re.compile(r"\bdemo\b", re.I)


def parse_cells(content: str) -> list[dict]:
    cells = []
    for m in CELL_RE.finditer(content):
        gid, body = m.group(1), m.group(2)
        t = TITLE_RE.search(body)
        if not t:
            continue
        sale = SALE_RE.search(body)
        rating = RATING_RE.search(body)
        img = IMG_RE.search(body)
        text = TEXT_RE.search(body)
        author = AUTHOR_RE.search(body)
        cells.append({
            "id": gid,
            "url": t.group(1),
            "title": html.unescape(re.sub(r"<[^>]+>", "", t.group(2))).strip(),
            "sale_path": sale.group(1) if sale else None,
            "sale_id": sale.group(2) if sale else None,
            "sale_pct": int(sale.group(3)) if sale else 0,
            "rating": float(rating.group(1)) if rating else None,
            "ratings": int(rating.group(2).replace(",", "")) if rating else 0,
            "image": img.group(1) if img else None,
            "blurb": html.unescape(text.group(1)).strip() if text else None,
            "author": html.unescape(author.group(1)).strip() if author else None,
        })
    return cells


def pick_sales(cells: list[dict], seen: dict, min_rating: float, min_ratings: int, limit: int = 5) -> list[dict]:
    picks = [
        c for c in cells
        if c["sale_pct"] == 100
        and c["rating"] is not None and c["rating"] >= min_rating and c["ratings"] >= min_ratings
        and f"itch:sale:{c['id']}:{c['sale_id']}" not in seen
    ]
    picks.sort(key=lambda c: (c["rating"], c["ratings"]), reverse=True)
    uniq, ids = [], set()
    for c in picks:
        if c["id"] not in ids:
            ids.add(c["id"])
            uniq.append(c)
    return uniq[:limit]


def sale_end(sale_path: str) -> Optional[datetime]:
    try:
        m = END_RE.search(http_get(BASE + sale_path))
    except Exception:
        return None
    if not m:
        return None
    return datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc)


def _line(c: dict, extra: str = "") -> str:
    rating = f" · {c['rating']:.1f}★ ({c['ratings']:,})" if c.get("rating") else ""
    by = f" by {c['author']}" if c.get("author") else ""
    return f"**[{c['title']}]({c['url']})**{by}{rating}{extra}"


def build_digest(config: dict, state: dict, now: Optional[datetime] = None,
                 fetch_json=http_get_json, end_lookup=sale_end) -> tuple[Optional[dict], list[str]]:
    """Returns (discord payload or None if nothing new, keys to mark as seen)."""
    now = now or datetime.now(timezone.utc)
    seen = state["seen"]
    keys: list[str] = []

    # 1) 100%-off sales
    cells = []
    for page in range(1, SALE_PAGES + 1):
        data = fetch_json(ON_SALE.format(page=page))
        cells += parse_cells(data.get("content", ""))
        if data.get("num_items", 0) < 30:
            break
    if not cells:
        raise RuntimeError("itch.io on-sale page returned no games; layout may have changed")
    sales = pick_sales(cells, seen, config.get("itch_min_rating", 4.0), config.get("itch_min_ratings", 20))
    sale_lines = []
    for c in sales:
        end = end_lookup(c["sale_path"]) if c.get("sale_path") else None
        sale_lines.append(_line(c, f" · free until <t:{int(end.timestamp())}:f>" if end else ""))
        keys.append(f"itch:sale:{c['id']}:{c['sale_id']}")

    # 2) newcomers in the top 10 free lists (announced once, ever)
    first_run = not any(k.startswith("itch:top:") for k in seen)
    top_lines = []
    for label, url in TOP_LISTS.items():
        top = parse_cells(fetch_json(url).get("content", ""))[:10]
        for rank, c in enumerate(top, 1):
            key = f"itch:top:{c['id']}"
            if key in seen or key in keys:
                continue
            keys.append(key)
            if first_run or DEMO_RE.search(c["title"]):
                continue
            top_lines.append(_line(c, f" · #{rank} {label}"))

    if not sale_lines and not top_lines:
        return None, keys
    embeds = []
    if sale_lines:
        embeds.append({
            "title": "itch.io: free to keep today (100% off)",
            "url": BASE + "/games/top-rated/on-sale",
            "description": "\n".join(f"{i}. {l}" for i, l in enumerate(sale_lines, 1)),
            "color": 0xFA5C5C,
            "footer": {"text": f"Top rated paid games at 100% off · {config.get('itch_min_rating', 4.0)}★+ from "
                               f"{config.get('itch_min_ratings', 20)}+ ratings"},
        })
    if top_lines:
        embeds.append({
            "title": "itch.io: new in the top 10 free games",
            "url": BASE + "/games/top-rated/free",
            "description": "\n".join(f"• {l}" for l in top_lines),
            "color": 0xFA5C5C,
        })
    return {"embeds": embeds}, keys


def fetch(config: dict) -> list[FreeGame]:
    """Not used for per-game posts; itch.io runs as a daily digest (see main.py)."""
    return []
