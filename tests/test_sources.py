"""Offline parser tests. Run with: python -m unittest discover -s tests"""
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from freegames.sources import amazon, epic, gog, humble, itch, steam, ubisoft

FIX = Path(__file__).parent / "fixtures"


class EpicTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((FIX / "epic.json").read_text())

    def test_active_free_game_found_and_mystery_skipped(self):
        now = datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc)
        games = epic.parse(self.data, now)
        self.assertEqual([g.title for g in games], ["My Time at Sandrock"])
        g = games[0]
        self.assertEqual(g.url, "https://store.epicgames.com/en-US/p/my-time-at-sandrock")
        self.assertEqual(g.ends_at, datetime(2026, 12, 18, 16, 0, tzinfo=timezone.utc))

    def test_upcoming_mystery_game_not_posted_early(self):
        now = datetime(2026, 12, 18, 17, 0, tzinfo=timezone.utc)
        self.assertEqual([g.title for g in epic.parse(self.data, now)], [])


class SteamTest(unittest.TestCase):
    def test_search_keeps_only_100_percent_off(self):
        rows = steam.parse_search((FIX / "steam_search.html").read_text())
        self.assertEqual([r["appid"] for r in rows], ["844890"])
        self.assertIn("Ishizuchi", rows[0]["title"])

    def test_free_to_keep_note(self):
        note = steam.free_to_keep_note((FIX / "steam_app.html").read_text())
        self.assertEqual(note, "Free to keep when you get it before 25 Dec @ 10:00am.")
        self.assertIsNone(steam.free_to_keep_note("<p>Free to Play</p>"))

    def test_live_search_snapshot(self):
        rows = steam.parse_search((FIX / "steam_search_live.html").read_text())
        self.assertEqual([r["appid"] for r in rows], ["844890"])

    def test_parse_end(self):
        now = datetime(2026, 12, 17, tzinfo=timezone.utc)
        end = steam.parse_end("Free to keep when you get it before 25 Dec @ 10:00am.", now)
        self.assertEqual(end, datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc))
        end = steam.parse_end("Free to keep when you get it before 2 Jan @ 6:00pm.", now)
        self.assertEqual(end, datetime(2027, 1, 2, 18, 0, tzinfo=timezone.utc))


class GogTest(unittest.TestCase):
    def test_banner_giveaway(self):
        page = (
            '<a class="giveaway-banner ng-star-inserted" href="/en/game/some_game">'
            '<span class="giveaway-banner__title">Claim Some Game and don\'t miss the best GOG offers in the future!</span>'
            '<gog-countdown-timer end-date="1766073600000"></gog-countdown-timer></a>'
        )
        [g] = gog.parse_homepage(page)
        self.assertEqual(g.title, "Some Game")
        self.assertEqual(g.url, "https://www.gog.com/en/game/some_game")
        self.assertEqual(g.ends_at.year, 2025)

    def test_component_giveaway_without_title(self):
        page = '<giveaway><a href="https://www.gog.com/en/game/other_game" class="giveaway__overlay-link"></a></giveaway>'
        [g] = gog.parse_homepage(page)
        self.assertEqual(g.title, "Other Game")

    def test_no_giveaway(self):
        self.assertEqual(gog.parse_homepage('<style>--c-giveaway-background: red</style>'), [])

    def test_catalog_only_zero_price_discounted(self):
        data = {"products": [
            {"id": "1", "slug": "free_one", "title": "Free One",
             "price": {"base": "9,99 €", "discount": "-100%", "finalMoney": {"amount": "0.00"}}},
            {"id": "2", "slug": "cheap", "title": "Cheap",
             "price": {"base": "5,99 €", "discount": "-85%", "finalMoney": {"amount": "0.89"}}},
        ]}
        self.assertEqual([g.title for g in gog.parse_catalog(data)], ["Free One"])


class HumbleTest(unittest.TestCase):
    def test_only_100_percent_tiles(self):
        tiles = [  # shape returned by READ_TILES_JS on the live page (Dec 2026)
            {"href": "/store/stellar-end-demo-version", "text": "Stellar End Demo Version", "image": None},
            {"href": "/store/the-black-within", "text": "The Black Within\n-96%\n€0.51\nincl. tax",
             "image": "https://hb-prd.imgix.net/product-media/a.jpg"},
            {"href": "/store/some-giveaway", "text": "Some Giveaway\n-100%\n€0.00\nincl. tax",
             "image": "https://hb-prd.imgix.net/product-media/b.jpg"},
        ]
        [g] = humble.parse_tiles(tiles)
        self.assertEqual((g.title, g.url, g.key),
                         ("Some Giveaway", "https://www.humblebundle.com/store/some-giveaway", "humble:some-giveaway"))


class AmazonTest(unittest.TestCase):
    def test_offers(self):
        offers = [
            {"href": "/claims/cool-game/dp/amzn1.pg.item.123", "title": "  Cool Game \n", "image": "https://m.media-amazon.com/x.jpg"},
            {"href": "/claims/x", "title": "", "image": None},
        ]
        [g] = amazon.parse_offers(offers)
        self.assertEqual(g.title, "Cool Game")
        self.assertEqual(g.url, "https://luna.amazon.com/claims/cool-game/dp/amzn1.pg.item.123")


class UbisoftTest(unittest.TestCase):
    def test_store_hits(self):
        hits = [
            {"id": "a", "name": "Free One", "promotion_percentage": 100, "price": {"GBP": 0},
             "default_price": {"GBP": 19.99}, "product_type": "Games", "link": "https://store.ubisoft.com/uk/free-one/a.html"},
            {"id": "b", "name": "Riders Republic", "promotion_percentage": 90, "price": {"GBP": 3.5},
             "product_type": "Games", "link": "https://store.ubisoft.com/uk/riders-republic/b.html"},
            {"id": "c", "name": "Some DLC", "promotion_percentage": 100, "price": {"GBP": 0}, "product_type": "DLCs"},
        ]
        [g] = ubisoft.parse_store_hits(hits)
        self.assertEqual((g.title, g.original_price), ("Free One", "19.99 GBP"))

    def test_news_giveaway(self):
        data = {"news": [
            {"newsId": "1", "type": "Giveaway", "title": "Get Assassin's Creed for free",
             "links": [{"param": "https://register.ubisoft.com/x"}], "expirationDate": "2026-12-24T15:00:00Z"},
            {"newsId": "2", "type": "News", "title": "Patch notes"},
        ]}
        [g] = ubisoft.parse_news(data)
        self.assertEqual(g.url, "https://register.ubisoft.com/x")
        self.assertEqual(g.ends_at.day, 24)


def _free_cell(gid, title, rating=4.9, n=1000):
    return (f'<div data-game_id="{gid}" class="game_cell has_cover"><div class="game_cell_data"><div class="game_title">'
            f'<a href="https://dev.itch.io/g{gid}" data-action="game_grid" class="title game_link" data-label="game:{gid}:title">{title}</a></div>'
            f'<div data-tooltip="{rating} average rating from {n:,} total ratings" class="game_rating"></div></div></div>')


class ItchTest(unittest.TestCase):
    def setUp(self):
        self.sale_html = (FIX / "itch_cell.html").read_text()
        self.top = {"top rated": ["1", "2"], "top sellers": ["2", "3"]}

    def fake_fetch(self, url):
        if "on-sale" in url:
            return {"content": self.sale_html, "num_items": 2}
        ids = self.top["top rated" if "top-rated" in url else "top sellers"]
        titles = {"4": "Cool Demo [DEMO]"}
        return {"content": "".join(_free_cell(i, titles.get(i, f"Game {i}")) for i in ids), "num_items": len(ids)}

    def digest(self, state):
        return itch.build_digest({}, state, fetch_json=self.fake_fetch, end_lookup=lambda p: None)

    def test_parse_live_cell(self):
        a, b = itch.parse_cells(self.sale_html)
        self.assertEqual((a["title"], a["sale_pct"], a["rating"], a["ratings"], a["sale_id"]),
                         ("Lord of Chaos", 100, 4.82, 213, "182780"))
        self.assertEqual(b["sale_pct"], 20)

    def test_daily_digest_flow(self):
        state = {"seen": {}}
        # First run: the sale is posted, current top-10s are remembered silently.
        payload, keys = self.digest(state)
        self.assertEqual(len(payload["embeds"]), 1)
        self.assertIn("Lord of Chaos", payload["embeds"][0]["description"])
        self.assertNotIn("Merry Crisis", payload["embeds"][0]["description"])
        for k in keys:
            state["seen"][k] = "2026-12-17T00:00:00+00:00"
        # Next day: nothing new at all.
        self.assertEqual(self.digest(state), (None, []))
        # A newcomer and a demo enter the top 10; game 1 drops out.
        self.top = {"top rated": ["2", "5", "4"], "top sellers": ["2", "3"]}
        payload, keys = self.digest(state)
        [embed] = payload["embeds"]
        self.assertIn("Game 5", embed["description"])
        self.assertNotIn("Demo", embed["description"])
        for k in keys:
            state["seen"][k] = "2026-12-18T00:00:00+00:00"
        # Game 1 comes back: not announced again.
        self.top = {"top rated": ["1", "2", "5"], "top sellers": ["2", "3"]}
        self.assertEqual(self.digest(state), (None, []))

    def test_rating_floor(self):
        low = self.sale_html.replace("4.82 average rating from 213", "3.50 average rating from 213")
        self.assertEqual(itch.pick_sales(itch.parse_cells(low), {}, 4.0, 20), [])


if __name__ == "__main__":
    unittest.main()


class ModDBTest(unittest.TestCase):
    def setUp(self):
        from freegames.sources import moddb
        self.moddb = moddb
        self.popular = (FIX / "moddb_popular.html").read_text()
        self.releases = (FIX / "moddb_releases.html").read_text()

    def fake_fetch(self, url):
        if "/mods/page/1?" in url:
            return self.popular
        if "/downloads/page/1?" in url:
            return self.releases
        if url.endswith("/mods/the-horse-lords-a-total-modification-for-bfme"):
            return (FIX / "moddb_mod.html").read_text()
        return "<html></html>"

    def digest(self, state, top_n=10):
        return self.moddb.build_digest({"moddb_top_n": top_n}, state, fetch_html=self.fake_fetch)

    def test_parsers(self):
        mods = self.moddb.parse_popular(self.popular)
        self.assertEqual([m["path"] for m in mods][:3],
                         ["/mods/stalker-anomaly", "/mods/the-horse-lords-a-total-modification-for-bfme", "/mods/brutal-doom"])
        self.assertEqual(mods[0]["visits"], 19447)
        self.assertEqual(mods[1]["game"], "Battle for Middle-earth II: Rise of the Witch King")
        files = self.moddb.parse_releases(self.releases)
        self.assertEqual(len(files), 4)
        self.assertEqual(files[2]["mod_path"], "/mods/ntw6-empires")
        self.assertEqual(files[2]["blurb"], "The full installer & all factions.")
        self.assertEqual(files[0]["category"], "Full Version")

    def test_first_run_posts_chart_but_not_releases(self):
        payload, keys = self.digest({"seen": {}})
        self.assertEqual(len(payload["embeds"]), 1)
        e = payload["embeds"][0]
        self.assertEqual(e["title"], "ModDB: the top 20 most popular mods right now")
        self.assertEqual(e["description"].count("\n") + 1, 4)
        self.assertIn("moddb:top:/mods/brutal-doom", keys)
        self.assertIn("moddb:file:/mods/c3-unofficial/downloads/c3-unofficial-beta-071-macos", keys)

    def test_releases_from_popular_mods_grouped_one_post(self):
        seen = {"moddb:top:" + p: "x" for p in (
            "/mods/stalker-anomaly", "/mods/the-horse-lords-a-total-modification-for-bfme",
            "/mods/brutal-doom", "/mods/ntw6-empires")}
        payload, keys = self.digest({"seen": dict(seen)})
        self.assertEqual(len(payload["embeds"]), 1)
        desc = payload["embeds"][0]["description"]
        # ranked order: Brutal Doom (#3) before NTW6 (#4); unpopular C3 left out
        self.assertLess(desc.index("Brutal Doom"), desc.index("NTW6"))
        self.assertNotIn("C3", desc)
        self.assertIn("+1 more file", desc)
        self.assertEqual(desc.count("NTW6: Empires]("), 1)
        # all files remembered, so tomorrow has nothing new
        for k in keys:
            seen[k] = "x"
        self.assertIsNone(self.digest({"seen": seen})[0])

    def test_top_n_limits_releases_and_newcomer_announced(self):
        seen = {"moddb:top:/mods/stalker-anomaly": "x", "moddb:file:/mods/x/downloads/y": "x"}
        payload, _ = self.digest({"seen": seen}, top_n=3)
        titles = [e["title"] for e in payload["embeds"]]
        self.assertEqual(titles, ["ModDB: new releases from popular mods", "Age of the Ring", "Brutal Doom", "NTW6: Empires"])
        self.assertNotIn("NTW6", payload["embeds"][0]["description"])  # NTW6 is #4 here, outside top 3

    def test_empty_page_raises(self):
        with self.assertRaises(RuntimeError):
            self.moddb.build_digest({}, {"seen": {}}, fetch_html=lambda u: "<html></html>")

    def test_profile_parsed(self):
        d = self.moddb.parse_profile((FIX / "moddb_mod.html").read_text())
        self.assertEqual(d["developer"], "Haterade Industries")
        self.assertEqual(d["release date"], "TBD")
        self.assertEqual(d["genre"], "Real Time Strategy")
        self.assertEqual(d["watchers"], "513 members")
        self.assertTrue(d["og:description"].startswith("Tales from the Age of Men is a total conversion overhaul mod for Mount & Blade"))

    def test_newcomer_gets_rich_card(self):
        seen = {"moddb:top:/mods/stalker-anomaly": "x", "moddb:file:/mods/x/downloads/y": "x"}
        payload, _ = self.digest({"seen": seen}, top_n=3)
        card = next(e for e in payload["embeds"] if e["title"] == "Age of the Ring")
        self.assertEqual(card["author"]["name"], "New in ModDB's top 20")
        fields = {f["name"]: f["value"] for f in card["fields"]}
        self.assertEqual(fields["Popularity"], "#2 on ModDB")
        self.assertEqual(fields["Developer"], "Haterade Industries")
        self.assertEqual(fields["Genre"], "Real Time Strategy · Fantasy")
        self.assertEqual(fields["Release"], "Not released yet")
        self.assertEqual(fields["Visits today"], "2,178")
        self.assertTrue(card["description"].endswith("as the power…"))
        self.assertEqual(card["image"]["url"], "https://media.moddb.com/images/mods/1/66/65170/TAOMLOGO.png")
        # mods without a reachable page still get a card from the listing
        doom = next(e for e in payload["embeds"] if e["title"] == "Brutal Doom")
        self.assertIn("thumbnail", doom)
        self.assertEqual({f["name"]: f["value"] for f in doom["fields"]}["Game"], "Doom")
