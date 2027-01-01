"""Nobody waits for the counting. Every test here is something that made the website slow with 50,000 people in the database."""
import datetime as dt
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import serve
from agents import store
from engine import company, dashboard, example
from web import app

from . import test_agents

DAY = dt.date(2026, 12, 29)


def wait(done):
    end = time.time() + 5
    while not done() and time.time() < end:
        time.sleep(0.005)
    return done()


class Counting(unittest.TestCase):
    def setUp(self):
        self.n, self.go = 0, threading.Event()
        self.go.set()

        def build():
            self.go.wait(5); self.n += 1
            return {"n": self.n, "lines": []}
        self.site = serve.Site("a long password", build, lambda path, data, query: str(data["n"]))

    def test_old_numbers_are_shown_while_new_ones_are_counted(self):
        self.assertEqual(self.site.show(), "1")
        self.go.clear(); self.site.at = 0.0
        self.assertEqual((self.site.show(), self.site.show()), ("1", "1")); self.assertTrue(self.site.behind)                  # both come back although the counting stands still
        self.go.set(); self.assertTrue(wait(lambda: not self.site.behind)); self.assertEqual((self.site.show(), self.n), ("2", 2))           # and it was counted once, not twice

    def test_a_failed_count_keeps_the_old_numbers(self):
        self.site.show(); self.site.build = mock.Mock(side_effect=OSError("gone")); self.site.at = 0.0
        self.assertEqual(self.site.show(), "1"); self.assertTrue(wait(lambda: not self.site.behind)); self.assertEqual(self.site.show(), "1")

    def test_a_button_on_another_page_shows_at_once(self):
        self.site.show(); self.go.clear(); self.site.part = lambda data, account: {"lines": [account]}
        self.site.changed("E01"); self.assertEqual(self.site.data["lines"], ["E01"]); self.assertTrue(self.site.behind)
        self.go.set(); self.assertTrue(wait(lambda: not self.site.behind))

    def test_an_open_page_loads_again_only_for_something_new(self):
        site = serve.Site("a long password", lambda: {"n": self.n, "plan": time.time()}); site.count(); first = site.data["stamp"]
        time.sleep(0.002); site.count(); self.assertEqual(site.data["stamp"], first)
        self.n = 7; site.count(); self.assertNotEqual(site.data["stamp"], first)


class Waking(unittest.TestCase):
    """What was uploaded and counted stays. Only a change makes the site count again."""
    def site(self, **k):
        self.n, self.mark, self.saved = 0, "1", k.pop("saved", None)

        def build(): self.n += 1; return {"n": self.n, "mark": self.mark, "today": "2026-12-29", "rows": [], "lines": [], "messages": [], "replies": [], "talks": [], "total": {"all": 0}}
        return serve.Site("a long password", build, lambda path, data, query: str(data["n"]), pulse=lambda: {"mark": self.mark, "working": "", "last": ""}, keep=lambda d: setattr(self, "saved", d), kept=lambda: self.saved, **k)

    def test_nothing_changed_nothing_is_counted(self):
        site = self.site(); site.show(); site.at = 0.0
        with mock.patch.multiple(serve, LOOK=-1, REST=-1):
            for _ in range(5): site.show(); site.news()
            self.assertEqual(self.n, 1)
            self.mark = "2"; site.news(); self.assertTrue(wait(lambda: not site.behind)); self.assertEqual((self.n, site.show()), (2, "2"))

    def test_after_a_sleep_the_saved_numbers_are_there(self):
        site = self.site(); site.show(); self.assertTrue(wait(lambda: self.saved)); saved = self.saved
        site = self.site(saved=saved); self.assertEqual((site.show(), self.n), ("1", 0))
        with mock.patch.multiple(serve, LOOK=-1): site.news(); self.assertEqual(self.n, 0); self.mark = "2"; site.news(); self.assertTrue(wait(lambda: self.n == 1))

    def test_saved_numbers_that_cannot_be_read_are_counted(self):
        site = self.site(); site.kept = mock.Mock(side_effect=OSError("gone")); self.assertEqual((site.show(), self.n), ("1", 1))


class Numbers(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.file = folder.name + "/x.db"; self.d = store.connect(self.file); self.addCleanup(self.d.close); example.fill(self.d, DAY)

    def test_one_line_is_taken_again_after_a_change(self):
        data = dashboard.collect(self.d, DAY, {}); one = data["lines"][0]["account_id"]
        self.assertEqual(dashboard.part(self.d, data, one)["lines"], data["lines"])
        self.d.execute("delete from outreach where account_id = ?", (one,)); self.d.commit()
        self.assertEqual([x["account_id"] for x in dashboard.part(self.d, data, one)["lines"]], [x["account_id"] for x in data["lines"][1:]])
        self.assertEqual(dashboard.part(self.d, data), {"leads": data["leads"]})

    def test_counting_twice_gives_the_same_also_after_the_pages_were_shown(self):
        a = dashboard.collect(self.d, DAY, {})
        for path in dashboard.PAGES: dashboard.page(path, a)
        self.assertTrue(dashboard.same(a, dashboard.collect(self.d, DAY, {})))

    def test_the_saved_numbers_are_the_same_and_only_for_this_version(self):
        a = dashboard.collect(self.d, DAY, {}); dashboard.keep(self.d, a); b = dashboard.kept(self.d)
        self.assertTrue(dashboard.same(a, b)); self.assertEqual([dashboard.page(p, a) for p in dashboard.PAGES], [dashboard.page(p, b) for p in dashboard.PAGES])
        with mock.patch.object(dashboard, "program", lambda: "newer"): self.assertIsNone(dashboard.kept(self.d))

    @unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "needs a Postgres database for tests")
    def test_postgres_says_when_something_changed(self):
        d = test_agents.db(); self.addCleanup(d.close); ask = lambda: (d.execute("select pg_stat_clear_snapshot(), pg_stat_force_next_flush()"), dashboard.mark(d, DAY))[1]
        ask(); a = ask(); d.execute("insert into seen(source_id, item) values ('x', 'y')"); ask(); self.assertEqual(ask(), a)
        d.execute("insert into settings(name, value) values ('x', 'y')"); ask(); self.assertNotEqual(ask(), a); self.assertNotEqual(dashboard.mark(d, DAY + dt.timedelta(days=1)), dashboard.mark(d, DAY))

    def test_the_people_are_not_read_once_for_every_answer(self):
        for n in range(5): self.d.execute("insert into replies(id, account_id, email, at) values (?, 'E01', 'person1@northmoor.example', '2026-12-28')", (str(n),))
        asked = []; self.d.set_trace_callback(asked.append); r = dashboard.work(self.d, DAY)["replies"]
        self.assertEqual(sum("from people where" in q for q in asked), 1); self.assertEqual({x["title"] for x in r}, {"Chief Technology Officer"})

    def test_the_signals_are_read_in_parts_and_every_text_is_kept_once(self):
        few = dashboard._some; a = dashboard.collect(self.d, DAY, {})
        with mock.patch.object(dashboard, "_some", lambda db, sql, key, first=0: few(db, sql, key, first, 3)): self.assertTrue(dashboard.same(a, dashboard.collect(self.d, DAY, {})))
        names = [r["company"] for r in a["rows"] if r["account_id"] == "E02"]; self.assertEqual(len({id(n) for n in names}), 1)

    def test_a_long_list_is_saved_whole(self):
        a = dashboard.collect(self.d, DAY, {}); a["rows"] = [{**a["rows"][n % 50], "id": n} for n in range(2345)]; dashboard.keep(self.d, a); self.assertEqual([r["id"] for r in dashboard.kept(self.d)["rows"]], list(range(2345)))

    def test_numbers_of_the_lead_database(self):
        x = dashboard.collect(self.d, DAY, {}); n = lambda q: self.d.execute(q).fetchone()[0]
        self.assertEqual((x["contacts"], x["mails"], x["leads"]["companies"]), (n("select count(*) from people"), n("select count(*) from people where email <> '' and email_state = 'Verified'"), n("select count(distinct account_id) from people")))

    def test_the_look_of_the_company_pages_is_kept_by_the_browser(self):
        pages = app.make(self.file, online=True); get = lambda path, query="": app.answer(pages, "GET", path, query)[1]["Cache-Control"]
        self.assertEqual((get("/static/app.css", dashboard.LOOK), get("/static/app.css"), get("/companies")), ("private, max-age=604800", "no-store", "no-store"))
        html = app.answer(pages, "GET", "/companies/E01/committee")[2].decode()
        for f in ("app.css", "list.js"): self.assertIn(f"/static/{f}?{dashboard.LOOK}", html)


class Connections(unittest.TestCase):
    def setUp(self):
        class Fake(store.Postgres):
            def __init__(self, where, who): self.pg, self.shut, self.dead, self._who = mock.Mock(), False, False, who; self.pg.info.transaction_status = 0; made.append(self)
            def execute(self, sql, args=()):
                if self.dead: raise OSError("gone")
                return mock.Mock()
            def close(self): self.shut = True
        made = self.made = []; self.pool = store.Pool("postgres://nowhere")
        p = mock.patch.object(store, "connect", Fake); p.start(); self.addCleanup(p.stop)

    def test_a_free_connection_is_used_again(self):
        for _ in range(3):
            with self.pool.open() as db: self.assertIs(db, self.made[0])
        with self.pool.open() as a, self.pool.open() as b: self.assertIsNot(a, b)

    def test_a_broken_or_unfinished_one_is_not(self):
        with self.assertRaises(ValueError), self.pool.open(): raise ValueError
        self.assertTrue(self.made[0].shut)
        with self.pool.open() as db: db.pg.info.transaction_status = 2
        self.assertTrue(db.shut)
        with self.pool.open() as db: pass
        db.dead = True                                                                          # the database was started again
        with self.pool.open() as new: self.assertIsNot(new, db)
        self.assertTrue(db.shut)
