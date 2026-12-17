"""ModDB daily digest of notable mods.

ModDB gets ~50 new "Full Version" uploads a day, so the bot posts ONE message
a day with only the notable ones:

1. New releases: a "Full Version" file uploaded by a mod that is currently in
   ModDB's top MODDB_TOP_N (default 10) most popular mods (ModDB's own ranking by daily
   visits). Patches, demos and addons are ignored. Several files from the same
   mod (e.g. Windows/Linux/macOS builds) are grouped into one line.
2. Mods that newly enter ModDB's top MODDB_CHART_N (default 20) most popular.
   Each mod is only announced once, ever.

The very first digest posts the current top MODDB_CHART_N as a starting
point; releases already listed then are remembered silently. After that you
only hear about what's new.

Uses ModDB's public listing pages (no login, no API key).
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Callable, Optional

from ..models import http_get

STORE = "ModDB"
BASE = "https://www.moddb.com"
POPULAR = BASE + "/mods/page/{page}?sort=ranktoday-asc"
RELEASES = BASE + "/downloads/page/{page}?filter=t&category=2"  # category 2 = Full Version
PER_PAGE = 30
RELEASE_PAGES = 3   # ~90 newest full versions, well over a day's worth
COLOR = 0xC00000

ROW_RE = re.compile(r'<div class="row rowcontent[^"]*">(.*?)(?=<div class="row rowcontent|\Z)', re.S)
H4_RE = re.compile(r'<h4><a href="([^"]+)">(.*?)</a></h4>', re.S)
IMG_RE = re.compile(r'class="image">(?:<div[^>]*>[^<]*</div>)?<img src="([^"]+)"')
GAME_RE = re.compile(r'<a href="/games/[^"]+" title="([^"]+)"')
VISITS_RE = re.compile(r'title="([\d,]+) visits today"')
TIME_RE = re.compile(r'<time datetime="([^"]+)"')
PARENT_RE = re.compile(r'<span class="subheading">\s*<a href="(/mods/[^"/]+)" title="Mod">(.*?)</a>\s*([^<]*)', re.S)
BLURB_RE = re.compile(r"<p>(.*?)</p>", re.S)
SUBHEAD_RE = re.compile(r'<span class="subheading">\s*<time(?: datetime="([^"]*)")?>(.*?)</time>([^<]*)', re.S)
PROFILE_RE = re.compile(r'<h5>([^<]+)</h5>\s*<span class="summary[^"]*">(.*?)</span>\s*</div>', re.S)
META_RE = re.compile(r'<meta property="og:(description|image)" content="([^"]*)"')
MAX_NEWCOMER_EMBEDS = 9  # Discord allows 10 embeds per message; one is kept for releases


def _text(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def parse_popular(content: str) -> list[dict]:
    """Rows of the popular-mods listing, in ranking order."""
    mods = []
    for m in ROW_RE.finditer(content):
        body = m.group(1)
        h = H4_RE.search(body)
        if not h:
            continue
        img, game, visits = IMG_RE.search(body), GAME_RE.search(body), VISITS_RE.search(body)
        sub, blurb = SUBHEAD_RE.search(body), BLURB_RE.search(body)
        mods.append({
            "status": _text(sub.group(2)) if sub else None,     # e.g. "Released 2018", "TBD"
            "genre": _text(sub.group(3)) if sub else None,      # e.g. "Role Playing"
            "blurb": _text(blurb.group(1)) if blurb else None,
            "path": h.group(1),
            "title": _text(h.group(2)),
            "image": img.group(1) if img else None,
            "game": html.unescape(game.group(1)) if game else None,
            "visits": int(visits.group(1).replace(",", "")) if visits else None,
        })
    return mods


def parse_releases(content: str) -> list[dict]:
    """Rows of the downloads listing (only files that belong to a mod)."""
    files = []
    for m in ROW_RE.finditer(content):
        body = m.group(1)
        h, parent = H4_RE.search(body), PARENT_RE.search(body)
        if not h or not parent:  # files of a game, not a mod, are skipped
            continue
        when = TIME_RE.search(body)
        blurb = BLURB_RE.search(body)
        files.append({
            "path": h.group(1),
            "title": _text(h.group(2)),
            "mod_path": parent.group(1),
            "mod_title": _text(parent.group(2)),
            "category": parent.group(3).strip(),
            "date": when.group(1) if when else None,
            "blurb": _text(blurb.group(1)) if blurb else None,
        })
    return files


def _trim(s: Optional[str], n: int = 140) -> str:
    if not s:
        return ""
    cut = s.endswith("...")  # ModDB shortens long summaries with "..."
    s = s.rstrip(". ")
    if len(s) > n:
        s, cut = s[: n - 1].rstrip(), True
    return s + "…" if cut else s


def build_digest(config: dict, state: dict, now: Optional[datetime] = None,
                 fetch_html: Callable[[str], str] = http_get) -> tuple[Optional[dict], list[str]]:
    """Returns (discord payload or None if nothing new, keys to mark as seen)."""
    now = now or datetime.now(timezone.utc)
    seen = state["seen"]
    top_n = max(int(config.get("moddb_top_n", 10)), 1)
    chart_n = max(int(config.get("moddb_chart_n", 20)), 1)
    depth = max(top_n, chart_n)
    keys: list[str] = []

    popular: list[dict] = []
    for page in range(1, -(-depth // PER_PAGE) + 1):
        popular += parse_popular(fetch_html(POPULAR.format(page=page)))
    if not popular:
        raise RuntimeError("ModDB popular mods page returned no mods; layout may have changed")
    popular = popular[:depth]
    rank = {m["path"]: i for i, m in enumerate(popular[:top_n], 1)}
    info = {m["path"]: m for m in popular}

    files: list[dict] = []
    for page in range(1, RELEASE_PAGES + 1):
        files += parse_releases(fetch_html(RELEASES.format(page=page)))
    if not files:
        raise RuntimeError("ModDB downloads page returned no files; layout may have changed")

    first_run = not any(k.startswith("moddb:") for k in seen)

    # 1) new full releases from popular mods, grouped per mod
    releases: dict[str, list[dict]] = {}
    for f in files:
        key = f"moddb:file:{f['path']}"
        if key in seen or key in keys:
            continue
        keys.append(key)
        if first_run or f["mod_path"] not in rank:
            continue
        releases.setdefault(f["mod_path"], []).append(f)

    release_lines = []
    for mod_path, group in sorted(releases.items(), key=lambda kv: rank[kv[0]]):
        mod, f = info[mod_path], group[0]
        game = f" ({mod['game']})" if mod.get("game") else ""
        more = f" +{len(group) - 1} more file{'s' if len(group) > 2 else ''}" if len(group) > 1 else ""
        line = (f"**[{mod['title']}]({BASE}{mod_path})**{game} · #{rank[mod_path]} popular\n"
                f"  ↳ [{f['title']}]({BASE}{f['path']}){more}")
        blurb = _trim(f.get("blurb"))
        if blurb:
            line += f"\n  _{blurb}_"
        release_lines.append(line)

    # 2) newcomers in the top chart (announced once, ever); the first run posts the whole chart
    top_lines: list[str] = []
    newcomers: list[tuple[int, dict]] = []
    for r, m in enumerate(popular[:chart_n], 1):
        key = f"moddb:top:{m['path']}"
        if key in seen or key in keys:
            continue
        keys.append(key)
        if first_run:
            game = f" ({m['game']})" if m.get("game") else ""
            top_lines.append(f"**[{m['title']}]({BASE}{m['path']})**{game} · #{r}")
        else:
            newcomers.append((r, m))

    if not release_lines and not top_lines and not newcomers:
        return None, keys
    embeds = []
    if release_lines:
        desc = "\n".join(release_lines)
        if len(desc) > 4000:  # Discord's embed description limit is 4096
            desc = desc[:3990].rsplit("\n**", 1)[0] + "\n…"
        embeds.append({
            "title": "ModDB: new releases from popular mods",
            "url": BASE + "/downloads?filter=t&category=2",
            "description": desc,
            "color": COLOR,
            "footer": {"text": f"Full versions from ModDB's top {top_n} most popular mods"},
        })
    if top_lines:
        embeds.append({
            "title": f"ModDB: the top {chart_n} most popular mods right now",
            "url": BASE + "/mods/top",
            "description": "\n".join(f"• {l}" for l in top_lines),
            "color": COLOR,
            "footer": {"text": "Starting point: from now on only mods that newly enter this list are posted"},
        })
    for r, m in newcomers[:MAX_NEWCOMER_EMBEDS]:
        embeds.append(newcomer_embed(r, m, chart_n, mod_details(m["path"], fetch_html)))
    return {"embeds": embeds}, keys


def parse_profile(content: str) -> dict:
    """Details from a mod's own page: the sidebar profile/stats rows plus og: tags."""
    info = {k.strip().lower(): _text(v) for k, v in PROFILE_RE.findall(content)}
    for k, v in META_RE.findall(content):
        info["og:" + k] = html.unescape(v).strip()
    return info


def mod_details(path: str, fetch_html: Callable[[str], str] = http_get) -> dict:
    """Best effort: a failure here only means a plainer card."""
    try:
        return parse_profile(fetch_html(BASE + path))
    except Exception:
        return {}


def newcomer_embed(rank: int, m: dict, chart_n: int, details: Optional[dict] = None) -> dict:
    """One rich card for a mod that just entered the top chart."""
    d = details or {}
    release = d.get("release date") or m.get("status")
    if release and release.upper() == "TBD":
        release = "Not released yet"
    genre = d.get("genre") or m.get("genre")
    if genre and d.get("theme"):
        genre = f"{genre} · {d['theme']}"
    rows = [
        ("Popularity", f"#{rank} on ModDB"),
        ("Game", d.get("game") or m.get("game")),
        ("Developer", d.get("developer") or d.get("creator")),
        ("Genre", genre),
        ("Players", d.get("players")),
        ("Release", release),
        ("Visits today", f"{m['visits']:,}" if m.get("visits") else None),
        ("Watchers", d.get("watchers")),
        ("Last update", d.get("last update")),
    ]
    embed = {
        "author": {"name": f"New in ModDB's top {chart_n}"},
        "title": m["title"][:256],
        "url": BASE + m["path"],
        "description": _trim(d.get("og:description") or m.get("blurb"), 600),
        "color": COLOR,
        "fields": [{"name": n, "value": v[:1024], "inline": True} for n, v in rows if v],
    }
    image = d.get("og:image") or m.get("image")
    if image:
        embed["image" if d.get("og:image") else "thumbnail"] = {"url": image}
    return embed


def fetch(config: dict) -> list:
    """Not used for per-game posts; ModDB runs as a daily digest (see main.py)."""
    return []
