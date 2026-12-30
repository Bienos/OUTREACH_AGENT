import datetime as dt
import os
import unittest

from agents import matcher, reader_ai, readers, searcher, store

DAY = dt.date(2026, 12, 29)


class FakeWeb:
    def __init__(self, pages): self.pages = pages
    def get(self, url, **k):
        x = self.pages[url]
        if isinstance(x, Exception): raise x
        return x.encode(), None


def db():
    """Every test runs on SQLite, and on Postgres too when TEST_DATABASE_URL is set. That database is emptied each time, so never use a real one."""
    d = store.connect(os.environ.get("TEST_DATABASE_URL") or ":memory:")
    if os.environ.get("TEST_DATABASE_URL"):
        d.execute("truncate " + ", ".join(store.TABLES) + " restart identity")
    d.executemany("insert into accounts(id, name, country, sector, people) values (?,?,?,?,?)", [("A1", "Northmoor Bank plc", "United Kingdom", "Banking", 9000), ("A2", "Fjordkraft Pay AS", "Norway", "Payments", 700), ("A3", "Tide", "United Kingdom", "Fintech", 1500)])
    d.executemany("insert into sources(id, name, reader, address, account_id, country) values (?,?,?,?,?,?)", [("news", "Paper", "rss", "https://paper.example/feed", None, "United Kingdom"), ("own", "Own page", "rss", "https://northmoor.example/feed", "A1", "United Kingdom")])
    d.commit()
    return d


def feed(*titles, day="Mon, 28 Dec 2026 09:00:00 GMT"):
    return "<rss><channel>" + "".join(f"<item><title>{t}</title><link>https://paper.example/{i}</link><guid>{t}</guid><pubDate>{day}</pubDate></item>" for i, t in enumerate(titles)) + "</channel></rss>"


def go(d, general=feed(), own=feed()):
    r = searcher.run(d, web=FakeWeb({"https://paper.example/feed": general, "https://northmoor.example/feed": own}), today=DAY, workers=2, say=lambda *a, **k: None)
    return r, matcher.Matcher(d, DAY).run()


class Searching(unittest.TestCase):
    def test_words_in_seven_languages(self):
        for t, s in {"Nordbank ersetzt sein Kernbanksystem": "Replacing an old system", "Eira Pay byter affärssystem": "Replacing an old system", "Bank Morski wdraża nowy system ERP": "Replacing an old system", "Anna Reed appointed CTO at Northmoor": "New technology chief", "Uusi tietohallintojohtaja nimitetty": "New technology chief", "Kjeden kjøper opp nettbutikk for handel": "Takeover planned"}.items():
            self.assertIn(s, [x[0] for x in searcher.news(t, "")], t)

    def test_noise_is_left_out(self):
        for t in ("Northmoor wins award for its core banking replacement", "Northmoor opens a new branch", "Share buyback: Northmoor bank to acquire own shares"):
            self.assertEqual(searcher.news(t, ""), [], t)

    def test_a_wish_for_the_person_is_not_a_signal(self):
        ad = lambda b: [dict(item="1", title="Senior Software Engineer", body=b, link="l", published="2026-12-20", company="", country="", place="London")]
        self.assertEqual([x["signal"] for x in searcher.jobs(ad("You have experience replacing legacy systems."), DAY)], [])
        self.assertEqual([x["signal"] for x in searcher.jobs(ad("This team is replacing our legacy platform by 2028."), DAY)], ["Replacing an old system"])

    def test_jobs_outside_our_markets_do_not_count(self):
        ads = [dict(item=str(n), title="Software Engineer", body="", link="l", published="2026-09-01", company="", country="", place="São Paulo, Brazil") for n in range(4)]
        self.assertEqual(searcher.jobs(ads, DAY), [])

    def test_a_new_rhythm_reaches_sources_that_are_there_already(self):
        d = db()
        d.execute("update sources set every_hours = 24, last_at = '2026-12-29T12:00:00', next_at = '2026-12-30T12:00:00', last_state = 'read'")
        d.execute("update sources set last_state = 'failed: Timeout' where id = 'own'")
        row = lambda i: tuple(d.execute("select every_hours, next_at from sources where id = ?", (i,)).fetchone())
        rows = [["news", "Paper", "rss", "x", "", "", 12], ["own", "Own page", "rss", "y", "", "", 12], ["gone", "Not here", "rss", "z", "", "", 12]]
        self.assertEqual(searcher.rhythm(d, rows), 2)
        self.assertEqual(row("news"), (12, "2026-12-30T00:00:00"))
        self.assertEqual(row("own"), (12, "2026-12-30T12:00:00"))                     # it failed, so its longer wait stays
        self.assertEqual(searcher.rhythm(d, rows), 0)
        self.assertEqual(searcher.rhythm(d, [["news", "Paper", "rss", "x", "", "", 168]]), 1)
        self.assertEqual(row("news"), (168, "2026-12-30T00:00:00"))                   # a longer wait counts from the next visit

    def test_the_log_says_what_is_due(self):
        d = db()
        d.execute("update sources set next_at = '2026-12-30T07:00:00', last_at = '2026-12-29T07:00:00' where id = 'news'")
        d.execute("update sources set next_at = '2026-12-30T20:00:00' where id = 'own'")
        a = searcher.line(d, dt.datetime(2026, 12, 30, 8))
        self.assertEqual((a["active"], a["due now"], a["due in 6 hours"], a["due in 24 hours"], a["next"], a["last read"], a["rhythm"]), (2, 1, 1, 2, "2026-12-30T20:00:00", "2026-12-29T07:00:00", {"24 h": 2}))

    def test_nothing_is_read_twice(self):
        d = db(); g = feed("Northmoor Bank replaces its core banking system")
        go(d, g); d.execute("update sources set next_at = '1970-01-01'")
        self.assertEqual(go(d, g)[0]["finds"], 0)

    def test_searches_on_a_shy_site_are_spread_over_the_day(self):
        d = db(); d.executemany("insert into sources(id, name, reader, address) values (?,?,?,?)", [(f"g{n}", "g", "rss", f"https://news.google.com/rss/search?q={n}") for n in range(100)])
        self.assertEqual(len(searcher.due(d, "2026-12-29", 5000)), searcher.CFG["per_run"]["news.google.com"] + 2)

    def test_a_no_is_respected_and_the_rest_goes_on(self):
        d = db(); r, _ = go(d, readers.Refused("answered 403"), feed("Northmoor Bank replaces its core banking system"))
        self.assertEqual((r["sources that said no"], r["finds"]), (1, 1))


class Matching(unittest.TestCase):
    def one(self, d): return [tuple(r) for r in d.execute("select account_id, signal, sure from signals")]

    def test_own_page_is_certain(self):
        d = db(); go(d, own=feed("We are replacing our core banking system"))
        self.assertEqual(self.one(d), [("A1", "Replacing an old system", "certain")])

    def test_name_in_a_headline(self):
        d = db(); go(d, feed("Northmoor Bank replaces its core banking system"))
        self.assertEqual(self.one(d), [("A1", "Replacing an old system", "likely")])

    def test_unknown_company_waits_for_the_reader(self):
        d = db(); go(d, feed("Quillfeather replaces its core banking system"))
        self.assertEqual(d.execute("select state from finds").fetchone()[0], "needs reader")

    def test_company_named_by_the_source_becomes_a_new_account(self):
        d = db(); d.execute("insert into finds(source_id, item, title, company, company_country, signal) values ('news','x','New case system','Stadt Musterfeld','Germany','Open tender')")
        matcher.Matcher(d, DAY).run()
        self.assertEqual(tuple(d.execute("select name, sector, state from accounts where id = 'N00001'").fetchone()), ("Stadt Musterfeld", "Public Sector", "new: fill in details"))

    def test_same_fact_from_two_places_is_one_signal(self):
        d = db(); go(d, feed("Northmoor Bank replaces its core banking system"), feed("We are replacing our core banking system"))
        self.assertEqual(len(self.one(d)), 1)

    def test_an_ordinary_word_is_not_a_company(self):
        d = db(); go(d, feed("Tide turns as banks replace core banking systems"))
        self.assertEqual(self.one(d), [])

    def test_the_reader_must_prove_it(self):
        t = "Quillfeather said on Monday it will replace its core banking system by 2028."
        ok = dict(useful=True, company="Quillfeather", country="", signal="Replacing an old system", exact_words="it will replace its core banking system")
        self.assertEqual(reader_ai.check(ok, t), "")
        self.assertTrue(reader_ai.check({**ok, "exact_words": "it hired 300 consultants last year"}, t))
        self.assertTrue(reader_ai.check({**ok, "company": "Northmoor"}, t))

    def test_reader_sends_it_back_to_the_matcher(self):
        d = db(); go(d, feed("Quillfeather replaces its core banking system"))
        reader_ai.run(d, ask=lambda t, k: dict(useful=True, company="Quillfeather", country="United Kingdom", signal="Replacing an old system", exact_words="replaces its core banking system"), key="test")
        matcher.Matcher(d, DAY).run()
        self.assertEqual(tuple(d.execute("select a.name, s.sure, s.how from signals s join accounts a on a.id = s.account_id").fetchone()), ("Quillfeather", "likely", "Named by the AI Reader, not in the database yet"))

    def test_first_ai_answers_are_corrected_once(self):
        d = db()
        d.execute("insert into finds(id, source_id, item, title, company, signal, state, tries) values (1,'news','x','t','Quillfeather','Open tender','matched',2), (2,'news','y','t','Quillfeather','Open tender','matched',1)")
        d.execute("insert into signals(account_id, signal, title, find_id, sure, points, saved_at) values ('A1','Open tender','t',1,'certain',40,'2026-12-29 19:52:10'), ('A1','Open tender','t',2,'certain',40,'2026-12-29 19:52:10')"); d.commit()
        for _ in range(2): matcher.Matcher(d, DAY).run()
        self.assertEqual([(r[0], round(r[1])) for r in d.execute("select sure, points from signals order by id")], [("likely", 26), ("certain", 40)])

    def answers(self, d, **k):
        a = dict(useful=True, company="Quillfeather", country="", signal="Replacing an old system", exact_words="replaces its core banking system")
        return reader_ai.run(d, ask=lambda t, key: {**a, **k}, key="test")

    def test_a_fact_that_is_already_there_is_not_paid_for_twice(self):
        d = db(); go(d, feed("Quillfeather replaces its core banking system"))
        d.execute("insert into finds(source_id, item, title, signal, state) select source_id, item, title, 'Move to the cloud', 'matched' from finds")
        self.assertEqual(self.answers(d, signal="Move to the cloud")["dropped"], 1)
        self.assertEqual(self.answers(d)["read"], 0)

    def test_a_trial_shows_answers_and_saves_nothing(self):
        d = db(); go(d, feed("Quillfeather replaces its core banking system"))
        before = [tuple(r) for r in d.execute("select * from finds")]
        a = dict(useful=True, company="Quillfeather", country="", signal="Replacing an old system", exact_words="replaces its core banking system")
        got = list(reader_ai.trial(d, 5, ask=lambda t, key: a, key="test"))
        self.assertEqual([(g["company"], g["verdict"]) for g in got], [("Quillfeather", "to the Matcher")])
        self.assertEqual([tuple(r) for r in d.execute("select * from finds")], before)

    def test_a_broken_answer_is_tried_three_times(self):
        d = db(); go(d, feed("Quillfeather replaces its core banking system"))
        def broken(t, key): raise ValueError("not the form")
        got = [reader_ai.run(d, ask=broken, key="test")["no answer"] for _ in range(4)]
        self.assertEqual((sum(got), got[-1]), (2, 0))                                                  # the Matcher's own look counts as the first try


class Storing(unittest.TestCase):
    def test_words_that_postgres_says_differently(self):
        self.assertEqual(store.for_postgres("insert or ignore into seen(source_id, item) values (?, ?)"), "insert into seen(source_id, item) values (%s, %s) on conflict do nothing")
        self.assertIn("like 'N%%'", store.for_postgres("select 1 from accounts where id like 'N%'"))
        self.assertIn("interval '15 minutes'", store.for_postgres("select datetime('now', '-15 minutes')"))

    @unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "needs a Postgres database for tests")
    def test_moving_keeps_every_row_and_new_rows_get_new_numbers(self):
        new = db(); new.execute("truncate " + ", ".join(store.TABLES) + " restart identity"); old = store.connect(":memory:")
        old.execute("insert into accounts(id, name) values ('A1', ?)", ("Northmoor\x00 Bank",)); old.execute("insert into sources(id, name, reader, address) values ('s', 'Paper', 'rss', 'x')")
        old.execute("insert into finds(id, source_id, item, title, signal) values (7, 's', 'i', 't', 'Open tender')"); old.commit()
        self.assertEqual({k: v for k, v in store.move(old, new).items() if v}, {"accounts": 1, "sources": 1, "finds": 1})
        self.assertEqual(new.execute("insert into finds(source_id, item, title, signal) values ('s', 'j', 't', 'Open tender') returning id").fetchone()["id"], 8)
        with self.assertRaises(SystemExit): store.move(old, new)

    @unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "needs a Postgres database for tests")
    def test_two_runs_do_not_work_at_the_same_time(self):
        a, b = db(), store.connect(os.environ["TEST_DATABASE_URL"])
        self.assertEqual((a.only_run(), b.only_run()), (True, False))
        a.close(); b.close()


if __name__ == "__main__":
    unittest.main()
