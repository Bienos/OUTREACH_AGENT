import datetime as dt
import hashlib
import http.client
import http.server
import importlib.util
import json
import os
import tempfile
import threading
import unittest
import unittest.mock

from agents import checker, closer, store
from engine import company, dashboard, message, outreach, score

from .test_agents import DAY, db, feed, go

LINK = "https://paper.example/news"
WEEK_AGO = (DAY - dt.timedelta(days=8)).isoformat()


class Closing(unittest.TestCase):
    def setUp(self):
        self.d = db()
        go(self.d, own=feed("We are replacing our core banking system"))

    def person(self, i="C1", title="Chief Technology Officer", account="A1", **k):
        p = {"id": i, "account_id": account, "first": "Anna", "last": "Reed" + i, "title": title, "country": "United Kingdom", "linkedin": "https://www.linkedin.com/in/" + i, "may_write": "yes", **k}
        self.d.execute(f"insert into people({','.join(p)}) values ({','.join('?' * len(p))})", tuple(p.values()))

    def block(self, kind="", what="", date="", at=DAY.isoformat()):
        """Somebody looked in Pipedrive and lemlist, and this is what they found."""
        self.d.execute("delete from contacts"); self.d.execute("delete from company_checks")
        self.d.execute("insert into company_checks values ('A1', ?)", (at,))
        if kind:
            self.d.execute("insert into contacts(account_id, kind, what, date) values ('A1', ?, ?, ?)", (kind, what, date))

    def line(self):
        closer.run(self.d, DAY)
        return json.loads(self.d.execute("select line from outreach where account_id = 'A1'").fetchone()[0])

    def test_from_a_news_item_to_ready(self):
        self.person(); self.block()
        x = self.line()
        self.assertEqual((x["state"], x["person"]["contact_id"], x["steps"]), ("Ready", "C1", []))
        self.assertTrue(x["ask"] and x["happened"] and x["link"])

    def test_a_company_that_nobody_checked_is_never_ready(self):
        self.person()
        self.assertEqual((self.line()["state"], self.line()["steps"][0]), ("One step missing", company.NOT_CHECKED))
        self.block(at=WEEK_AGO); self.assertEqual(self.line()["state"], "One step missing")

    def test_blocks_come_first_and_a_wait_ends(self):
        self.person()
        self.block("campaign", "Wave 1"); self.assertEqual(self.line()["state"], "In lemlist")
        self.block("written", date="2026-12-01"); self.assertEqual(self.line()["state"], "Wait")
        self.block("written", date="2026-09-01"); self.assertEqual(self.line()["state"], "Ready")
        self.block("client", at=WEEK_AGO); self.assertEqual(self.line()["state"], "Not now")
        self.block("ask first", "Robin knows them."); self.assertEqual((self.line()["state"], self.line()["state_why"]), ("Ask first", "Robin knows them."))

    def test_nobody_found_and_nobody_who_must_not_be_contacted(self):
        self.block(); self.person(may_write="no")
        x = self.line()
        self.assertEqual((x["state"], x["person"]), ("One step missing", None)); self.assertIn("Find the person", x["steps"])

    def test_a_link_that_nobody_opened_is_a_step(self):
        self.d.execute("delete from signals"); self.person(); self.block()
        i = self.d.execute("insert into signals(account_id, signal, title, link, published) values ('A1', 'Replacing an old system', 'x', ?, '2026-12-20') returning id", (LINK,)).fetchone()[0]
        self.assertIn("Open the link and check the fact", self.line()["steps"])
        self.d.execute("insert into checks(signal_id, state) values (?, 'named')", (i,)); self.assertEqual(self.line()["state"], "Ready")

    def test_a_weak_signal_that_nobody_opened_waits_for_its_link_and_not_for_a_better_reason(self):
        self.d.execute("delete from signals"); self.person(); self.block()
        i = self.d.execute("insert into signals(account_id, signal, title, link, published) values ('A1', 'New IT leader', 'x', ?, '2026-12-20') returning id", (LINK,)).fetchone()[0]
        x = self.line(); self.assertEqual((x["state"], x["steps"][0]), ("One step missing", "Open the link and check the fact"))          # 24 points, 15.6 as long as it is closed: before, nobody ever opened it
        self.assertIn(i, checker.waiting(self.d))
        self.d.execute("insert into checks(signal_id, state) values (?, 'named')", (i,)); self.assertEqual(self.line()["state"], "Ready")

    def test_an_old_reason_is_watched_and_a_talk_still_counts(self):
        self.d.execute("delete from signals"); self.person(); self.block()
        self.d.execute("insert into signals(account_id, signal, title, link, published) values ('A1', 'New IT leader', 'x', ?, '2026-06-20')", (LINK,))
        x = self.line(); self.assertEqual((x["state"], x["state_why"]), ("Not now", outreach.WATCHED)); self.assertEqual(checker.waiting(self.d), set())
        self.d.execute("insert into talks(account_id, state) values ('A1', 'Talking')"); self.assertEqual(self.line()["state"], "Ask first"); self.d.execute("delete from talks")
        self.d.execute("insert into signals(account_id, signal, title, link, published, source_id, sure) values ('A1', 'Replacing an old system', 'y', ?, '2026-12-20', 'own', 'certain')", (LINK,)); self.assertEqual(self.line()["state"], "Ready")

    def test_a_link_that_proved_nothing_for_two_weeks_is_no_reason_any_more(self):
        self.d.execute("delete from signals"); self.person(); self.block()
        i = self.d.execute("insert into signals(account_id, signal, title, link, published) values ('A1', 'Replacing an old system', 'x', ?, '2026-12-20') returning id", (LINK,)).fetchone()[0]
        lines = lambda: (company.refresh(self.d, today=DAY), self.d.execute("select count(*) from outreach").fetchone()[0])[1]          # all of them: the rules change here without their file
        for state, tries, days, left in (("said no", 1, 10, 1), ("said no", 1, 20, 0), ("no answer", 2, 20, 1), ("no answer", 3, 20, 0), ("not named", 1, 20, 0), ("named", 1, 20, 1)):
            self.d.execute("delete from checks"); self.d.execute("insert into checks(signal_id, state, tries, at) values (?, ?, ?, ?)", (i, state, tries, f"{dt.date.today() - dt.timedelta(days=days)} 10:00:00"))
            with unittest.mock.patch.dict(score.CFG, unseen_days=0): self.assertEqual(lines(), left, (state, tries, days))
            with unittest.mock.patch.dict(score.CFG, unseen_days=9999): self.assertEqual(lines(), 1 if state in ("said no", "no answer") else left, (state, tries, days))      # a site that lets no program in proves nothing against the signal
        self.d.execute("update checks set state = 'gone'"); self.assertEqual(lines(), 0); self.d.execute("insert into signal_reviews(signal_id, answer) values (?, 'right')", (i,)); self.assertEqual(self.line()["state"], "Ready")

    def test_news_without_a_date_counts_from_the_visit_before_it_was_seen_and_the_text_gets_no_date(self):
        self.d.execute("delete from signals"); self.person(); self.block()
        self.d.execute("update sources set reader = 'page', every_hours = 24 where id = 'own'")
        put = lambda days, source="own": (self.d.execute("delete from signals"), self.d.execute("insert into signals(account_id, signal, title, link, published, source_id, sure, saved_at) values ('A1', 'Replacing an old system', 'x', ?, '', ?, 'certain', ?)", (LINK, source, f"{DAY - dt.timedelta(days=days)} 10:00:00")))
        put(2); x = self.line(); self.assertEqual((x["state"], x["date"], x["age"]), ("Ready", "", 5))          # seen 2 days ago, and the visit before that was up to 3 days earlier
        self.assertIn("no date, first seen", x["parts"]["reason"][1]); c = message.case(company._open(self.d, "A1", DAY)); self.assertEqual(c["facts"][0]["reported_on"], "")
        put(300); self.assertEqual(self.line()["state"], "Not now")
        self.d.execute("update sources set reader = 'inbox' where id = 'own'"); put(2); self.assertEqual(self.line()["state"], "Not now")          # what the Scout found without a date can be old

    def test_the_person_named_in_the_news_comes_first(self):
        self.d.execute("delete from signals"); self.d.execute("insert into signals(account_id, signal, title, link, published) values ('A1', 'Replacing an old system', 'x', ?, '2026-12-20')", (LINK,))
        i = self.d.execute("select id from signals").fetchone()[0]
        self.person(); self.d.execute("insert into signal_details(signal_id, account_id, person, title, sure, why, linkedin) values (?, 'A1', 'Bo Tarn', 'Head of Platform', 'In the signal', 'Is named in the news.', 'https://www.linkedin.com/in/bo-tarn')", (i,))
        self.assertEqual(self.line()["person"]["contact_id"], "signal:bo-tarn")

    def test_a_company_found_in_a_headline_is_checked_until_a_person_says_right(self):
        self.person(); self.block(); self.d.execute("update signals set sure = 'likely'")
        self.assertIn("Check that this is the right company", self.line()["steps"])
        self.d.execute("insert into signal_reviews(signal_id, answer) select id, 'right' from signals"); self.assertEqual(self.line()["state"], "Ready")

    def test_a_decision_counts_only_for_the_person_who_was_shown(self):
        self.person(); self.block(); self.line()
        self.assertFalse(closer.decide(self.d, "A1", "C9", "approve", "")); self.assertFalse(closer.decide(self.d, "A1", "C1", "send", "")); self.assertFalse(closer.decide(self.d, "A9", "C1", "skip", ""))
        self.assertTrue(closer.decide(self.d, "A1", "C1", "approve", "call first"))
        see = lambda: dashboard.view("outreach", dashboard.collect(self.d, DAY, {}), {"state": "Ready"})
        self.assertEqual((see()["approved"], see()["list"]["rows"][0]["note"]), (1, "call first"))
        self.d.execute("delete from people"); self.person("C2"); self.line()
        self.assertEqual((see()["approved"], see()["list"]["rows"][0]["decision"]), (0, "none"))


OLD = """create table people (id text primary key, account_id text not null, first text not null default '', last text not null default '', title text not null default '', team text not null default '', level text not null default '', country text not null default '',
  linkedin text not null default '', email text not null default '', email_state text not null default '', from_signal text not null default '', for_link text not null default '', why text not null default '', suppressed integer not null default 0);
create index people_account on people(account_id);
create table blocks (account_id text primary key, company text not null, state text not null default '', why text not null default '', until text not null default '', checked_at text not null)"""


class Moving(unittest.TestCase):
    """A database from the first Closer, with its own 'people' and 'blocks'."""
    def setUp(self):
        self.where = os.environ.get("TEST_DATABASE_URL")
        if self.where:                                                                 # its own corner of the test database
            d = store.connect(self.where); d.execute("drop schema if exists before cascade"); d.execute("create schema before"); d.close()
            self.where += ("&" if "?" in self.where else "?") + "options=-csearch_path%3Dbefore"
        else:
            t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.where = t.name + "/x.db"
        d = store.connect(self.where)
        for t in ("lines", "committee", "signal_reviews", "signal_details", "contacts", "blocks", "people", "company_checks", "messages", "replies", "talks", "meetings", "campaign_people", "campaigns", "sending", "ways"):
            d.execute(f"drop table {t}")
        for q in OLD.split(";"):
            d.execute(q)
        names = ["Northmoor", "Tarnbank", "Oakpay", "Elmsoft", "Birchly", "Ashfin", "Yewtec", "Firnet", "Wrong Name"]
        d.executemany("insert into accounts(id, name, country, sector, people) values (?,?,'United Kingdom','Banking',9000)", [(f"A{i}", n) for i, n in enumerate(names)])
        d.execute("insert into signals(id, account_id, signal, title, link, published) values (1, 'A0', 'Replacing an old system', 'x', ?, '2026-12-20')", (LINK + " | https://b.example",))
        p = "insert into people(id, account_id, first, last, title, linkedin, email, email_state, from_signal, for_link, why, suppressed) values (?,?,?,?,?,?,?,?,?,?,?,?)"
        me = "https://www.linkedin.com/in/anna-reed"
        d.executemany(p, [("C1", "A0", "Anna", "Reed", "CTO", me, "a@n.example", "Verified", "", "", "", 0), ("SS7", "A0", "Anna", "Reed", "Chief Technology Officer", me, "a@n.example", "Verified", "In the signal", LINK, "Leads it.", 0),
                          ("SS8", "A0", "Bo", "Tarn", "Head of Platform", "", "", "", "Good match", LINK, "", 0), ("C3", "A1", "Cy", "Dunn", "CIO", "", "c@t.example", "Verified", "", "", "", 1), ("C9", "GONE", "No", "Body", "CIO", "", "", "", "", "", "", 0)])
        b = [("A0", "", "", ""), ("A1", "Not now", "Already a client.", ""), ("A2", "Ask first", "There is an open deal in Pipedrive.", ""), ("A3", "Ask first", "Robin Example owns this company in Pipedrive.", ""), ("A4", "In lemlist", "Already in the campaign “Wave 1”.", ""),
             ("A5", "Wait", "Free again on 3 March 2027.", "2027-03-03"), ("A6", "Wait", "Somebody wrote.", "9999-12-31"), ("A7", "Ask first", "Same group as Firwood.", "")]
        d.executemany("insert into blocks values (?,?,?,?,?,'2026-12-29')", [(i, names[int(i[1])], s, w, u) for i, s, w, u in b] + [("A8", "Another company", "", "", "")])
        d.execute("insert into decisions(account_id, person, decision, note) values ('A0', 'SS7', 'approve', 'call first')")
        d.commit(); d.close()

    def test_everything_comes_over_once_and_the_old_tables_stay(self):
        for _ in range(2):
            d = store.connect(self.where)
            see = lambda q: [tuple(r) for r in d.execute(q)]
            self.assertEqual(see("select id, may_write from people order by id"), [("C1", "yes"), ("C3", "no")])
            self.assertEqual(see("select account_id, kind, date, what from contacts order by account_id"), [("A1", "client", "", ""), ("A2", "open deal", "", ""), ("A3", "colleague", "", "Robin Example"), ("A4", "campaign", "", "Wave 1"), ("A5", "written", "2026-12-03", ""), ("A6", "ask first", "", "Somebody wrote."), ("A7", "ask first", "", "Same group as Firwood.")])
            self.assertEqual([r[0] for r in see("select account_id from company_checks order by 1")], [f"A{i}" for i in range(8)])
            self.assertEqual(see("select person, decision, note from decisions"), [("C1", "approve", "call first")])
            self.assertEqual((see("select count(*) from people_old"), see("select count(*) from blocks_old")), ([(5,)], [(9,)]))
            d.close()

    def test_the_approval_still_belongs_to_the_line(self):
        d = store.connect(self.where); self.addCleanup(d.close)
        d.execute("insert into checks(signal_id, state) values (1, 'named')"); closer.run(d, DAY)
        x = d.execute("select state, person from outreach where account_id = 'A0'").fetchone()
        self.assertEqual((x["state"], x["person"]), ("Ready", "C1"))
        self.assertEqual(dashboard.view("outreach", dashboard.collect(d, DAY, {}), {"state": "Ready"})["approved"], 1)

    def test_a_move_that_died_is_finished_by_the_next_run(self):
        if os.environ.get("TEST_DATABASE_URL"):
            self.skipTest("Postgres saves all or nothing")
        with unittest.mock.patch("engine.old_tables.bring_over", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            store.connect(self.where)
        d = store.connect(self.where); self.addCleanup(d.close)
        self.assertEqual(d.execute("select count(*) from people").fetchone()[0], 2)


class Receiving(unittest.TestCase):
    def test_files_come_in_together_and_only_with_the_token(self):
        spec = importlib.util.spec_from_file_location("receive", store.ROOT / "tools" / "receive.py"); r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        where = os.environ.get("TEST_DATABASE_URL") or t.name + "/x.db"
        db().close(); d = store.connect(where)
        if not os.environ.get("TEST_DATABASE_URL"):
            d.execute("insert into accounts(id, name) values ('A1', 'Northmoor Bank plc')"); d.commit()
        n = lambda q: d.execute(q).fetchone()[0]
        try:
            handler = r.make(d, hashlib.sha256(b"token").hexdigest(), t.name)
            server = http.server.HTTPServer(("127.0.0.1", 0), handler)

            def send(path, body=b"", token="token"):
                out = {}
                def go_():
                    c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5); c.request("POST", path, body, {"x-import-token": token}); a = c.getresponse(); out["x"] = a.status, json.loads(a.read()); c.close()
                th = threading.Thread(target=go_); th.start(); server.handle_request(); th.join()                  # the server stays in this thread, like its SQLite connection
                return out["x"]
            people = b"account_id,name,title,may_write\nA1,Anna Reed,CTO,yes\n"
            self.assertEqual(send("/?file=people.csv", people, "wrong")[0], 403)
            self.assertEqual(send("/?file=../x.csv", people)[0], 400)
            self.assertEqual((send("/?file=people.csv", people)[0], n("select count(*) from people")), (200, 0))
            self.assertEqual(send("/?file=contact_history.csv", b"account_id,kind\nA1,blorp\n")[0], 200)
            self.assertIn("blorp", send("/?done=2026-12-29")[1]); self.assertEqual(n("select count(*) from people"), 0)
            send("/?file=contact_history.csv", b"account_id,kind\nA1,client\n")
            self.assertEqual((send("/?done=2026-12-29")[0], n("select count(*) from people"), n("select checked_at from company_checks where account_id = 'A1'")), (200, 1, "2026-12-29"))
        finally:
            server.server_close(); d.close()


if __name__ == "__main__":
    unittest.main()
