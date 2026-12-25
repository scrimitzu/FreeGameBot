"""Check stores for new free-to-keep games and post them to a Discord webhook.

Usage:
    python -m freegames              # one check (what GitHub Actions runs)
    python -m freegames --dry-run    # print what would be posted, change nothing
    python -m freegames --loop 30    # keep running, check every 30 minutes (mini PC / VM)

Settings come from environment variables, see README.md.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .models import USER_AGENT, FreeGame
from .sources import SOURCE_MODULES, get_fetch

COLORS = {
    "Epic Games Store": 0x2A2A2A, "Steam": 0x1B2838, "GOG": 0x86328A,
    "Ubisoft Store": 0x0070FF, "Humble Store": 0xCC2929, "Amazon Luna (Prime)": 0x00A8E1,
}
FAIL_ALERT_AFTER = 6       # consecutive failed checks of one store before warning in Discord
FORGET_AFTER_DAYS = 120    # drop old entries from the state file
KEEP_FOREVER = ("itch:top:", "moddb:top:", "moddb:headline:")


def load_config() -> dict:
    enabled = os.environ.get("ENABLED_SOURCES", ",".join(SOURCE_MODULES))
    return {
        "webhook": os.environ.get("DISCORD_WEBHOOK_URL", "").strip(),
        "role_id": os.environ.get("DISCORD_ROLE_ID", "").strip(),
        "country": os.environ.get("COUNTRY", "RO").strip().upper(),
        "currency": os.environ.get("CURRENCY", "EUR").strip().upper(),
        "sources": [s.strip() for s in enabled.split(",") if s.strip()],
        "steam_include_dlc": os.environ.get("STEAM_INCLUDE_DLC", "").lower() in ("1", "true", "yes"),
        "state_file": Path(os.environ.get("STATE_FILE", "state.json")),
        "itch_min_rating": float(os.environ.get("ITCH_MIN_RATING") or 4.0),
        "itch_min_ratings": int(os.environ.get("ITCH_MIN_RATINGS") or 20),
        "itch_digest_hour_utc": int(os.environ.get("ITCH_DIGEST_HOUR_UTC") or 16),
        "moddb_top_n": int(os.environ.get("MODDB_TOP_N") or 10),
        "moddb_chart_n": int(os.environ.get("MODDB_CHART_N") or 20),
        "moddb_digest_hour_utc": int(os.environ.get("MODDB_DIGEST_HOUR_UTC") or 16),
        "update_commit": os.environ.get("BOT_UPDATE_COMMIT", "").strip(),
        "update_message": os.environ.get("BOT_UPDATE_MESSAGE", "").strip(),
        "github_event_name": os.environ.get("GITHUB_EVENT_NAME", "").strip(),
        "github_event_path": os.environ.get("GITHUB_EVENT_PATH", "").strip(),
    }


def load_state(path: Path) -> dict:
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
    else:
        state = {}
    seen = state.setdefault("seen", {})
    # Migrate legacy Amazon keys that included ?ingress=...&ref_=... tracking params
    # so stripping query params in amazon.py never re-posts already-announced games.
    for k in list(seen):
        if k.startswith("amazon:") and "?" in k:
            clean = k.split("?", 1)[0]
            seen.setdefault(clean, seen.pop(k))
    state.setdefault("failures", {})
    return state


def _parse_seen_time(value: str) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def save_state(path: Path, state: dict) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=FORGET_AFTER_DAYS)
    # Top-10 and headline entries are kept forever so a game or mod is never announced twice.
    kept = {}
    for k, v in state["seen"].items():
        if k.startswith(KEEP_FOREVER):
            kept[k] = v
            continue
        dt = _parse_seen_time(v)
        if dt is None or dt >= cutoff:
            kept[k] = v
    state["seen"] = kept
    path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def build_embed(g: FreeGame) -> dict:
    lines = []
    if g.ends_at:
        ts = int(g.ends_at.timestamp())
        lines.append(f"Free until <t:{ts}:F> (<t:{ts}:R>)")
    if g.note:
        lines.append(g.note)
    if g.original_price:
        lines.append(f"~~{g.original_price}~~ **Free**")
    embed = {
        "title": g.title[:256],
        "url": g.url,
        "description": ("\n".join(lines) or "Free to claim and keep.")[:4096],
        "color": COLORS.get(g.store, 0x5865F2),
        "author": {"name": g.store},
        "footer": {"text": "Free to keep"},
    }
    if g.image:
        embed["image"] = {"url": g.image}
    return embed


def _embed_chars(embed: dict) -> int:
    total = len(embed.get("title") or "") + len(embed.get("description") or "")
    total += len((embed.get("footer") or {}).get("text") or "")
    total += len((embed.get("author") or {}).get("name") or "")
    for f in embed.get("fields") or []:
        total += len(f.get("name") or "") + len(f.get("value") or "")
    return total


def _chunk_payload(payload: dict, max_embeds: int = 10, max_chars: int = 5500) -> list[dict]:
    """Split payloads that exceed Discord's 10-embed or 6,000-character total embed limit."""
    embeds = payload.get("embeds")
    if not embeds:
        return [payload]
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    cur_chars = 0
    for e in embeds:
        c = _embed_chars(e)
        if cur and (len(cur) >= max_embeds or cur_chars + c > max_chars):
            chunks.append(cur)
            cur, cur_chars = [], 0
        cur.append(e)
        cur_chars += c
    if cur:
        chunks.append(cur)
    out = []
    for i, chunk in enumerate(chunks):
        part = {**payload, "embeds": chunk}
        if i > 0:
            part.pop("content", None)  # only ping once
        out.append(part)
    return out


def _post_one(webhook: str, payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    for attempt in range(5):
        req = urllib.request.Request(
            webhook,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30):
                return
        except urllib.error.HTTPError as e:
            if e.code == 429:  # rate limited: wait as told, then retry
                retry = json.loads(e.read() or b"{}").get("retry_after", 2)
                time.sleep(float(retry) + 0.5)
                continue
            if e.code in (500, 502, 503, 504) and attempt < 4:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise RuntimeError(f"Discord webhook returned {e.code}: {e.read()[:300]!r}") from e
        except (urllib.error.URLError, TimeoutError):
            if attempt == 4:
                raise
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError("Discord webhook kept rate limiting us")


def post_webhook(webhook: str, payload: dict) -> None:
    parts = _chunk_payload(payload)
    for i, part in enumerate(parts):
        _post_one(webhook, part)
        if i + 1 < len(parts):
            time.sleep(1)


def announce(config: dict, game: FreeGame, dry_run: bool) -> None:
    payload = {"embeds": [build_embed(game)], "allowed_mentions": {"parse": []}}
    if config["role_id"]:
        payload["content"] = f"<@&{config['role_id']}> new free game on {game.store}!"
        payload["allowed_mentions"] = {"roles": [config["role_id"]]}
    if dry_run:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    post_webhook(config["webhook"], payload)


TRAILER_RE = re.compile(r"^\s*(co-authored-by|claude-session|signed-off-by)\s*:", re.I)


def _strip_trailers(message: str) -> str:
    """Drop git trailers (Co-authored-by, Claude-Session, ...) from a commit message."""
    return "\n".join(l for l in (message or "").splitlines() if not TRAILER_RE.match(l))


def build_update_embed(commits: list[dict], compare_url: str = "") -> Optional[dict]:
    """Build a changelog embed from a list of push commits ({id, message, url})."""
    commits = [{**c, "message": _strip_trailers(c.get("message") or "")} for c in commits]
    entries = [
        c for c in commits
        if (c.get("message") or "").strip()
        and (c.get("message") or "").splitlines()[0].strip() != "Update posted games"
    ]
    if not entries:
        return None
    head = entries[-1]
    head_sha = (head.get("id") or "")[:7]
    url = compare_url or head.get("url") or ""
    if len(entries) == 1:
        raw_lines = [l.rstrip() for l in head["message"].strip().splitlines()]
        subject = raw_lines[0].strip()
        body_lines = [l.strip() for l in raw_lines[1:] if l.strip()]
        desc_parts = [f"**{subject}**"]
        if body_lines:
            desc_parts.append("\n".join(body_lines))
        desc = "\n\n".join(desc_parts)
    else:
        lines = []
        for c in entries:
            raw_lines = [l.strip() for l in c["message"].strip().splitlines() if l.strip()]
            sha = (c.get("id") or "")[:7]
            tag = f" (`{sha}`)" if sha else ""
            lines.append(f"• **{raw_lines[0]}**{tag}")
            for extra in raw_lines[1:]:
                clean = extra.lstrip("-•* ").strip()
                if clean:
                    lines.append(f"  - {clean}")
        desc = "\n".join(lines)
    if len(desc) > 4000:
        desc = desc[:3990].rsplit("\n", 1)[0] + "\n…"
    footer = f"Commit {head_sha} · Checking all stores now" if head_sha else "Checking all stores now"
    embed = {
        "title": "FreeGameBot updated — Changelog",
        "description": desc,
        "color": 0x57F287,
        "footer": {"text": footer},
    }
    if url:
        embed["url"] = url
    return embed


def _load_push_update(config: dict) -> tuple[list[dict], str]:
    if config.get("github_event_name") == "push" and config.get("github_event_path"):
        p = Path(config["github_event_path"])
        if p.exists():
            try:
                ev = json.loads(p.read_text(encoding="utf-8"))
                commits = ev.get("commits") or ([ev["head_commit"]] if ev.get("head_commit") else [])
                url = ev.get("compare") or (ev.get("head_commit") or {}).get("url") or ""
                if commits:
                    return commits, url
            except Exception:
                pass
    msg = (config.get("update_message") or "").strip()
    if msg:
        return [{"id": config.get("update_commit") or "", "message": msg}], ""
    return [], ""


def announce_update(config: dict, dry_run: bool) -> None:
    commits, compare_url = _load_push_update(config)
    embed = build_update_embed(commits, compare_url)
    if not embed:
        return
    payload = {"embeds": [embed], "allowed_mentions": {"parse": []}}
    if dry_run:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    if config.get("webhook"):
        post_webhook(config["webhook"], payload)


def _record_failure(config: dict, state: dict, name: str, dry_run: bool) -> None:
    fails = state["failures"].get(name, 0) + 1
    state["failures"][name] = fails
    print(f"[error] {name} failed ({fails} in a row):", file=sys.stderr)
    traceback.print_exc()
    if fails == FAIL_ALERT_AFTER and config["webhook"] and not dry_run:
        post_webhook(
            config["webhook"],
            {"content": f":warning: The **{name}** check has failed {fails} times in a row. "
                        "Free games from that store may be missed until it's fixed.",
             "allowed_mentions": {"parse": []}},
        )


def _record_success(config: dict, state: dict, name: str, dry_run: bool) -> None:
    if state["failures"].pop(name, 0) >= FAIL_ALERT_AFTER and config["webhook"] and not dry_run:
        post_webhook(
            config["webhook"],
            {"content": f":white_check_mark: The **{name}** check works again.",
             "allowed_mentions": {"parse": []}},
        )


DIGESTS = {
    # source name -> (hour setting, state key for last post day, ping text)
    "itch": ("itch_digest_hour_utc", "itch_last_digest", "today's itch.io picks"),
    "moddb": ("moddb_digest_hour_utc", "moddb_last_digest", "today's notable ModDB mods"),
}


def run_digest(name: str, config: dict, state: dict, dry_run: bool, force: bool = False,
               now: Optional[datetime] = None) -> None:
    import importlib

    hour_key, last_key, ping = DIGESTS[name]
    module = importlib.import_module(f".sources.{name}", __package__)
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    catching_up = state["failures"].get(name, 0) > 0 or not state.get(last_key)
    if not force and not catching_up and (state.get(last_key) == today or now.hour < config[hour_key]):
        return
    try:
        payload, keys = module.build_digest(config, state, now)
    except Exception:
        _record_failure(config, state, name, dry_run)
        return
    _record_success(config, state, name, dry_run)
    if payload:
        payload["allowed_mentions"] = {"parse": []}
        if config["role_id"]:
            payload["content"] = f"<@&{config['role_id']}> {ping}"
            payload["allowed_mentions"] = {"roles": [config["role_id"]]}
        if dry_run:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            try:
                post_webhook(config["webhook"], payload)
            except Exception:
                print(f"[error] {name}: failed to post digest to Discord:", file=sys.stderr)
                traceback.print_exc()
                return
    print(f"[info] {name}: digest {'posted' if payload else 'had nothing new'}, {len(keys)} entr(ies) remembered")
    stamp = now.isoformat()
    for k in keys:
        state["seen"].setdefault(k, stamp)
    # If we caught up before today's scheduled digest hour, stamp yesterday so we don't
    # re-run every 30 min, while still running today's normal digest on schedule.
    if now.hour < config[hour_key] and not force:
        state[last_key] = (now.date() - timedelta(days=1)).isoformat()
    else:
        state[last_key] = today


def run_once(config: dict, dry_run: bool = False, force_digests: frozenset = frozenset()) -> int:
    state = load_state(config["state_file"])
    now = datetime.now(timezone.utc).isoformat()
    new_count = 0
    announce_update(config, dry_run)
    try:
        for name in config["sources"]:
            if name in DIGESTS:
                continue  # daily digests, handled below
            fetch = get_fetch(name)
            if not fetch:
                print(f"[warn] unknown source '{name}', skipping", file=sys.stderr)
                continue
            try:
                games = fetch(config)
            except Exception:
                _record_failure(config, state, name, dry_run)
                continue
            _record_success(config, state, name, dry_run)
            print(f"[info] {name}: {len(games)} free-to-keep offer(s) live")
            for g in games:
                if g.key in state["seen"]:
                    continue
                print(f"[new] {g.store}: {g.title} -> {g.url}")
                announce(config, g, dry_run)
                state["seen"][g.key] = now
                new_count += 1
                time.sleep(1)
        for name in DIGESTS:
            if name in config["sources"]:
                run_digest(name, config, state, dry_run, force=name in force_digests)
    finally:
        if not dry_run:
            save_state(config["state_file"], state)
    print(f"[info] posted {new_count} new game(s)")
    return new_count


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print instead of posting; don't save state")
    ap.add_argument("--loop", type=float, metavar="MINUTES", help="keep running, checking every N minutes")
    ap.add_argument("--itch-now", action="store_true", help="build the itch.io digest now, whatever the time")
    ap.add_argument("--moddb-now", action="store_true", help="build the ModDB digest now, whatever the time")
    ap.add_argument("--mark-seen", action="store_true",
                    help="record everything currently free as already posted, without posting")
    ap.add_argument("--next-epic-check", action="store_true",
                    help="print when to check again for Epic's next unlock (Unix time), or nothing")
    args = ap.parse_args()
    config = load_config()

    if args.next_epic_check:
        if "epic" in config["sources"]:
            from .sources import epic
            at = epic.next_check_at(epic.fetch_feed(config))
            if at:
                print(int(at.timestamp()))
        return

    if args.mark_seen:
        state = load_state(config["state_file"])
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        today = now_dt.date().isoformat()
        for name in config["sources"]:
            try:
                if name in DIGESTS:
                    import importlib
                    _, last_key, _ = DIGESTS[name]
                    _, keys = importlib.import_module(f".sources.{name}", __package__).build_digest(config, state, now_dt)
                    for k in keys:
                        state["seen"].setdefault(k, now)
                    state[last_key] = today
                    continue
                fetch = get_fetch(name)
                if not fetch:
                    continue
                for g in fetch(config):
                    state["seen"].setdefault(g.key, now)
            except Exception:
                print(f"[error] {name} failed during --mark-seen:", file=sys.stderr)
                traceback.print_exc()
        save_state(config["state_file"], state)
        print(f"[info] marked {len(state['seen'])} offer(s) as seen")
        return

    if not config["webhook"] and not args.dry_run:
        sys.exit("DISCORD_WEBHOOK_URL is not set (use --dry-run to test without it)")

    if not args.loop:
        force = frozenset(n for n, on in (("itch", args.itch_now), ("moddb", args.moddb_now)) if on)
        run_once(config, args.dry_run, force)
        return
    while True:
        try:
            run_once(config, args.dry_run)
        except Exception:
            traceback.print_exc()
        time.sleep(args.loop * 60)


if __name__ == "__main__":
    main()
