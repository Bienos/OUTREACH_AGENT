import datetime as dt
import types
import unittest

import requests

from agents import checker, readers, searcher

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
        self.assertEqual((hours(d, "own"), hours(d, "news")), (searcher.CFG["batch"]["quiet_hours"], 24))
        d = db(); go(d, own=feed("We are replacing our core banking system"))
        self.assertEqual(hours(d, "own"), 24)


if __name__ == "__main__":
    unittest.main()
