"""Offline parser tests. Run with: python -m unittest discover -s tests"""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from freegames import main as bot_main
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

    def test_active_mystery_placeholder_and_nonzero_price_skipped_and_bundle_url(self):
        now = datetime(2026, 12, 19, 17, 0, tzinfo=timezone.utc)
        active_offer = [{"promotionalOffers": [{
            "startDate": "2026-12-19T16:00:00.000Z",
            "endDate": "2026-12-20T16:00:00.000Z",
            "discountSetting": {"discountType": "PERCENTAGE", "discountPercentage": 0},
        }]}]
        payload = {"data": {"Catalog": {"searchStore": {"elements": [
            {"id": "m1", "title": "Mystery Game 4 - Holiday Sale 2026", "productSlug": "[]",
             "price": {"totalPrice": {"discountPrice": 0}}, "promotions": {"promotionalOffers": active_offer}},
            {"id": "p1", "title": "Not Actually Free", "productSlug": "paid-game",
             "price": {"totalPrice": {"discountPrice": 999}}, "promotions": {"promotionalOffers": active_offer}},
            {"id": "b1", "title": "Trilogy Pack", "offerType": "BUNDLE", "productSlug": "trilogy-pack",
             "price": {"totalPrice": {"discountPrice": 0}}, "promotions": {"promotionalOffers": active_offer}},
        ]}}}}
        [g] = epic.parse(payload, now)
        self.assertEqual(g.title, "Trilogy Pack")
        self.assertEqual(g.url, "https://store.epicgames.com/en-US/bundles/trilogy-pack")

    @staticmethod
    def _feed(title, group, start="2026-12-25T16:00:00.000Z"):
        offer = {"startDate": start, "endDate": "2026-12-26T16:00:00.000Z",
                 "discountSetting": {"discountPercentage": 0}}
        return {"data": {"Catalog": {"searchStore": {"elements": [
            {"id": "x", "title": title, "promotions": {group: [{"promotionalOffers": [offer]}]}}]}}}}

    def test_next_check_is_just_after_the_next_unlock(self):
        feed = self._feed("Mystery Game 10", "upcomingPromotionalOffers")
        at = epic.next_check_at(feed, datetime(2026, 12, 25, 12, 30, tzinfo=timezone.utc))
        self.assertEqual(at, datetime(2026, 12, 25, 16, 2, tzinfo=timezone.utc))
        # Too far away for one GitHub job: leave it to a later run.
        self.assertIsNone(epic.next_check_at(feed, datetime(2026, 12, 25, 5, 0, tzinfo=timezone.utc)))

    def test_next_check_retries_while_the_feed_lags_then_gives_up(self):
        now = datetime(2026, 12, 25, 16, 3, tzinfo=timezone.utc)
        retry = datetime(2026, 12, 25, 16, 8, tzinfo=timezone.utc)
        for feed in (self._feed("Mystery Game 10", "promotionalOffers"),
                     self._feed("DEATHLOOP", "upcomingPromotionalOffers")):
            self.assertEqual(epic.next_check_at(feed, now), retry)
            self.assertIsNone(epic.next_check_at(feed, datetime(2026, 12, 25, 18, 30, tzinfo=timezone.utc)))
        self.assertIsNone(epic.next_check_at(self._feed("DEATHLOOP", "promotionalOffers"), now))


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
        end = steam.parse_end("Free to keep when you get it before Dec 25 @ 10:00am.", now)
        self.assertEqual(end, datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc))
        end = steam.parse_end("Free to keep when you get it before 25 Dec, 2026 @ 10:00am.", now)
        self.assertEqual(end, datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc))
        end = steam.parse_end("Free to keep when you get it before 2 Jan @ 6:00pm.", now)
        self.assertEqual(end, datetime(2027, 1, 2, 18, 0, tzinfo=timezone.utc))

    def test_reordered_search_attrs_and_hashed_og_image(self):
        html_reordered = (
            '<a class="search_result_row" data-ds-appid="5711280" '
            'href="https://store.steampowered.com/app/5711280/Vampire_Party/?snr=1">'
            '<span class="title">Vampire Party</span>'
            '<div data-discount="100" data-price-final="0"></div></a>'
        )
        [row] = steam.parse_search(html_reordered)
        self.assertEqual(row["appid"], "5711280")
        app_html = (
            '<meta property="og:image" content="https://shared.fastly.steamstatic.com/'
            'store_item_assets/steam/apps/5711280/abc123hash/capsule_616x353.jpg">'
        )
        self.assertEqual(
            steam.app_image(app_html, appid="5711280"),
            "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/5711280/abc123hash/capsule_616x353.jpg",
        )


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
        page = (
            '<giveaway><a href="https://www.gog.com/en/game/other_game" class="giveaway__overlay-link"></a>'
            '<picture class="giveaway__image">'
            '<source srcset="https://images.gog-statics.com/abc_giveaway_943x418.jpg, '
            'https://images.gog-statics.com/abc_giveaway_943x418_2x.jpg 2x" type="image/jpeg">'
            '<img alt="Other Game giveaway"></picture></giveaway>'
        )
        [g] = gog.parse_homepage(page)
        self.assertEqual(g.title, "Other Game")
        self.assertEqual(g.image, "https://images.gog-statics.com/abc_giveaway_943x418_2x.jpg")

    def test_hash_giveaway_link_uses_title_slug_for_key(self):
        page = (
            '<a class="giveaway-banner" href="/#giveaway">'
            '<span class="giveaway-banner__title">Claim Circle Empires</span></a>'
        )
        [g] = gog.parse_homepage(page)
        self.assertEqual(g.key, "gog:circle_empires")
        self.assertEqual(g.url, "https://www.gog.com/#giveaway")

    def test_no_giveaway(self):
        self.assertEqual(gog.parse_homepage('<style>--c-giveaway-background: red</style>'), [])

    def test_catalog_only_zero_price_discounted(self):
        data = {"products": [
            {"id": "1", "slug": "free_one", "title": "Free One",
             "storeLink": "/en/game/free_one", "coverHorizontal": "//images.gog-statics.com/free.jpg",
             "price": {"base": "9,99 €", "discount": "-100%", "finalMoney": {"amount": "0.00"}}},
            {"id": "2", "slug": "cheap", "title": "Cheap",
             "price": {"base": "5,99 €", "discount": "-85%", "finalMoney": {"amount": "0.89"}}},
            {"id": "3", "slug": "some_game_demo", "title": "Some Game Demo",
             "price": {"base": "0,00 €", "discount": "-100%", "finalMoney": {"amount": "0.00"}}},
        ]}
        [g] = gog.parse_catalog(data)
        self.assertEqual(g.title, "Free One")
        self.assertEqual(g.url, "https://www.gog.com/en/game/free_one")
        self.assertEqual(g.image, "https://images.gog-statics.com/free.jpg")


class HumbleTest(unittest.TestCase):
    def test_only_100_percent_tiles(self):
        tiles = [  # shape returned by READ_TILES_JS on the live page (Dec 2026)
            {"href": "/store/stellar-end-demo-version", "text": "Stellar End Demo Version", "image": None},
            {"href": "/store/stellar-end-demo-version", "text": "Stellar End Demo Version\n-100%\n€0.00", "image": None},
            {"href": "/store/cool-game-soundtrack", "text": "Cool Game Soundtrack\n-100%\n€0.00", "image": None},
            {"href": "/books/some-ebook", "text": "Some Ebook\n-100%\n€0.00", "image": None},
            {"href": "/store/the-black-within", "text": "The Black Within\n-96%\n€0.51\nincl. tax",
             "image": "https://hb-prd.imgix.net/product-media/a.jpg"},
            {"href": "/store/some-giveaway?hmb_source=search", "text": "SALE\nSome Giveaway\n-100%\n€0.00\nincl. tax",
             "image": "https://hb-prd.imgix.net/product-media/b.jpg"},
        ]
        [g] = humble.parse_tiles(tiles)
        self.assertEqual((g.title, g.url, g.key),
                         ("Some Giveaway", "https://www.humblebundle.com/store/some-giveaway", "humble:some-giveaway"))


class AmazonTest(unittest.TestCase):
    def test_offers(self):
        offers = [
            {"href": "/claims/cool-game/dp/amzn1.pg.item.123?ingress=amzn&ref_=SM_CoolGame",
             "title": "  Cool Game \n", "image": "https://m.media-amazon.com/x.jpg"},
            {"href": "/claims/cool-game/dp/amzn1.pg.item.123?ingress=amzn&ref_=SM_DifferentRef",
             "title": "Cool Game", "image": "https://m.media-amazon.com/x.jpg"},
            {"href": "/claims/x", "title": "", "image": None},
        ]
        [g] = amazon.parse_offers(offers)
        self.assertEqual(g.title, "Cool Game")
        self.assertEqual(g.key, "amazon:amzn1.pg.item.123")
        self.assertEqual(g.url, "https://luna.amazon.com/claims/cool-game/dp/amzn1.pg.item.123?ingress=amzn&ref_=SM_CoolGame")


class UbisoftTest(unittest.TestCase):
    def test_store_hits(self):
        hits = [
            {"id": "a", "name": "Free One", "promotion_percentage": 100, "price": {"GBP": 0},
             "default_price": {"GBP": 19.99}, "product_type": "Games", "link": "https://store.ubisoft.com/uk/free-one/a.html"},
            {"id": "b", "name": "Riders Republic", "promotion_percentage": 90, "price": {"GBP": 3.5},
             "product_type": "Games", "link": "https://store.ubisoft.com/uk/riders-republic/b.html"},
            {"id": "c", "name": "Some DLC", "promotion_percentage": 100, "price": {"GBP": 0}, "product_type": "DLCs"},
            {"id": "d", "name": "Star Wars Demo", "promotion_percentage": 100, "price": {"GBP": 0},
             "product_type": "Games", "link": "https://store.ubisoft.com/uk/demo/d.html"},
            {"id": "e", "name": None, "promotion_percentage": 100, "price": {"GBP": 0}, "product_type": "Games"},
        ]
        [g] = ubisoft.parse_store_hits(hits)
        self.assertEqual((g.title, g.original_price), ("Free One", "19.99 GBP"))

    def test_news_giveaway(self):
        now = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
        data = {"news": [
            {"newsId": "1", "type": "Giveaway", "title": "Get Assassin's Creed for free",
             "links": [{"param": "https://register.ubisoft.com/x"}], "expirationDate": "2026-12-24T15:00:00Z"},
            {"newsId": "2", "type": "News", "title": "Patch notes"},
            {"newsId": "3", "type": "Giveaway", "title": "Old Giveaway",
             "links": [{"param": "https://register.ubisoft.com/old"}], "expirationDate": "2026-12-10T15:00:00Z"},
            {"newsId": "4", "type": "Giveaway", "title": "Play Free Weekend & Merch Giveaway",
             "links": [{"param": "https://register.ubisoft.com/wknd"}], "expirationDate": "2026-12-24T15:00:00Z"},
        ]}
        [g] = ubisoft.parse_news(data, now=now)
        self.assertEqual(g.url, "https://register.ubisoft.com/x")
        self.assertEqual(g.ends_at.day, 24)


def _free_cell(gid, title, rating=4.9, n=1000):
    return (f'<div data-game_id="{gid}" class="game_cell has_cover">'
            f'<div class="game_thumb"><img data-lazy_src="https://img.itch.zone/g{gid}.png"></div>'
            f'<div class="game_cell_data"><div class="game_title">'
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
        # First run: the sale is posted as a card with thumbnail, current top-10s are remembered silently.
        payload, keys = self.digest(state)
        self.assertEqual(len(payload["embeds"]), 1)
        sale_card = payload["embeds"][0]
        self.assertEqual(sale_card["title"], "Lord of Chaos")
        self.assertEqual(sale_card["author"]["name"], "itch.io · Free to keep (100% off)")
        self.assertIn("thumbnail", sale_card)
        self.assertIn("GZMMek.png", sale_card["thumbnail"]["url"])
        self.assertIn("Hexnut Studios", sale_card["description"])
        for k in keys:
            state["seen"][k] = "2026-12-17T00:00:00+00:00"
        # Next day: nothing new at all.
        self.assertEqual(self.digest(state), (None, []))
        # A newcomer and a demo enter the top 10; game 1 drops out.
        self.top = {"top rated": ["2", "5", "4"], "top sellers": ["2", "3"]}
        payload, keys = self.digest(state)
        [embed] = payload["embeds"]
        self.assertEqual(embed["title"], "Game 5")
        self.assertEqual(embed["thumbnail"]["url"], "https://img.itch.zone/g5.png")
        self.assertIn("#2 top rated", embed["description"])
        for k in keys:
            state["seen"][k] = "2026-12-18T00:00:00+00:00"
        # Game 1 comes back: not announced again.
        self.top = {"top rated": ["1", "2", "5"], "top sellers": ["2", "3"]}
        self.assertEqual(self.digest(state), (None, []))

    def test_rating_floor(self):
        low = self.sale_html.replace("4.82 average rating from 213", "3.50 average rating from 213")
        self.assertEqual(itch.pick_sales(itch.parse_cells(low), {}, 4.0, 20), [])

    def test_parse_reordered_attributes(self):
        # Live itch.io HTML frequently puts class before data-game_id/href and inserts
        # dir="auto" or title="..." between attributes.
        reordered = (
            '<div class="game_cell has_cover lazy_images" data-game_id="2077106" dir="auto">'
            '<div class="game_thumb"><a href="https://studio.itch.io/test-game" class="thumb_link game_link">'
            '<img height="250" class="lazy_loaded" data-lazy_src="https://img.itch.zone/cover.png" width="315"/></a></div>'
            '<div class="game_cell_data"><div class="game_title">'
            '<a data-action="game_grid" class="title game_link" href="https://studio.itch.io/test-game" data-label="game:2077106:title">Test &amp; Game</a>'
            '<a href="/s/236958/winter-sale" title="Pay $0 or more" class="price_tag meta_tag sale"><div class="sale_tag">-100%</div></a>'
            '</div>'
            '<div class="game_text" title="Great game">Great game</div>'
            '<div class="game_author"><a href="https://studio.itch.io" data-action="game_grid">Studio &amp; Co</a></div>'
            '<div class="game_rating" tabindex="0" data-tooltip="4.91 average rating from 6,308 total ratings"></div>'
            '</div></div>'
        )
        [c] = itch.parse_cells(reordered)
        self.assertEqual(c["id"], "2077106")
        self.assertEqual(c["title"], "Test & Game")
        self.assertEqual(c["url"], "https://studio.itch.io/test-game")
        self.assertEqual(c["sale_path"], "/s/236958/winter-sale")
        self.assertEqual(c["sale_id"], "236958")
        self.assertEqual(c["sale_pct"], 100)
        self.assertEqual(c["rating"], 4.91)
        self.assertEqual(c["ratings"], 6308)
        self.assertEqual(c["image"], "https://img.itch.zone/cover.png")
        self.assertEqual(c["blurb"], "Great game")
        self.assertEqual(c["author"], "Studio & Co")

    def test_empty_top_list_raises(self):
        def empty_top(url):
            if "on-sale" in url:
                return {"content": self.sale_html, "num_items": 2}
            return {"content": "", "num_items": 0}

        with self.assertRaises(RuntimeError):
            itch.build_digest({}, {"seen": {}}, fetch_json=empty_top, end_lookup=lambda p: None)


if __name__ == "__main__":
    unittest.main()


class ModDBTest(unittest.TestCase):
    def setUp(self):
        from freegames.sources import moddb
        self.moddb = moddb
        self.rss = (FIX / "moddb_headlines.xml").read_text(encoding="utf-8")

    def test_html_entities_in_feed_parse(self):
        # 24 Dec 2026: a headline with an HTML entity broke the XML parser, and
        # ModDB wrote "C&C3: Tiberium" as "C&C3;: Tiberium"
        rss = self.rss.replace("<title>Quiet", "<title>Tolkien&rsquo;s&nbsp;World &amp; R&D &bogus; Quiet", 1)
        first = self.moddb.parse_feed(rss)[0]
        self.assertTrue(first["title"].startswith("Tolkien\u2019s World & R&D &bogus Quiet"), first["title"])
        rss = self.rss.replace("<title>Quiet", "<title>C&C3;: Tiberium Wars Quiet", 1)
        self.assertTrue(self.moddb.parse_feed(rss)[0]["title"].startswith("C&C3: Tiberium Wars Quiet"))

    def test_parse_feed(self):
        items = self.moddb.parse_feed(self.rss)
        self.assertEqual(len(items), 2)
        first, second = items
        self.assertEqual(first["guid"], "headlines16085")
        self.assertEqual(first["title"], "Quiet Rehabilitation - Out Now!")
        self.assertEqual(first["image"], "https://media.moddb.com/images/headlines/1/1/1/qr.png")
        self.assertIn("Half-Life 2 mod", first["description"])
        self.assertIn("custom weapons & maps", first["description"])
        self.assertEqual(first["published_at"], datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc))
        # Second item has no media:content, falls back to enclosure image & CDATA text
        self.assertEqual(second["image"], "https://media.moddb.com/cache/images/headlines/1/1/1/thumb_620x2000/awoiaf.jpg")
        self.assertIn("Mount & Blade: Warband", second["description"])

    def test_first_run_posts_summary_and_remembers_keys(self):
        payload, keys = self.moddb.build_digest({}, {"seen": {}}, fetch_xml=lambda u: self.rss)
        self.assertEqual(len(payload["embeds"]), 1)
        e = payload["embeds"][0]
        self.assertEqual(e["title"], "ModDB: latest featured mod headlines")
        self.assertIn("Quiet Rehabilitation - Out Now!", e["description"])
        self.assertIn("A World of Ice and Fire v12", e["description"])
        self.assertEqual(keys, ["moddb:headline:headlines16085", "moddb:headline:headlines16083"])

    def test_subsequent_run_posts_only_new_headline_cards(self):
        seen = {"moddb:headline:headlines16083": "2026-12-01T22:00:00+00:00"}
        payload, keys = self.moddb.build_digest({}, {"seen": dict(seen)}, fetch_xml=lambda u: self.rss)
        self.assertEqual(keys, ["moddb:headline:headlines16085"])
        self.assertEqual(len(payload["embeds"]), 1)
        card = payload["embeds"][0]
        self.assertEqual(card["author"]["name"], "ModDB Spotlight")
        self.assertEqual(card["title"], "Quiet Rehabilitation - Out Now!")
        self.assertEqual(card["image"]["url"], "https://media.moddb.com/images/headlines/1/1/1/qr.png")
        self.assertEqual(card["timestamp"], "2026-12-02T10:00:00+00:00")
        # Once remembered, nothing new is posted
        seen["moddb:headline:headlines16085"] = "2026-12-02T10:00:00+00:00"
        self.assertEqual(self.moddb.build_digest({}, {"seen": seen}, fetch_xml=lambda u: self.rss), (None, []))

    def test_empty_or_invalid_feed_raises(self):
        with self.assertRaises(RuntimeError):
            self.moddb.build_digest({}, {"seen": {}}, fetch_xml=lambda u: "<rss><channel></channel></rss>")
        with self.assertRaises(RuntimeError):
            self.moddb.build_digest({}, {"seen": {}}, fetch_xml=lambda u: "<html>not xml")


class MainTest(unittest.TestCase):
    def test_load_state_migrates_legacy_amazon_keys_and_save_handles_naive_dates(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "state.json"
            p.write_text(json.dumps({
                "seen": {
                    "amazon:amzn1.pg.item.123?ingress=amzn&ref_=SM_Foo": "2026-12-19T10:00:00",
                    "moddb:headline:h1": "2020-01-01T00:00:00+00:00",
                    "steam:old": "2020-01-01T00:00:00+00:00",
                }
            }), encoding="utf-8")
            state = bot_main.load_state(p)
            self.assertIn("amazon:amzn1.pg.item.123", state["seen"])
            self.assertNotIn("amazon:amzn1.pg.item.123?ingress=amzn&ref_=SM_Foo", state["seen"])
            bot_main.save_state(p, state)
            saved = json.loads(p.read_text(encoding="utf-8"))
            self.assertIn("amazon:amzn1.pg.item.123", saved["seen"])
            self.assertIn("moddb:headline:h1", saved["seen"])
            self.assertNotIn("steam:old", saved["seen"])

    def test_chunk_payload_splits_large_embed_batches(self):
        embeds = [{"title": f"Item {i}", "description": "x" * 1500} for i in range(6)]
        parts = bot_main._chunk_payload({"content": "<@&1> ping", "embeds": embeds}, max_embeds=10, max_chars=5500)
        self.assertEqual(len(parts), 2)
        self.assertEqual(len(parts[0]["embeds"]), 3)
        self.assertEqual(len(parts[1]["embeds"]), 3)
        self.assertIn("content", parts[0])
        self.assertNotIn("content", parts[1])

    def test_digest_catches_up_immediately_after_failures_before_scheduled_hour(self):
        from unittest import mock

        posted = []
        state = {"seen": {}, "failures": {"moddb": 5}}
        cfg = {"webhook": "https://discord.invalid/w", "role_id": "", "moddb_digest_hour_utc": 16}
        early_morning = datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)
        fake_mod = mock.Mock()
        fake_mod.build_digest.return_value = ({"embeds": [{"title": "ModDB"}]}, ["moddb:headline:1"])

        with mock.patch("importlib.import_module", return_value=fake_mod), \
             mock.patch.object(bot_main, "post_webhook", side_effect=lambda w, p: posted.append(p)):
            bot_main.run_digest("moddb", cfg, state, dry_run=False, now=early_morning)
            # Caught up immediately even at 01:00 UTC (< 16:00), cleared failures, stamped yesterday
            self.assertEqual(len(posted), 1)
            self.assertNotIn("moddb", state["failures"])
            self.assertEqual(state["moddb_last_digest"], "2026-12-19")
            # Next run 30 minutes later skips (still before 16:00, no failures)
            bot_main.run_digest("moddb", cfg, state, dry_run=False, now=datetime(2026, 12, 20, 1, 30, tzinfo=timezone.utc))
            self.assertEqual(len(posted), 1)
            # Scheduled 16:00 UTC run still fires later today
            bot_main.run_digest("moddb", cfg, state, dry_run=False, now=datetime(2026, 12, 20, 16, 0, tzinfo=timezone.utc))
            self.assertEqual(len(posted), 2)
            self.assertEqual(state["moddb_last_digest"], "2026-12-20")

    def test_announce_update_posts_embed_on_push(self):
        from unittest import mock

        posted = []
        with tempfile.TemporaryDirectory() as td:
            ev_path = Path(td) / "event.json"
            ev_path.write_text(json.dumps({
                "compare": "https://github.com/scrimitzu/FreeGameBot/compare/111...abc",
                "commits": [
                    {"id": "0000000", "message": "Update posted games"},
                    {"id": "abcdef1234567890", "message": "Fix itch.io and ModDB\n\n- Fixed itch.io parser\n- Switched ModDB to RSS"},
                ],
            }), encoding="utf-8")
            cfg = {
                "webhook": "https://discord.invalid/w",
                "github_event_name": "push",
                "github_event_path": str(ev_path),
            }
            with mock.patch.object(bot_main, "post_webhook", side_effect=lambda w, p: posted.append(p)):
                bot_main.announce_update(cfg, dry_run=False)
        self.assertEqual(len(posted), 1)
        e = posted[0]["embeds"][0]
        self.assertEqual(e["title"], "FreeGameBot updated — Changelog")
        self.assertEqual(e["url"], "https://github.com/scrimitzu/FreeGameBot/compare/111...abc")
        self.assertIn("**Fix itch.io and ModDB**", e["description"])
        self.assertIn("- Fixed itch.io parser", e["description"])
        self.assertIn("- Switched ModDB to RSS", e["description"])
        self.assertNotIn("Update posted games", e["description"])
        self.assertIn("abcdef1", e["footer"]["text"])

    def test_build_update_embed_drops_commit_trailers(self):
        embed = bot_main.build_update_embed([{"id": "1111111aaaa", "message": (
            "Fix ModDB feed (#2)\n\nConvert entities before parsing.\n\n"
            "Co-Authored-By: Claude <noreply@anthropic.com>\n"
            "Claude-Session: https://claude.ai/code/session_x\nSigned-off-by: A <a@b.c>")}])
        self.assertEqual(embed["description"], "**Fix ModDB feed (#2)**\n\nConvert entities before parsing.")

    def test_build_update_embed_multi_commit_changelog(self):
        embed = bot_main.build_update_embed([
            {"id": "1111111aaaa", "message": "Add thumbnails\n\n- Added cover art to itch.io"},
            {"id": "2222222bbbb", "message": "Improve changelog formatting"},
        ], "https://github.com/scrimitzu/FreeGameBot/compare/a...b")
        self.assertIn("• **Add thumbnails** (`1111111`)", embed["description"])
        self.assertIn("  - Added cover art to itch.io", embed["description"])
        self.assertIn("• **Improve changelog formatting** (`2222222`)", embed["description"])
        self.assertIn("2222222", embed["footer"]["text"])
