import datetime as dt
import types
import unittest

import requests

from agents import checker, closer, readers, searcher

from .test_agents import DAY, FakeWeb, db, feed, go


class Web:
    def __init__(self, pages): self.pages, self.asked = pages, []
    def allowed(self, url): return "closed" not in url
    def get(self, url):
        self.asked.append(url)
        x = self.pages.get(url, "")
        if isinstance(x, Exception): raise x
        return x.encode(), types.SimpleNamespace(headers={"Content-Type": "text/html"}, encoding="utf8")


def gone(code):
    return requests.HTTPError("no", response=types.SimpleNamespace(status_code=code))


class Checking(unittest.TestCase):
    def add(self, d, link, account="A1", day="2026-12-20"):
        return d.execute("insert into signals(account_id, signal, title, link, published) values (?, 'Open tender', 'x', ?, ?) returning id", (account, link, day)).fetchone()[0]

    def test_what_the_page_says_is_written_down_and_nothing_is_opened_twice(self):
        d = db(); u = "https://paper.example/"
        want = {self.add(d, u + "a"): "named", self.add(d, u + "b"): "not named", self.add(d, u + "c"): "gone", self.add(d, "https://closed.example/d"): "said no", self.add(d, u + "e"): "no answer", self.add(d, u + "f"): "said no"}
        self.add(d, "no link here")
        web = Web({u + "a": "<p>Today Northmoor Bank buys a new system</p>", u + "b": "<p>Another bank</p>", u + "c": gone(404), u + "e": gone(500), u + "f": readers.Refused("answered 403")})
        self.assertEqual(checker.run(d, web=web, today=DAY)["links opened"], 6)
        got = {r["signal_id"]: r for r in d.execute("select * from checks")}
        self.assertEqual({k: r["state"] for k, r in got.items()}, want)
        self.assertIn("Northmoor Bank buys", next(r["words"] for r in got.values() if r["state"] == "named"))
        self.assertEqual(checker.run(d, web=web, today=DAY), {"checker": "nothing left to check"})

    def test_a_page_that_did_not_answer_is_tried_again_after_a_week(self):
        d = db(); self.add(d, "https://paper.example/e"); web = Web({"https://paper.example/e": gone(500)})
        checker.run(d, web=web, today=DAY); d.execute("update checks set at = '2020-01-01 00:00:00'")
        checker.run(d, web=web, today=DAY)
        self.assertEqual(d.execute("select tries from checks").fetchone()[0], 2)

    def test_newest_first_and_a_few_per_site(self):
        d = db()
        for n in range(30): self.add(d, f"https://paper.example/{n}", day="2026-10-01")
        new = self.add(d, "https://other.example/1")
        t = checker.todo(d, DAY, 100)
        self.assertEqual((t[0]["id"], len(t)), (new, checker.C["per_site"] + 1))
        self.assertEqual(len(checker.todo(d, DAY, 3)), 3)

    def test_a_name_is_not_an_everyday_word(self):
        see = lambda name, text: any(p.search(text) for p in checker.spelled(name))
        self.assertFalse(see("Tide", "the tide turns")); self.assertTrue(see("Tide", "Today Tide said"))
        self.assertTrue(see("Northmoor Bank plc", "NORTHMOOR BANK said")); self.assertFalse(see("Northmoor Bank plc", "Northmoor said"))
        self.assertTrue(see("NMB (Northmoor Bank)", "at Northmoor Bank")); self.assertFalse(see("", "anything"))


    def test_companies_that_wait_for_their_link_come_first(self):
        d = db(); strong = self.add(d, "https://paper.example/1"); weak = self.add(d, "https://other.example/2", "A2", "2026-10-01")
        d.execute("insert into outreach(account_id, state, score, line) values ('A2', 'One step missing', 1, ?)", ('{"state_why": "Open the link and check the fact.", "signal_id": "%d"}' % weak,))
        self.assertEqual([r["id"] for r in checker.todo(d, DAY, 9)], [weak, strong]); self.assertEqual(checker.stuck(d), {"not opened yet": 1})
        for state, note, again in (("said no", "", 0), ("gone", "", 0), ("not named", "", 1), ("not named", checker.LOOKED, 0), ("no answer", "", 1)):
            d.execute("delete from checks"); d.executemany("insert into checks(signal_id, state, note, at) values (?,?,?, datetime('now', '-2000 minutes'))", [(weak, state, note), (strong, state, note)])
            self.assertEqual([r["id"] for r in checker.todo(d, DAY, 9)], [weak] * again, state)              # only the one that a company waits for

    def test_a_second_source_is_opened_once_when_the_first_link_proved_nothing(self):
        d = db(); i = self.add(d, "https://closed.example/1"); name = d.execute("select name from accounts where id = 'A1'").fetchone()[0]
        d.execute("insert into outreach(account_id, state, score, line) values ('A1', 'One step missing', 1, ?)", ('{"state_why": "Open the link and check the fact.", "signal_id": "%d"}' % i,))
        for link in ("https://a.example/x", "https://b.example/y"): d.execute("insert into proofs(signal_id, link) values (?,?)", (i, link))
        web = Web({"https://a.example/x": "<p>Somebody else.</p>", "https://b.example/y": f"<p>{name} buys software.</p>"}); seen = lambda: d.execute("select state from checks").fetchone()[0]
        checker.run(d, web=web, today=DAY); self.assertEqual((web.asked, seen()), ([], "said no"))
        checker.run(d, web=web, today=DAY); self.assertEqual((web.asked, seen()), (["https://a.example/x"], "said no"))
        checker.run(d, web=web, today=DAY); self.assertEqual((web.asked[1:], seen()), (["https://b.example/y"], "named"))
        self.assertEqual(checker.todo(d, DAY, 9), [])

    def test_a_name_in_the_description_or_the_data_counts(self):
        u = "https://jobs.example/1"; see = lambda page: checker.look(Web({u: page}), u, ["Northmoor Bank plc"])
        self.assertEqual(see('<meta content="Jobs at Northmoor Bank" property="og:title"><p>Engineer</p>')[0], "named")
        self.assertEqual(see('<script type="application/ld+json">{"hiringOrganization": {"name": "Northmoor Bank"}}</script>')[0], "named")
        self.assertEqual(see('<script>var x = "Northmoor Bank"</script><meta name="keywords" content="Northmoor Bank">')[0], "not named")

    def test_their_own_website_counts_only_with_the_fact(self):
        u, fact = "https://careers.northmoor.example/1", "Five backend engineers for the payments platform"
        see = lambda page, site="northmoor.example": checker.look(Web({u: page}), u, ["Northmoor Bank plc"], site, fact)[0]
        self.assertEqual(see("<p>Backend engineers for our payments platform</p>"), "named")
        self.assertEqual(see("<p>This job is closed. See other jobs.</p>"), "not named"); self.assertEqual(see("<p>Backend engineers for our payments platform</p>", "moor.example"), "not named"); self.assertEqual(see("<p>Backend engineers, payments platform</p>", ""), "not named")

    def test_an_address_that_leads_somewhere_else_is_not_their_website(self):
        class Moved(Web):
            def get(self, url): data, r = super().get(url); r.url = "https://buyer.example/"; return data, r
        u = "https://northmoor.example/1"
        self.assertEqual(checker.look(Moved({u: "<p>Backend engineers payments platform</p>"}), u, ["Northmoor Bank"], "northmoor.example", "Backend engineers payments platform")[0], "not named")


class Headlines(unittest.TestCase):
    """A name in a headline can belong to another company."""
    U = "https://paper.example/1"
    def setUp(self):
        self.d = db(); self.d.execute("update accounts set website = 'https://www.northmoor.example' where id = 'A1'")
        self.i = self.d.execute("insert into signals(account_id, signal, title, link, published, source_id, sure, how) values ('A1', 'Replacing an old system', 'x', ?, '2026-12-20', 'news', 'likely', 'Name in the headline') returning id", (self.U,)).fetchone()[0]
        self.d.execute("insert into people(id, account_id, first, last, title, country, linkedin) values ('C1', 'A1', 'Anna', 'Reed', 'Chief Technology Officer', 'United Kingdom', 'https://www.linkedin.com/in/c1')")
        self.d.execute("insert into company_checks values ('A1', ?)", (DAY.isoformat(),)); closer.run(self.d, DAY)
    def state(self): closer.run(self.d, DAY); return self.d.execute("select state from outreach").fetchone()[0]
    def see(self, page): self.d.execute("delete from checks"); checker.run(self.d, web=Web({self.U: page}), today=DAY); return self.d.execute("select state, note from checks").fetchone()

    def test_only_the_full_name_with_a_link_to_their_website_clears_it(self):
        self.assertEqual(self.state(), "One step missing"); self.assertEqual(checker.stuck(self.d), {"not opened yet, found in a headline": 1})
        for page in ("<p>Northmoor Bank buys</p>", '<p>Northmoor Bank buys</p><a href="https://other.example">x</a>', '<p>Northmoor buys</p><a href="https://northmoor.example">x</a>', '<p>Northmoor Bank</p><a href="https://notnorthmoor.example">x</a>', '<meta property="og:title" content="Northmoor Bank"><a href="https://northmoor.example">x</a>'):
            self.assertEqual(self.see(page)["state"], "not named", page); self.assertEqual(self.state(), "One step missing")
        self.assertEqual(self.see('<p>Northmoor Bank buys</p><a class="b" href="https://www.northmoor.example/news">x</a>')["state"], "named"); self.assertEqual(self.state(), "Ready")

    def test_without_a_known_website_or_with_two_companies_a_person_decides(self):
        good = '<p>Northmoor Bank</p><a href="https://northmoor.example">x</a>'
        self.d.execute("update signals set how = 'Two companies in the headline, the first one taken', sure = 'check'"); self.assertIsNone(self.see(good)); self.assertEqual(checker.stuck(self.d), {"two companies in the headline": 1})
        self.d.execute("update signals set how = 'Name in the headline'"); self.d.execute("update accounts set website = ''"); self.assertEqual(self.see(good)["state"], "not named")

    def test_a_headline_nobody_waits_for_is_not_opened(self):
        self.d.execute("delete from outreach"); self.assertEqual(checker.todo(self.d, DAY, 9), [])


class Batches(unittest.TestCase):
    def test_a_shy_site_takes_no_place_in_the_batch(self):
        d = db(); d.executemany("insert into sources(id, name, reader, address, next_at) values (?,?,?,?,?)", [(f"g{n}", "g", "rss", f"https://news.google.com/rss?q={n}", "1960-01-01") for n in range(200)])
        got = [s["id"] for s in searcher.due(d, "2026-12-29", 50)]
        self.assertTrue({"news", "own"} <= set(got))
        self.assertEqual(len(got), searcher.CFG["per_run"]["news.google.com"] + 2)
        self.assertEqual(len(searcher.due(d, "2026-12-29", 10)), 10)

    def test_a_company_page_that_never_gave_a_signal_is_read_less_often(self):
        hours = lambda d, i: round((dt.datetime.fromisoformat(d.execute("select next_at from sources where id = ?", (i,)).fetchone()[0]) - dt.datetime.now()).total_seconds() / 3600)
        d = db(); go(d)
        self.assertAlmostEqual(hours(d, "own"), searcher.CFG["batch"]["quiet_hours"], delta=12); self.assertAlmostEqual(hours(d, "news"), 24, delta=12)          # each source has its own hour of the day
        d = db(); go(d, own=feed("We are replacing our core banking system"))
        self.assertAlmostEqual(hours(d, "own"), 24, delta=12)


if __name__ == "__main__":
    unittest.main()
