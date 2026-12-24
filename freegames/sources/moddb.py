"""ModDB daily digest of notable mod releases and headlines.

ModDB's regular HTML pages sit behind Cloudflare's anti-bot challenge, but
ModDB provides an official, public RSS feed for its editor-curated front-page
headlines (https://rss.moddb.com/headlines/feed/rss.xml). That feed highlights
major mod releases, overhauls, and updates (~2-4 posts per week), each with a
cover image and clean summary.

The very first digest posts a compact list of the current ModDB headlines as a
starting point. After that, each new headline gets its own rich Discord card
with its banner image, summary, link, and publish date. Quiet days post nothing.
"""
from __future__ import annotations

import html
import re
from html.entities import name2codepoint
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Optional

from ..models import http_get

STORE = "ModDB"
BASE = "https://www.moddb.com"
HEADLINES_RSS = "https://rss.moddb.com/headlines/feed/rss.xml"
MEDIA_NS = "{http://search.yahoo.com/mrss/}"
COLOR = 0xC00000
MAX_EMBEDS = 10  # Discord allows up to 10 embeds per webhook message

IMG_RE = re.compile(r'<img[^>]+src="([^"]+)"', re.I)
TAG_RE = re.compile(r"<[^>]+>")
NAMED_ENTITY_RE = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
BARE_AMP_RE = re.compile(r"&(?!#\d+;|#x[0-9A-Fa-f]+;|[A-Za-z][A-Za-z0-9]*;)")
XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}


def _xml_safe(xml_text: str) -> str:
    """ModDB's feed sometimes contains HTML entities such as &rsquo; or &nbsp;
    in titles, which XML doesn't define. Turn them into numeric references
    (and stray '&' into '&amp;') so the feed parses."""
    def named(m: re.Match) -> str:
        name = m.group(1)
        if name in XML_ENTITIES:
            return m.group(0)
        if name in name2codepoint:
            return f"&#{name2codepoint[name]};"
        # Not a real entity: ModDB sometimes turns a plain "&" into one, e.g.
        # "C&C3: Tiberium" arrives as "C&C3;: Tiberium". Keep the "&", drop the ";".
        return f"&amp;{name}"
    return NAMED_ENTITY_RE.sub(named, BARE_AMP_RE.sub("&amp;", xml_text))


def _clean_text(s: Optional[str]) -> str:
    if not s:
        return ""
    text = html.unescape(TAG_RE.sub("", s))
    return re.sub(r"\s+", " ", text).strip()


def _parse_date(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        dt = parsedate_to_datetime(s.strip())
    except (TypeError, ValueError):
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _trim(s: Optional[str], n: int = 400) -> str:
    if not s:
        return ""
    s = s.strip()
    if len(s) <= n:
        return s
    cut = s[: n - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" .,;:-") + "…"


def parse_feed(xml_text: str) -> list[dict]:
    """Parse items from a ModDB RSS 2.0 feed, newest first."""
    try:
        root = ET.fromstring(_xml_safe(xml_text))
    except ET.ParseError as e:
        raise RuntimeError(f"ModDB RSS feed was not valid XML: {e}") from e

    items: list[dict] = []
    for el in root.findall("./channel/item"):
        title = _clean_text(el.findtext("title"))
        link = (el.findtext("link") or "").strip()
        if not title or not link:
            continue
        guid = (el.findtext("guid") or link).strip()
        raw_desc = el.findtext("description") or ""

        media = el.find(f"{MEDIA_NS}content")
        media_desc = media.findtext(f"{MEDIA_NS}description") if media is not None else None
        description = _clean_text(media_desc) or _clean_text(raw_desc)

        image = None
        if media is not None and media.attrib.get("url"):
            image = media.attrib["url"].strip()
        if not image:
            enclosure = el.find("enclosure")
            if enclosure is not None and enclosure.attrib.get("url"):
                image = enclosure.attrib["url"].strip()
        if not image:
            m = IMG_RE.search(raw_desc)
            if m:
                image = html.unescape(m.group(1)).strip()

        items.append({
            "guid": guid,
            "title": title,
            "url": link,
            "description": description,
            "image": image,
            "published_at": _parse_date(el.findtext("pubDate")),
        })
    return items


def headline_embed(item: dict) -> dict:
    """One rich card for a newly featured ModDB headline."""
    embed = {
        "author": {"name": "ModDB Spotlight"},
        "title": item["title"][:256],
        "url": item["url"],
        "description": _trim(item.get("description"), 600) or "Featured on ModDB.",
        "color": COLOR,
    }
    if item.get("image"):
        embed["image"] = {"url": item["image"]}
    if item.get("published_at"):
        embed["timestamp"] = item["published_at"].isoformat()
    return embed


def build_digest(config: dict, state: dict, now: Optional[datetime] = None,
                 fetch_xml: Callable[[str], str] = http_get) -> tuple[Optional[dict], list[str]]:
    """Returns (discord payload or None if nothing new, keys to mark as seen)."""
    seen = state["seen"]
    items = parse_feed(fetch_xml(HEADLINES_RSS))
    if not items:
        raise RuntimeError("ModDB headlines RSS feed returned no items")

    first_run = not any(k.startswith("moddb:headline:") for k in seen)
    keys: list[str] = []
    fresh: list[dict] = []
    for it in items:
        key = f"moddb:headline:{it['guid']}"
        if key in seen or key in keys:
            continue
        keys.append(key)
        fresh.append(it)

    if not fresh:
        return None, keys

    if first_run:
        lines = []
        for it in fresh[:10]:
            date_part = f" · <t:{int(it['published_at'].timestamp())}:d>" if it.get("published_at") else ""
            blurb = _trim(it.get("description"), 120)
            line = f"• **[{it['title']}]({it['url']})**{date_part}"
            if blurb:
                line += f"\n  _{blurb}_"
            lines.append(line)
        desc = "\n".join(lines)
        if len(desc) > 4000:
            desc = desc[:3990].rsplit("\n•", 1)[0] + "\n…"
        embed = {
            "title": "ModDB: latest featured mod headlines",
            "url": BASE + "/headlines",
            "description": desc,
            "color": COLOR,
            "footer": {"text": "Starting point: from now on each new ModDB headline gets its own card"},
        }
        if fresh[0].get("image"):
            embed["thumbnail"] = {"url": fresh[0]["image"]}
        return {"embeds": [embed]}, keys

    # Post oldest-first so chronological order reads top-to-bottom in Discord.
    embeds = [headline_embed(it) for it in reversed(fresh[:MAX_EMBEDS])]
    return {"embeds": embeds}, keys


def fetch(config: dict) -> list:
    """Not used for per-game posts; ModDB runs as a daily digest (see main.py)."""
    return []
