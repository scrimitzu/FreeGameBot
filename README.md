# Free Games Alerter

Posts a message to your Discord server whenever a game becomes **free to claim and keep** on:

- **Epic Games Store** (official free-games feed, including the daily holiday mystery games once they unlock)
- **Steam** (100%-off "Free to keep" promotions; free weekends, demos and free-to-play games are ignored)
- **GOG** (homepage giveaways, plus any game discounted to 0)
- **Ubisoft Store** (giveaways from ubisoft.com/games/free, plus games at 100% off)
- **Humble Store** (games at 100% off)
- **Amazon Luna, formerly Prime Gaming** (the monthly games to keep; claiming needs Prime)
- **itch.io, as one daily digest** (around 18:00 Romanian time): the top 5 best-rated paid games that are 100% off right now (4+ stars from 20+ ratings), plus any free game that newly enters itch.io's top 10 by rating or by top sellers. Each game is only mentioned once, even if it drops out of the top 10 and comes back. On the first run the current top 10s are remembered without posting, so you only hear about newcomers. Demos are skipped.

It also posts **one daily digest of notable mods from ModDB** (same time as itch.io, only on days with something new):
- Reads ModDB's official curated **Headlines RSS feed** (`rss.moddb.com/headlines/feed/rss.xml`), which highlights major mod releases, overhauls, and big updates (~2–4 posts a week) without hitting Cloudflare's bot challenge.
- The first digest posts a compact summary of the current ModDB headlines as a starting point; after that, each new headline gets its own rich Discord card with cover image, summary, link, and date. Each headline is posted once, ever.

It runs on GitHub Actions for free (scheduled every 30 minutes, though GitHub often runs it only every few hours, see [Good to know](#good-to-know)), posts through a Discord webhook (no bot account, no server), and remembers what it already posted in `state.json` so nothing is posted twice. If a store check keeps failing (6 times in a row), it posts a warning in the channel instead of going quiet.

Plain Python 3.10+. Amazon and Humble only render in a real browser, so for those two the workflow also installs Playwright with headless Chromium (cached, adds about a minute per run). Turn them off with `ENABLED_SOURCES` if you don't want that.

## Setup (about 5 minutes)

### 1. Make a Discord webhook
1. In Discord: **Server Settings → Integrations → Webhooks → New Webhook**.
2. Pick the channel, name it (e.g. "Free Games"), optionally give it an avatar.
3. **Copy Webhook URL**. Treat it like a password: anyone with it can post in that channel.

### 2. Put the code on GitHub
1. Create a new repository on GitHub. **Public** is recommended: Actions minutes are unlimited for public repos, and nothing secret is stored in the code. (Private also works, but it uses about 1,500 of your 2,000 free minutes a month at the 30-minute interval; change the cron to `7 * * * *` for hourly and remove the `wait-for-epic` job if you go private.)
2. Upload everything in this folder, including the hidden `.github` folder.

### 3. Add the webhook as a secret
In the repo: **Settings → Secrets and variables → Actions → New repository secret**
- Name: `DISCORD_WEBHOOK_URL`
- Value: the webhook URL from step 1

### 4. Run it once
**Actions → Check for free games → Run workflow.** Whatever is free right now gets posted, and from then on only new games are posted.

If you'd rather not get the current games, run locally once with `python -m freegames --mark-seen` and commit the resulting `state.json` before step 4.

## Optional settings
Set these under **Settings → Secrets and variables → Actions → Variables**:

| Variable | Default | What it does |
|---|---|---|
| `DISCORD_ROLE_ID` | (none) | Pings this role with each new game. Right-click the role with Developer Mode on → Copy Role ID. |
| `COUNTRY` | `RO` | Store region for prices and availability. |
| `CURRENCY` | `EUR` | Currency for GOG prices. |
| `ENABLED_SOURCES` | `epic,steam,gog,ubisoft,humble,amazon,itch,moddb` | Turn stores on or off. |
| `ITCH_MIN_RATING` | `4.0` | Minimum star rating for itch.io 100%-off picks. |
| `ITCH_MIN_RATINGS` | `20` | Minimum number of ratings for itch.io 100%-off picks. |
| `ITCH_DIGEST_HOUR_UTC` | `16` | Hour (UTC) after which the daily itch.io digest is posted. 16 = 18:00 in Romania. |
| `MODDB_DIGEST_HOUR_UTC` | `16` | Hour (UTC) after which the daily ModDB digest is posted. |
| `STEAM_INCLUDE_DLC` | off | `true` also posts free-to-keep Steam DLC (e.g. game starter packs). |

## Running it elsewhere
The same code runs anywhere Python does, e.g. an always-on mini PC or a free Oracle Cloud VM:

```bash
export DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/..."
python3 -m freegames --loop 30     # check every 30 minutes, forever
python3 -m freegames --dry-run     # print what would be posted, change nothing
python3 -m freegames --dry-run --itch-now   # preview today's itch.io digest right away
python3 -m freegames --dry-run --moddb-now  # preview today's ModDB digest right away
```

For Amazon and Humble on your own machine, also run once:
`pip install playwright && python3 -m playwright install --with-deps chromium`

(For a mini PC, a cron entry like `*/30 * * * * cd /path/to/bot && DISCORD_WEBHOOK_URL=... python3 -m freegames` works too.)

## Good to know
- **GitHub schedules often run late.** In December 2026 the 30-minute schedule really ran every 3 to 10 hours. So that Epic games are still posted on time, each run looks up when Epic's next free game unlocks, and if that is within 5.5 hours it waits and checks again 2 minutes after the unlock. Other stores can still be a few hours late. For exact timing, run the bot on an always-on machine with `--loop 30`.
- **GitHub pauses scheduled workflows** in public repos after 60 days with no repo activity. The bot commits `state.json` every time it posts a game, which should keep it active, but if it ever does get paused GitHub emails you and one click on the Actions tab re-enables it.
- **GOG giveaways** are read from the homepage HTML. GOG has changed that markup before; if they change it again, the GOG check may miss a giveaway without failing, so the 100%-off catalog check is there as a second net.
- **Amazon Luna** always has some games to keep, so if the bot finds none it counts that as a failed check. Amazon sometimes blocks cloud servers; if you get the failure warning for Amazon, running the bot on your mini PC usually fixes it.
- **Ubisoft** uses the same public search key and IDs as ubisoft.com. If Ubisoft changes them, the bot will warn after 6 failed checks; the comments in `freegames/sources/ubisoft.py` say where to find new ones.
- **EA app** isn't included: EA doesn't run free-to-keep giveaways in its own app. Its free games go out through Epic and Amazon, which are covered.
- **itch.io** listings don't show a game's normal price, so the digest filters by rating rather than price. itch.io sometimes has outages (it did on 17 Dec 2026); a missed day just means the digest comes the next day, and repeated failures trigger the usual warning.
- **ModDB** uses ModDB's official curated Headlines RSS feed (`rss.moddb.com/headlines/feed/rss.xml`), which highlights ~2–4 major mod spotlights a week and works reliably from GitHub Actions without Cloudflare blocks. Quiet days mean no post.
- Times in the messages use Discord's timestamps, so everyone sees them in their own time zone.

## Adding another store
1. Create `freegames/sources/<store>.py` with a `fetch(config) -> list[FreeGame]` that returns only free-to-keep offers. Give each one a stable `key` such as `"<store>:<id>"`.
2. Register it in `freegames/sources/__init__.py`.
3. Add a parser test in `tests/` (run all with `python -m unittest discover -s tests`).

## Tests
```bash
python -m unittest discover -s tests
```
