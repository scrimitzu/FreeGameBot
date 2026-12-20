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

import re
from datetime import datetime, timezone
from html.parser import HTMLParser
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

SALE_PATH_RE = re.compile(r"^(/s/(\d+)/[^\"']*)")
SALE_PCT_RE = re.compile(r"-(\d+)%")
RATING_RE = re.compile(r"([\d.]+) average rating from ([\d,]+) total ratings")
END_RE = re.compile(r'"end_date"\s*:\s*"([0-9T:\-]+)')
DEMO_RE = re.compile(r"\b(demo|playtest|prototype|trial)\b", re.I)


class _CellParser(HTMLParser):
    """Order-independent HTML parser for itch.io game_cell grids.

    itch.io renders HTML attributes from Lua hash tables, so attribute order
    varies randomly between requests (e.g. class before or after data-game_id
    or href). Using HTMLParser avoids regex fragility.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cells: list[dict] = []
        self._cur: Optional[dict] = None
        self._cell_div_depth = 0
        self._in_author_div = False
        self._author_div_depth = 0
        self._in_sale_link = False
        self._capture: Optional[str] = None
        self._capture_tag: Optional[str] = None
        self._buf: list[str] = []

    def _start_capture(self, field: str, tag: str) -> None:
        self._capture = field
        self._capture_tag = tag
        self._buf = []

    def _finish_capture(self) -> None:
        if self._cur is not None and self._capture is not None:
            text = "".join(self._buf).strip()
            if self._capture == "sale_pct":
                m = SALE_PCT_RE.search(text)
                if m:
                    self._cur["sale_pct"] = int(m.group(1))
            elif text:
                self._cur[self._capture] = text
        self._capture = None
        self._capture_tag = None
        self._buf = []

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, Optional[str]]]) -> None:
        attrs = {k: (v or "") for k, v in attrs_list}
        classes = set(attrs.get("class", "").split())

        if self._cur is None:
            if tag == "div" and "game_cell" in classes and attrs.get("data-game_id"):
                self._cur = {
                    "id": attrs["data-game_id"],
                    "url": None,
                    "title": None,
                    "sale_path": None,
                    "sale_id": None,
                    "sale_pct": 0,
                    "rating": None,
                    "ratings": 0,
                    "image": None,
                    "blurb": None,
                    "author": None,
                }
                self._cell_div_depth = 1
            return

        if tag == "div":
            self._cell_div_depth += 1
            if self._in_author_div:
                self._author_div_depth += 1
            elif "game_author" in classes:
                self._in_author_div = True
                self._author_div_depth = 1
            elif "game_text" in classes and self._cur["blurb"] is None:
                self._start_capture("blurb", "div")
            elif "sale_tag" in classes and (self._in_sale_link or self._cur["sale_id"]):
                self._start_capture("sale_pct", "div")

        tooltip = attrs.get("data-tooltip")
        if tooltip and self._cur["rating"] is None:
            m = RATING_RE.search(tooltip)
            if m:
                self._cur["rating"] = float(m.group(1))
                self._cur["ratings"] = int(m.group(2).replace(",", ""))

        if tag == "img" and self._cur["image"] is None:
            src = attrs.get("data-lazy_src") or attrs.get("src")
            if src and not src.startswith("data:"):
                self._cur["image"] = src

        if tag == "a":
            href = attrs.get("href", "")
            if {"title", "game_link"} <= classes and href and self._cur["url"] is None:
                self._cur["url"] = BASE + href if href.startswith("/") else href
                self._start_capture("title", "a")
            elif "sale" in classes and "price_tag" in classes:
                m = SALE_PATH_RE.match(href)
                if m:
                    self._cur["sale_path"] = m.group(1)
                    self._cur["sale_id"] = m.group(2)
                    self._in_sale_link = True
            elif self._in_author_div and self._cur["author"] is None:
                self._start_capture("author", "a")

    def handle_data(self, data: str) -> None:
        if self._capture is not None:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._cur is None:
            return
        if self._capture is not None and tag == self._capture_tag:
            self._finish_capture()
        if tag == "a" and self._in_sale_link:
            self._in_sale_link = False
        if tag == "div":
            if self._in_author_div:
                self._author_div_depth -= 1
                if self._author_div_depth == 0:
                    self._in_author_div = False
            self._cell_div_depth -= 1
            if self._cell_div_depth == 0:
                if self._cur["url"] and self._cur["title"]:
                    self.cells.append(self._cur)
                self._cur = None


def parse_cells(content: str) -> list[dict]:
    parser = _CellParser()
    parser.feed(content)
    parser.close()
    return parser.cells


def pick_sales(cells: list[dict], seen: dict, min_rating: float, min_ratings: int, limit: int = 5) -> list[dict]:
    picks = [
        c for c in cells
        if c["sale_pct"] == 100
        and c["rating"] is not None and c["rating"] >= min_rating and c["ratings"] >= min_ratings
        and not DEMO_RE.search(c["title"])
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
        if not top:
            raise RuntimeError(f"itch.io {label} page returned no games; layout may have changed")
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
        desc = "\n".join(f"{i}. {l}" for i, l in enumerate(sale_lines, 1))
        if len(desc) > 4000:
            desc = desc[:3990].rsplit("\n", 1)[0] + "\n…"
        embeds.append({
            "title": "itch.io: free to keep today (100% off)",
            "url": BASE + "/games/top-rated/on-sale",
            "description": desc,
            "color": 0xFA5C5C,
            "footer": {"text": f"Top rated paid games at 100% off · {config.get('itch_min_rating', 4.0)}★+ from "
                               f"{config.get('itch_min_ratings', 20)}+ ratings"},
        })
    if top_lines:
        desc = "\n".join(f"• {l}" for l in top_lines)
        if len(desc) > 4000:
            desc = desc[:3990].rsplit("\n", 1)[0] + "\n…"
        embeds.append({
            "title": "itch.io: new in the top 10 free games",
            "url": BASE + "/games/top-rated/free",
            "description": desc,
            "color": 0xFA5C5C,
        })
    return {"embeds": embeds}, keys


def fetch(config: dict) -> list[FreeGame]:
    """Not used for per-game posts; itch.io runs as a daily digest (see main.py)."""
    return []
