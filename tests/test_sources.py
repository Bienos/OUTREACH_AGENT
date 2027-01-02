"""Sources that wait, fail once or say no, lists of adverts that are long, and job lists that are empty. All companies are invented."""
import datetime as dt
import json
import unittest
from unittest import mock

import requests

from agents import readers, searcher, watcher

from .test_agents import DAY, FakeWeb, db, feed
from .test_watcher import SITE
from .test_watcher import Web as Site


class Waiting(unittest.TestCase):
    def setUp(self): self.d = db(); self.addCleanup(self.d.close); self.d.execute("update sources set active = 0 where id = 'own'"); self.d.commit()
    def read(self, answer):
        self.d.execute("update sources set next_at = '1970-01-01'"); self.d.commit(); web = answer if isinstance(answer, readers.Web) else FakeWeb({"https://paper.example/feed": answer})
        return searcher.run(self.d, web=web, today=DAY, workers=1, say=lambda *a, **k: None)
    def row(self):
        r = self.d.execute("select fails, last_state, active, next_at from sources where id = 'news'").fetchone(); return r["fails"], r["last_state"], r["active"], round((dt.datetime.fromisoformat(r["next_at"]) - dt.datetime.now()).total_seconds() / 3600)

    def test_one_hiccup_is_tried_again_soon_and_does_not_count(self):
        self.read(feed("x")); self.read(requests.ConnectTimeout("slow")); f, state, _, hours = self.row(); self.assertEqual((f, state.split()[0], hours), (0, "failed:", 2))
        self.read(requests.ConnectTimeout("slow")); f, _, _, hours = self.row(); self.assertEqual(f, 1); self.assertGreaterEqual(hours, 35)          # the second time it is no hiccup
        self.read(feed("x")); self.assertEqual(self.row()[:2], (0, "read"))

    def test_a_no_counts_at_once(self): self.read(readers.Refused("answered 403")); self.assertEqual(self.row()[0], 1)

    def test_a_source_that_was_never_asked_is_not_punished(self):
        web = readers.Web(); web.no["paper.example"] = 4
        with mock.patch.object(web.s, "request", side_effect=AssertionError("asked")): n = self.read(web)
        self.assertEqual(n, {"sources that wait for a busy site": 1}); self.assertEqual(self.row(), (0, "", 1, 2)); self.assertEqual(web.rules, {})          # nobody saw the rules, so nobody remembers a no

    def test_a_feed_follows_robots(self):
        web = FakeWeb({}); self.assertRaisesRegex(readers.Refused, "robots.txt", readers.rss, web, {"address": "https://closed.example/feed"})
        google = "https://news.google.com/rss/search?q=x"; web = mock.Mock(allowed=lambda u: False, get=lambda u: (feed("x").encode(), None)); self.assertEqual(len(readers.rss(web, {"address": google})), 1)          # Pat allowed this one by name
        self.assertRaises(readers.Refused, readers.rss, web, {"address": "https://news.google.com/rss/articles/x"})

    def test_a_retired_source_is_no_failure(self):
        self.d.execute("update sources set fails = 3 where id = 'news'"); searcher.retire(self.d, ["news"]); self.assertEqual(self.row()[:3], (0, "retired", 0)); self.assertEqual(searcher.line(self.d)["switched off after failures"], 0)
        for state, n in (("retired", 0), ("failed: HTTPError 404", 1), ("said no: answered 403", 1)): self.d.execute("update sources set fails = 1, last_state = ? where id = 'news'", (state,)); self.assertEqual(searcher.line(self.d)["switched off after failures"], n, state)          # an old one that we took out ourselves is none


class LongLists(unittest.TestCase):
    S = {"id": "jobs:A1", "reader": "smartrecruiters", "address": "Eastfield", "country": "United Kingdom", "kind": "Company jobs", "account_id": "A1", "find_count": 0}

    def web(self, n=230, broken=""):
        ads = [{"id": str(i), "name": "Software Engineer" if i % 100 == 99 else "Cook", "location": {"city": "London", "country": "gb"}, "releasedDate": "2026-12-20"} for i in range(n)]; opened = []
        def get(url, **k):
            if "offset=" in url: at = int(url.split("offset=")[1]); return json.dumps({"totalFound": n, "content": ads[at:at + 100]}).encode(), None
            opened.append(url.rsplit("/", 1)[1])
            if broken: raise broken
            return json.dumps({"jobAd": {"sections": {"companyDescription": {"text": "We are large."}, "jobDescription": {"text": "<p>You manage external suppliers and build our platform.</p>"}}}}).encode(), None
        return mock.Mock(get=get, opened=opened)

    def test_every_page_is_read_and_only_jobs_that_matter_are_opened_once(self):
        web = self.web(); items = searcher.READERS["smartrecruiters"](web, {**self.S, "have": {}}); self.assertEqual((len(items), web.opened), (230, ["99", "199"]))
        self.assertIn("Works with outside teams", [f["signal"] for f in searcher.look(self.S, items, {}, DAY)[0]]); self.assertNotIn("We are large", items[99]["body"])
        again = self.web(); items = searcher.READERS["smartrecruiters"](again, {**self.S, "have": {"99": {"body": "from before"}}}); self.assertEqual((again.opened, items[99]["body"]), (["199"], "from before"))

    def test_who_only_asks_if_the_list_works_opens_nothing(self): web = self.web(5); self.assertTrue(watcher.works(web, "smartrecruiters", "Eastfield")); self.assertEqual(web.opened, [])

    def test_a_no_to_one_advert_keeps_the_list(self): web = self.web(broken=readers.Refused("answered 429")); self.assertEqual(len(searcher.READERS["smartrecruiters"](web, {**self.S, "have": {}})), 230); self.assertEqual(len(web.opened), 1)

    def test_only_opened_adverts_are_kept(self):
        d = db(); self.addCleanup(d.close); d.execute("update sources set active = 0"); d.execute("insert into sources(id, name, reader, address, account_id, country) values ('jobs:A1', 'x', 'smartrecruiters', 'Eastfield', 'A1', 'United Kingdom')"); d.commit()
        searcher.run(d, web=self.web(), today=DAY, workers=1, say=lambda *a, **k: None); self.assertEqual({r[0] for r in d.execute("select item from adverts")}, {"99", "199"})

    def test_the_swedish_feed_goes_on_with_older_adverts(self):
        ads = [{"id": str(i), "headline": "Systemutvecklare Java", "publication_date": (dt.datetime(2026, 12, 28) - dt.timedelta(hours=i)).isoformat(), "employer": {"name": "Fjällbanken AB"}} for i in range(450)]; asked = []
        def get(url):
            q = dict(readers.up.parse_qsl(url.split("?")[1])); asked.append(q.get("published-before", "")); mine = [a for a in ads if a["publication_date"] <= q.get("published-before", "9")]; return json.dumps({"hits": mine[int(q["offset"]):][:100]}).encode(), None
        with mock.patch.dict(readers.LOOK["employers"], open_pages=2): items = readers.jobtech(mock.Mock(get=get), {"address": "field:x"})
        self.assertEqual(len({i["item"] for i in items}), 450); self.assertEqual(len(items), 450); self.assertEqual(len(set(asked)), 3)
        self.assertIn("Jobs open for a long time", [f["signal"] for f in searcher.employers([{**i, "published": "2026-10-01"} for i in items[:3]], DAY)])


class EmptyLists(unittest.TestCase):
    def setUp(self):
        self.d = db(); self.addCleanup(self.d.close); self.d.execute("delete from sources")
        self.d.execute("insert into accounts(id, name, website, country, sector, people) values ('N1', 'Eastfield Pay', 'eastfield.example', 'United Kingdom', 'Payments', 900)"); self.d.commit()
    def list_(self, reads, reader="workable", state="read"): self.d.execute("insert into sources(id, name, reader, address, account_id, read_count, last_at, last_state) values ('jobs:N1', 'x', ?, 'eastfield', 'N1', ?, '2026-12-28', ?)", (reader, reads, state)); self.d.commit()
    def now(self): return tuple(self.d.execute("select reader, address, last_state from sources where id = 'jobs:N1'").fetchone())

    def test_a_list_that_never_held_an_advert_makes_room_for_the_real_one(self):
        self.list_(0); n = watcher.run(self.d, DAY, Site(SITE)); self.assertEqual(n["empty job lists replaced"], 1); self.assertEqual(self.now(), ("greenhouse", "eastfield", ""))

    def test_a_list_with_adverts_or_one_that_was_not_read_stays(self):
        for reads, state in ((12, "read"), (0, "failed: Timeout"), (0, "")):
            self.d.execute("delete from sources"); self.d.execute("delete from watched"); self.list_(reads, state=state); watcher.run(self.d, DAY, Site(SITE)); self.assertEqual(self.now()[:2], ("workable", "eastfield"), state)

    def test_without_another_list_their_own_career_page_is_read(self):
        self.list_(0); self.d.execute("insert into places(account_id, kind, address, source_id) values ('N1', 'Job page', 'https://www.eastfield.example/careers', '')"); self.d.commit()
        self.assertEqual(watcher.follow(self.d)["career pages to follow"], 1); self.assertEqual(self.now(), ("careers", "https://www.eastfield.example/careers", "")); self.assertEqual(dict(watcher.follow(self.d)), {})


if __name__ == "__main__":
    unittest.main()
