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
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import USER_AGENT, FreeGame
from .sources import SOURCE_MODULES, get_fetch

COLORS = {
    "Epic Games Store": 0x2A2A2A, "Steam": 0x1B2838, "GOG": 0x86328A,
    "Ubisoft Store": 0x0070FF, "Humble Store": 0xCC2929, "Amazon Luna (Prime)": 0x00A8E1,
}
FAIL_ALERT_AFTER = 6       # consecutive failed checks of one store before warning in Discord
FORGET_AFTER_DAYS = 120    # drop old entries from the state file
KEEP_FOREVER = ("itch:top:", "moddb:top:")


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
    }


def load_state(path: Path) -> dict:
    if path.exists():
        state = json.loads(path.read_text())
    else:
        state = {}
    state.setdefault("seen", {})
    state.setdefault("failures", {})
    return state


def save_state(path: Path, state: dict) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=FORGET_AFTER_DAYS)
    # Top-10 entries are kept forever so a game or mod is never announced twice.
    state["seen"] = {
        k: v for k, v in state["seen"].items()
        if k.startswith(KEEP_FOREVER) or datetime.fromisoformat(v) >= cutoff
    }
    path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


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
        "description": "\n".join(lines) or "Free to claim and keep.",
        "color": COLORS.get(g.store, 0x5865F2),
        "author": {"name": g.store},
        "footer": {"text": "Free to keep"},
    }
    if g.image:
        embed["image"] = {"url": g.image}
    return embed


def post_webhook(webhook: str, payload: dict) -> None:
    body = json.dumps(payload).encode()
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
            raise RuntimeError(f"Discord webhook returned {e.code}: {e.read()[:300]!r}") from e
    raise RuntimeError("Discord webhook kept rate limiting us")


def announce(config: dict, game: FreeGame, dry_run: bool) -> None:
    payload = {"embeds": [build_embed(game)], "allowed_mentions": {"parse": []}}
    if config["role_id"]:
        payload["content"] = f"<@&{config['role_id']}> new free game on {game.store}!"
        payload["allowed_mentions"] = {"roles": [config["role_id"]]}
    if dry_run:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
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
        post_webhook(config["webhook"], {"content": f":white_check_mark: The **{name}** check works again."})


DIGESTS = {
    # source name -> (hour setting, state key for last post day, ping text)
    "itch": ("itch_digest_hour_utc", "itch_last_digest", "today's itch.io picks"),
    "moddb": ("moddb_digest_hour_utc", "moddb_last_digest", "today's notable ModDB mods"),
}


def run_digest(name: str, config: dict, state: dict, dry_run: bool, force: bool = False) -> None:
    import importlib

    hour_key, last_key, ping = DIGESTS[name]
    module = importlib.import_module(f".sources.{name}", __package__)
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    if not force and (state.get(last_key) == today or now.hour < config[hour_key]):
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
            post_webhook(config["webhook"], payload)
    print(f"[info] {name}: digest {'posted' if payload else 'had nothing new'}, {len(keys)} entr(ies) remembered")
    stamp = now.isoformat()
    for k in keys:
        state["seen"].setdefault(k, stamp)
    state[last_key] = today


def run_once(config: dict, dry_run: bool = False, force_digests: frozenset = frozenset()) -> int:
    state = load_state(config["state_file"])
    now = datetime.now(timezone.utc).isoformat()
    new_count = 0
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
    args = ap.parse_args()
    config = load_config()

    if args.mark_seen:
        state = load_state(config["state_file"])
        now = datetime.now(timezone.utc).isoformat()
        for name in config["sources"]:
            if name in DIGESTS:
                import importlib
                _, keys = importlib.import_module(f".sources.{name}", __package__).build_digest(config, state)
                for k in keys:
                    state["seen"].setdefault(k, now)
                continue
            for g in get_fetch(name)(config):
                state["seen"].setdefault(g.key, now)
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
