"""Headlines that no word rule took, sorted by the AI, and news pages that hold no links. All companies are invented and the AI is a pretend one."""
import datetime as dt
import json
import unittest

import requests

from agents import articles, matcher, scout, searcher, sorter
from engine import score

from .test_agents import DAY, FakeWeb, db, feed

NOW = dt.datetime(2026, 12, 29, 12, tzinfo=dt.timezone.utc)


def says(*finds):
    """A pretend AI that always gives these answers and remembers what it was asked."""
    def ask(system, content, want, key, bill, tools=None): ask.asked.append(content); bill.usd += 0.001; return {"finds": [{"country": "", **f} for f in finds]}
    ask.asked = []; return ask


class Sorting(unittest.TestCase):
    def setUp(self): self.d = db(); self.addCleanup(self.d.close); self.add("Quillfeather opens up its warehouse data to all shops", "l1"); self.add("Ten tips for a better winter", "l2")
    def add(self, title, link, source="news", body=""): self.d.execute("insert into to_sort(link, source_id, title, body, published, at) values (?,?,?,?,'2026-12-28','2026-12-29 08:00:00')", (link, source, title, body)); self.d.commit()
    def go(self, ask, **k): return sorter.run(self.d, ask, "k", NOW, **k)
    def good(self, **k): return {"number": 0, "signal": "Data project", "company": "Quillfeather", "exact_words": "opens up its warehouse data to all shops", **k}

    def test_what_the_text_proves_becomes_a_find_and_a_signal(self):
        ask = says(self.good()); n = self.go(ask); self.assertEqual((n["sorted"], n["saved"], n["still waiting"]), (2, 1, 0)); self.assertIn("0. Quillfeather", ask.asked[0])
        self.assertEqual(self.go(ask), {"sorter": "nothing to sort"}); matcher.Matcher(self.d, DAY).run()
        self.assertEqual(tuple(self.d.execute("select a.name, s.signal, s.sure from signals s join accounts a on a.id = s.account_id").fetchone()), ("Quillfeather", "Data project", "likely"))

    def test_what_it_does_not_prove_is_thrown_away(self):
        n = self.go(says(self.good(company="Tarnhelm"), self.good(exact_words="builds a new data platform"), self.good(country="Other"), self.good(number=7))); self.assertEqual((n.get("saved", 0), n["company not in the text"], n["words not in the text"], n["outside Europe"]), (0, 1, 1, 1)); self.assertEqual(self.d.execute("select count(*) from finds").fetchone()[0], 0)

    def test_a_page_of_our_own_company_needs_no_name(self):
        self.d.execute("delete from to_sort"); self.add("We open a second development centre in Leeds", "l3", "own"); ask = says(self.good(signal="New site or team", company="", exact_words="open a second development centre")); self.go(ask); self.assertIn("[from the website of Northmoor Bank plc]", ask.asked[0]); matcher.Matcher(self.d, DAY).run()
        self.assertEqual(self.d.execute("select account_id from signals").fetchone()[0], "A1")

    def test_money_has_an_end_and_no_answer_keeps_its_place(self):
        def down(*a, **k): raise requests.ConnectionError()
        def cut(*a, **k): raise ValueError("stopped: max_tokens")
        self.assertEqual(self.go(down)["still waiting"], 2); self.go(cut); self.assertEqual(self.go(cut)["still waiting"], 0)
        self.add("Another headline about a company", "l4"); self.d.execute("insert into runs(agent, started, numbers) values ('sorter', '2026-12-02 08:00:00', ?)", (json.dumps({"usd": sorter.CFG["month_usd"]}),)); ask = says(); self.assertIn("rests", self.go(ask)["sorter"]); self.assertEqual(ask.asked, [])

    def test_every_reason_is_strong_enough_to_count(self):
        for k in sorter.CFG["signals"]: self.assertGreaterEqual(score.kind({"short": k})[1], score.CFG["min_reason_points"], k)


class Collecting(unittest.TestCase):
    S = {"id": "x", "name": "Paper", "reader": "rss", "kind": "Trade press", "address": "https://paper.example/feed", "country": "", "account_id": None}
    def item(self, n, title, day="2026-12-27"): return {"item": str(n), "title": title, "body": "", "link": f"https://paper.example/{n}", "published": day}

    def test_only_fresh_news_that_no_rule_took(self):
        items = [self.item(1, "Quillfeather opens up its warehouse data"), self.item(2, "Quillfeather opens up its stores data", "2026-11-01"), self.item(3, "Too short"), self.item(4, "Quillfeather buys a bakery in Leeds"), self.item(5, "Quillfeather shows a seen headline"), self.item(6, "Quillfeather without any date here", "")]
        got = searcher.to_sort(self.S, items, [{"link": items[3]["link"]}], ["1", "2", "3", "4", "6"], {"5": DAY}, DAY); self.assertEqual([i["item"] for i in got], ["1"])
        own = {**self.S, "account_id": "A1"}; self.assertEqual([i["item"] for i in searcher.to_sort(own, items, [], ["1", "6"], {"5": DAY}, DAY)], ["1", "6"]); self.assertEqual([i["item"] for i in searcher.to_sort(own, items, [], ["1", "6"], {}, DAY)], ["1"])          # the first visit is only the starting point
        for k in ({"kind": "Tenders"}, {"reader": "teamtailor"}, {"name": sorter.CFG["skip"][0]}): self.assertEqual(searcher.to_sort({**self.S, **k}, items, [], ["1"], {}, DAY), [])

    def test_the_searcher_puts_them_aside_once(self):
        d = db(); self.addCleanup(d.close); d.execute("update sources set active = 0 where id = 'own'"); d.commit()
        for _ in range(2): d.execute("update sources set next_at = '1970-01-01'"); d.commit(); searcher.run(d, web=FakeWeb({"https://paper.example/feed": feed("Quillfeather opens up its warehouse data")}), today=DAY, workers=1, say=lambda *a, **k: None)
        self.assertEqual([r[0] for r in d.execute("select title from to_sort")], ["Quillfeather opens up its warehouse data"])


class Site(FakeWeb):
    """Remembers what was asked, and answers like a real site."""
    def __init__(self, pages): super().__init__(pages); self.asked = []
    def get(self, url, **k): self.asked.append(url); data, _ = super().get(url, **k); return data, type("R", (), {"url": url, "encoding": "utf8"})()


class Articles(unittest.TestCase):
    """A news page built by a script: the page has no links, but the site has a list for search engines."""
    B, CFG = "https://www.nm.example", searcher.CFG["articles"]
    def web(self, rows, pages=None): return Site({f"{self.B}/robots.txt": "", f"{self.B}/sitemap.xml": "".join(f"<url><loc>{self.B}{u}</loc><lastmod>{d}</lastmod></url>" for u, d in rows), **{self.B + u: x for u, x in (pages or {}).items()}})
    def page(self, title, day): return f'<meta property="og:title" content="{title}"><script>{{"datePublished": "{day}"}}</script><p>{"Northmoor grows in the north of the country and hires people. " * 2}</p>'

    def test_the_date_comes_from_the_article(self):
        rows = [("/news/we-open-a-new-office", "2026-12-27"), ("/news/2018/an-old-story-of-the-bank", "2026-12-27"), ("/news/we-moved-the-whole-site", "2026-12-26"), ("/products/a-very-long-product-name", "2026-12-27"), ("/news/from-long-ago-in-spring", "2026-03-01")]
        web = self.web(rows, {"/news/we-open-a-new-office": self.page("We open a new office", "2026-12-20"), "/news/we-moved-the-whole-site": self.page("We moved", "")}); got = articles.read(web, self.B + "/news", {}, DAY, self.CFG)
        self.assertEqual([(i["title"], i["published"]) for i in got], [("We open a new office", "2026-12-20"), ("", "")])                  # without a date of its own it has no title, so nobody takes it for news
        again = self.web(rows, {}); self.assertEqual(articles.read(again, self.B + "/news", {i["item"]: i for i in got}, DAY, self.CFG), got); self.assertFalse([u for u in again.asked if "/news/" in u])

    def test_a_site_that_was_built_again_says_nothing(self):
        rows = [(f"/news/story-number-{i}-of-many", "2026-12-28") for i in range(self.CFG["most_fresh"] + 1)] + [("/news/2026/12/22/we-open-a-new-office", "2026-12-28")]
        self.assertEqual(articles.fresh([(self.B + u, d) for u, d in rows], DAY, self.CFG), [self.B + "/news/2026/12/22/we-open-a-new-office"])

    def test_a_page_with_links_is_read_as_before(self):
        web = Site({f"{self.B}/news": f'<a href="{self.B}/news/a">We open a new office in the north of Leeds</a>'}); got = searcher.READERS["page"](web, {"address": f"{self.B}/news", "have": {}}); self.assertEqual(len(got), 1); self.assertFalse([u for u in web.asked if "sitemap" in u])


class Takeover(unittest.TestCase):
    def test_a_new_chief_is_no_takeover(self): self.assertEqual([s for s, _ in searcher.news("Ida Moe wird CEO von Tarnhelm Online", "Sie übernimmt das Amt im Handel.")], []); self.assertEqual(searcher.news("Tarnhelm übernimmt Fintech Quillfeather", "")[0][0], "Takeover planned")
