"""A company that fits gets its own pages on the source list. All websites here are invented."""
import csv
import io
import json
import types
import unittest
from unittest import mock

import requests

from agents import matcher, readers, searcher, sheet, store, watcher
from engine import facts, text

from .test_agents import DAY, db
from .test_sheet import Book

HOME = "https://www.eastfield.example/"
FEED = "<rss><channel><item><title>Eastfield Pay opens an office in Malmö</title><link>https://eastfield.example/n/1</link></item></channel></rss>"
BOARD = json.dumps({"jobs": [{"id": 1, "title": "Backend Engineer", "content": "At Eastfield Pay you will help us replace our legacy platform.", "absolute_url": "https://boards.greenhouse.io/eastfield/jobs/1", "first_published": "2026-12-20", "location": {"name": "London"}}]})
API = "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true"
PAGE = """<html><head><link rel="alternate" type="application/rss+xml" title="Comments" href="/comments/feed"><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head><body>
<a href="/en/careers">Careers</a><a href="/news">Newsroom</a><a href="https://www.linkedin.com/company/eastfield-pay?trk=x">Follow us</a><a href="https://www.linkedin.com/shareArticle?u=1">Share</a>
<a href="https://x.com/intent/post">Post</a><a href="https://twitter.com/eastfieldpay">X</a><a href="mailto:a@eastfield.example">Mail</a></body></html>"""
CAREERS = '<a href="https://boards.greenhouse.io/eastfield">See all open jobs</a>'


class Web:
    def __init__(self, pages): self.pages, self.asked = pages, []
    def allowed(self, url): return "closed" not in url
    def get(self, url, **k):
        self.asked.append(url)
        if url not in self.pages: raise requests.ConnectionError("not there")
        return self.pages[url].encode(), types.SimpleNamespace(encoding="utf8", url=url, headers={})


SITE = {HOME: PAGE, "https://www.eastfield.example/feed.xml": FEED, "https://www.eastfield.example/news": "<p>News</p>", "https://www.eastfield.example/en/careers": CAREERS, API.format("eastfield"): BOARD}
FIRM = {"id": "N1", "name": "Eastfield Pay", "website": "eastfield.example", "country": "United Kingdom"}


class Looking(unittest.TestCase):
    def kinds(self, pages, firm=FIRM):
        self.web = Web(pages); state, found = watcher.look(self.web, firm); return state, {p["kind"]: (p["address"], p.get("reader")) for p in found}

    def test_the_job_list_the_feed_and_the_profiles_are_found(self):
        self.assertEqual(self.kinds(SITE), ("read", {"LinkedIn": ("https://www.linkedin.com/company/eastfield-pay", None), "X": ("https://twitter.com/eastfieldpay", None), "News page": ("https://www.eastfield.example/news", None),
                                                     "News feed": ("https://www.eastfield.example/feed.xml", "rss"), "Job page": ("https://www.eastfield.example/en/careers", None), "Job list": ("eastfield", "greenhouse")}))
        self.assertFalse([u for u in self.web.asked if "linkedin" in u or "twitter" in u])                  # profiles are never opened

    def test_a_news_feed_has_to_be_the_companys_own(self):
        at = lambda *feeds: self.kinds({**SITE, HOME: "".join(f'<link rel="alternate" type="application/rss+xml" href="{f}">' for f in feeds), **{f: FEED for f in feeds}})[1].get("News feed", ("",))[0]
        counter, rented = "https://trk.counter.example/2894/act/77", "https://news.cision.com/eastfield/rss"
        self.assertEqual((at(counter), at(rented), at("https://blog.eastfield.example/rss"), at("https://noteastfield.example/rss")), ("", rented, "https://blog.eastfield.example/rss", ""))
        self.assertEqual(at(counter, "https://www.eastfield.example/feed.xml"), "https://www.eastfield.example/feed.xml")      # the right one can stand behind it

    def test_without_a_link_the_open_job_systems_are_asked_for_the_name(self):
        plain = {**SITE, "https://www.eastfield.example/en/careers": "<p>Write to us.</p>"}
        self.assertEqual(self.kinds(plain)[1]["Job list"], ("eastfield", "greenhouse"))
        other = BOARD.replace("Eastfield Pay", "Eastfield Dental")
        self.assertNotIn("Job list", self.kinds({**plain, API.format("eastfield"): other})[1])               # another company with that name
        abroad = BOARD.replace("London", "Austin, Texas")
        self.assertNotIn("Job list", self.kinds({**plain, API.format("eastfield"): abroad})[1])
        self.assertIn("Job list", self.kinds({**plain, API.format("eastfield"): other.replace("boards.greenhouse.io/eastfield/jobs", "www.eastfield.example/jobs")})[1])      # the adverts lead to the website of ours

    def test_a_name_of_one_word_needs_more(self):
        a = lambda t: {"title": t, "body": "", "link": "", "place": "London"}
        self.assertFalse(watcher.proven([a("Tide engineer"), a("Nurse"), a("Cook")], "Tide", "tide.example")); self.assertTrue(watcher.proven([a("Tide engineer"), a("Work at Tide")], "Tide", "tide.example"))
        self.assertFalse(watcher.proven([{**a("Cook"), "body": "see neweastfield.example"}], "Eastfield", "eastfield.example"))

    def test_a_job_system_without_an_open_list_is_only_a_link(self):
        got = self.kinds({**SITE, API.format("eastfield"): "", "https://www.eastfield.example/en/careers": '<a href="https://eastfield.wd3.myworkdayjobs.com/Jobs">Jobs</a>'})[1]
        self.assertEqual(got["Job system"], ("https://eastfield.wd3.myworkdayjobs.com/Jobs", None)); self.assertNotIn("Job list", got)

    def test_a_no_is_respected_and_few_pages_are_opened(self):
        web = Web({}); web.allowed = lambda url: False
        self.assertEqual((watcher.look(web, FIRM), web.asked), (("said no", []), []))
        self.assertEqual(self.kinds({})[0], "no answer")
        many = PAGE + "".join(f'<a href="/jobs/{i}">Jobs</a>' for i in range(50)); self.kinds({**SITE, HOME: many, API.format("eastfield"): ""})
        self.assertLessEqual(len([u for u in self.web.asked if "eastfield.example" in u]), watcher.CFG["pages"] + 1)      # the feed is read once more to see that it works


class Watching(unittest.TestCase):
    def setUp(self):
        self.d = db()
        self.d.execute("insert into accounts(id, name, country, sector, people, website, origin) values ('N1', 'Eastfield Pay', 'United Kingdom', '', null, 'eastfield.example', 'found by the Searcher')")
        self.d.execute("update accounts set website = 'northmoor.example' where id = 'A1'"); self.d.execute("insert into signals(account_id, signal, title, source_id, fits, points) values ('N1', 'Takeover done', 'x', 'news', 'unknown', 20)"); self.d.commit()

    def sources(self): return {r["id"]: (r["reader"], r["address"], r["active"], r["kind"], r["account_id"]) for r in self.d.execute("select * from sources where id like 'jobs:%' or id like 'news:%'")}

    def test_new_companies_come_first_and_only_those_that_may_fit(self):
        self.d.execute("insert into accounts(id, name, country, sector, people, website) values ('A8', 'Tiny Ltd', 'United Kingdom', 'Banking', 40, 'tiny.example'), ('A9', 'Far Bank', 'Japan', 'Banking', 90000, 'far.example')")
        self.assertEqual([r["id"] for r in watcher.pick(self.d, DAY)], ["N1", "A1"])
        self.d.execute("update accounts set website = 'tide.example' where id = 'A3'"); self.d.execute("insert into outreach(account_id, state, score, line) values ('A3', 'Ready', 70, '{}')"); self.assertEqual([r["id"] for r in watcher.pick(self.d, DAY)], ["N1", "A3", "A1"]); self.d.execute("update accounts set website = '' where id = 'A3'")      # the best score comes next
        self.d.execute("update signals set signal = 'Open tender'"); self.assertEqual([r["id"] for r in watcher.pick(self.d, DAY)], ["A1"])                # a buyer of tenders that we know nothing about

    def test_a_company_in_europe_is_looked_at_before_it_has_a_signal(self):
        add = lambda i, land, sector, people: self.d.execute("insert into accounts(id, name, country, sector, people, website) values (?, ?, ?, ?, ?, ?)", (i, i, land, sector, people, f"{i.lower()}.example"))
        add("L1", "France", "Banking", 400); add("L2", "Sweden", "Retail & Consumer", 300); add("B1", "Germany", "Banking", 9000); add("C1", "Germany", "Retail & Consumer", 9000); add("X1", "Japan", "Banking", 9000); add("X2", "Germany", "Banking", 20); self.d.commit()
        got = [r["id"] for r in watcher.pick(self.d, DAY)]; self.assertEqual((got[0], [i for i in got if i[0] in "BCLX"]), ("N1", ["B1", "C1", "L1", "L2"]))          # our main group first, and nobody outside Europe or too small

    def test_what_is_found_is_read_by_the_searcher_from_then_on(self):
        n = watcher.run(self.d, DAY, Web(SITE)); self.assertEqual((n["companies"], n["job lists"], n["news feeds"], n["no answer"]), (2, 1, 1, 1))
        self.assertEqual(self.sources(), {"jobs:N1": ("greenhouse", "eastfield", 1, "Company jobs", "N1"), "news:N1": ("rss", "https://www.eastfield.example/feed.xml", 1, "Company news", "N1")})
        searcher.run(self.d, readers=["greenhouse"], web=Web(SITE), today=DAY, workers=1, say=lambda *a, **k: None); matcher.Matcher(self.d, DAY).run()
        self.assertIn(("N1", "Replacing an old system", "certain"), [tuple(r) for r in self.d.execute("select account_id, signal, sure from signals")])
        self.assertEqual(watcher.run(self.d, DAY, Web(SITE))["companies"], 0)                                       # nobody is asked twice in a while

    def test_what_works_stays_and_one_list_is_not_read_for_two_companies(self):
        self.d.execute("insert into sources(id, name, reader, address, account_id) values ('news:N1', 'x', 'page', 'https://old.example', 'N1'), ('jobs:A2', 'y', 'greenhouse', 'eastfield', 'A2')"); self.d.commit()
        watcher.run(self.d, DAY, Web(SITE)); s = self.sources(); self.assertEqual(s["news:N1"][:2], ("page", "https://old.example")); self.assertNotIn("jobs:N1", s)
        self.d.execute("update sources set active = 0 where id in ('news:N1', 'jobs:A2')"); self.d.execute("delete from watched"); self.d.commit()
        self.assertEqual(watcher.run(self.d, DAY, Web(SITE))["sources that work again"], 1); self.assertEqual(self.sources()["news:N1"][:3], ("rss", "https://www.eastfield.example/feed.xml", 1))

    def test_a_news_page_that_never_worked_is_looked_for_again(self):
        put = lambda state, fails, count=0: (self.d.execute("delete from watched"), self.d.execute("delete from sources where id like 'news:%' or id like 'jobs:%'"), self.d.execute("insert into sources(id, name, reader, address, account_id, last_state, fails, read_count) values ('jobs:N1', 'j', 'greenhouse', 'x', 'N1', 'read', 0, 5), ('news:N1', 'x', 'page', 'https://news.eastfield.example', 'N1', ?, ?, ?)", (state, fails, count)), self.d.commit())
        new = ("rss", "https://www.eastfield.example/feed.xml")
        for state, fails in (("failed: ConnectTimeout", 1), ("read", 0)):
            put(state, fails); n = watcher.run(self.d, DAY, Web(SITE)); self.assertEqual((n["dead news pages replaced"], self.sources()["news:N1"][:2], self.sources()["jobs:N1"][1]), (1, new, "x"))
        for state, fails, count in (("said no: answered 403", 2, 0), ("failed: ConnectTimeout", 0, 0), ("failed: ConnectTimeout", 3, 40), ("read", 0, 9)):          # a no is a no, once is a hiccup, and what worked before may come back
            put(state, fails, count); self.assertNotIn("N1", [r["id"] for r in watcher.pick(self.d, DAY)], state); watcher.run(self.d, DAY, Web(SITE)); self.assertEqual(self.sources()["news:N1"][1], "https://news.eastfield.example")

    def test_what_a_person_switched_off_stays_off(self):
        self.d.execute("insert into sources(id, name, reader, address, account_id, active, last_state) values ('news:N1', 'x', 'page', 'https://old.example', 'N1', 0, ?)", (watcher.BY_HAND,)); self.d.commit()
        watcher.run(self.d, DAY, Web(SITE)); self.assertEqual(self.sources()["news:N1"][:3], ("page", "https://old.example", 0))

    def test_a_company_that_does_not_fit_is_taken_off_again(self):
        watcher.run(self.d, DAY, Web(SITE)); self.d.execute("update accounts set people = 20, sector = 'Payments' where id = 'N1'"); self.d.commit()
        self.assertEqual(watcher.run(self.d, DAY, Web(SITE))["do not fit any more"], 2); self.assertEqual({v[2] for v in self.sources().values()}, {0}); self.assertEqual(self.d.execute("select active from sources where id = 'own'").fetchone()[0], 1)

    def test_one_strange_website_does_not_stop_the_others(self):
        with mock.patch.object(watcher, "look", side_effect=RuntimeError("odd")): self.assertEqual(watcher.run(self.d, DAY, Web({}))["no answer"], 2)

    def test_the_file_and_the_tab_in_the_sheet_hold_every_page_once(self):
        watcher.run(self.d, DAY, Web(SITE)); self.d.execute("update accounts set name = '=1+1' where id = 'A1'"); self.d.commit()
        rows = list(csv.DictReader(io.StringIO(watcher.file(self.d).lstrip("\ufeff"))))
        self.assertEqual({r["Address"]: r["Read by the engine"] for r in rows if r["Account ID"] == "N1"}, {"https://boards.greenhouse.io/eastfield": "Yes", "https://www.eastfield.example/feed.xml": "Yes", "https://www.eastfield.example/news": "No, only the link", "https://www.eastfield.example/en/careers": "No, only the link", "https://www.linkedin.com/company/eastfield-pay": "No, only the link", "https://twitter.com/eastfieldpay": "No, only the link"})
        self.assertIn("'=1+1", [r["Company"] for r in rows])                                              # never a formula

        class Bigger(Book):
            def new_tab(self, name): self.t[name] = []; self.rows[name] = 5
            def put(self, area, rows):
                tab, at = area.split("'")[1], int(area.split("!A")[1].split(":")[0])
                assert tab == "SOURCES" and at == len(self.t[tab]) + 1, area; self.t[tab] += [list(r) for r in rows]
        b = Bigger(); self.assertEqual(sheet.sources(self.d, b, {}), {"added": 7, "left for the next run": 0})
        self.assertEqual((b.t["SOURCES"][0], len(b.t["SOURCES"])), (sheet.CFG["sources"]["columns"], 8)); self.assertEqual(sheet.sources(self.d, b, {}), {"sources": "nothing new"})
        del b.t["SOURCES"][3]; self.assertEqual(sheet.sources(self.d, b, {}), {"sources": "nothing new"})             # what a person took out does not come back
        self.d.execute("delete from sheet_rows"); self.assertEqual(sheet.sources(self.d, b, {})["added"], 1)           # the sheet counts, not only our memory
        b.t["SOURCES"][0][1] = "Mine"; self.d.execute("delete from sheet_rows"); self.assertIn("other columns", sheet.sources(self.d, b, {})["stopped"])
        self.assertEqual(sheet.sources(self.d, None, {}), {"sources": "off"})


class SwedishFeed(unittest.TestCase):
    S = {"id": "jobtech-all", "reader": "jobtech", "address": "field:x", "country": "Sweden", "kind": "Job adverts", "account_id": None}

    def ad(self, n, boss, body="Vi bygger betalningar.", site=""): return {"id": f"{boss}{n}", "headline": "Systemutvecklare Java", "description": {"text": body}, "webpage_url": f"https://ads.example/{n}", "publication_date": "2026-12-20T10:00:00", "employer": {"name": boss, "url": site}}

    def test_every_employer_gives_the_signals_of_a_job_page(self):
        ads = [self.ad(n, "Fjällbanken AB", "Vi är 1 200 medarbetare i Sverige.", "https://jobs.fjallbanken.example/open") for n in range(3)] + [self.ad(n, "Fjord Bemanning AB") for n in range(4)] + [self.ad(n, "Vägverket") for n in range(4)] + [self.ad(n, "Alder AB", "Du blir konsult och jobbar hos vår kund i Lund.") for n in range(4)] + [self.ad(1, "Ensam AB")]
        web = mock.Mock(get=lambda url: (json.dumps({"hits": ads[:100]}).encode(), None)); items = readers.jobtech(web, self.S); self.assertEqual(len(items), len(ads))
        found, seen = searcher.look(self.S, items, set(), DAY); self.assertEqual([(f["company"], f["signal"], f["country"]) for f in found], [("Fjällbanken AB", "Several open jobs", "Sweden")]); self.assertEqual(len(seen), len(ads))
        got = facts.read(found[0]["body"]); self.assertEqual((got["people"][0], got["website"][0]), (1200, "fjallbanken.example"))

    def test_it_reads_on_until_there_is_no_more(self):
        pages = [[self.ad(n, "A") for n in range(100)], [self.ad(1, "B")]]; web = mock.Mock(); web.get.side_effect = [(json.dumps({"hits": p}).encode(), None) for p in pages]
        self.assertEqual((len(readers.jobtech(web, self.S)), web.get.call_count), (101, 2))

    def test_the_address_of_a_job_system_is_not_the_website_of_the_company(self):
        self.assertEqual([text.employer_site(x) for x in ("https://careers.nord.example/x", "jobsemea.nord.example", "www.nord.example", "https://nord.varbi.com", "https://nord.teamtailor.com/jobs", "", "nonsense")], ["nord.example"] * 3 + [""] * 4)


if __name__ == "__main__":
    unittest.main()
