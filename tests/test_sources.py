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
