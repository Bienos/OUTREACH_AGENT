"""One number for one human, and the button that forgets them. TEST_DATABASE_URL tries it with Postgres too."""
import datetime as dt
import json
import tempfile
import unittest
import unittest.mock

from starlette.testclient import TestClient

from agents import store
from engine import clean_up, company, example, history, persons
from web import app as site
from tests.test_history import SERVER, empty

DAY = dt.date(2026, 12, 29)
P1 = "https://www.linkedin.com/in/invented-example-1"


class Who(unittest.TestCase):
    def setUp(self): self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY); persons.refresh(self.d, DAY)

    def one(self, q, *a): return self.d.execute(q, a).fetchone()[0]

    def test_profile_address_and_id_lead_to_the_same_human(self):
        for q in ({"id": "P0001"}, {"linkedin": "https://uk.linkedin.com/in/Invented-Example-1/?x=1"}, {"email": "Person1@Northmoor.example"}): self.assertEqual(persons.number(self.d, **q), "P0001", q)
        self.assertEqual((persons.number(self.d, email="nobody@northmoor.example"), persons.number(self.d, linkedin="https://www.linkedin.com/company/x")), ("", ""))

    def test_a_second_look_finds_nothing_new(self):
        self.assertEqual(persons.refresh(self.d, DAY), {"new keys": 0, "new people": 0, "jobs that ended": 0, "to look at": 0})

    def test_the_same_profile_at_two_companies_is_one_human_with_two_jobs(self):
        self.d.execute("insert into people(id, account_id, first, last, title, linkedin, email) values ('P9', 'E04', 'Edda', 'Fennimore', 'Adviser', ?, 'edda@skovlund.example')", (P1 + "/",)); persons.refresh(self.d, DAY)
        self.assertEqual((persons.number(self.d, id="P9"), persons.number(self.d, email="edda@skovlund.example")), ("P0001", "P0001")); self.assertEqual({j["account_id"] for j in persons.jobs(self.d, "P9")}, {"E01", "E04"})

    def test_a_new_job_keeps_the_old_one(self):
        self.d.execute("update people set account_id = 'E04', title = 'Chief Digital Officer' where id = 'P0001'"); self.assertEqual(persons.refresh(self.d, DAY + dt.timedelta(5))["jobs that ended"], 1)
        self.assertEqual([(j["account_id"], j["title"], j["until"]) for j in persons.jobs(self.d, "P0001")], [("E04", "Chief Digital Officer", ""), ("E01", "Chief Technology Officer", "2027-01-03")])

    def test_a_campaign_teaches_a_second_address(self):
        self.d.execute("insert into campaigns(id, name) values ('c', 'x')"); self.d.execute("insert into campaign_people(campaign_id, lead_id, account_id, email, linkedin) values ('c', 'l', 'E01', 'edda.private@northmoor.example', ?)", (P1,)); persons.refresh(self.d, DAY)
        self.assertEqual(persons.number(self.d, email="edda.private@northmoor.example"), "P0001")

    def test_keys_that_do_not_agree_wait_for_a_person(self):
        self.d.execute("insert into campaigns(id, name) values ('c', 'x')"); self.d.execute("insert into campaign_people(campaign_id, lead_id, account_id, email, linkedin) values ('c', 'l', 'E01', 'person2@northmoor.example', ?)", (P1,))
        self.assertEqual(persons.refresh(self.d, DAY)["to look at"], 1); self.assertEqual(persons.number(self.d, email="person2@northmoor.example"), ""); self.assertEqual(persons.number(self.d, id="P0002"), "P0002")

    def test_somebody_who_was_the_wrong_person_leaves_no_keys(self):
        self.d.execute("delete from committee"); self.d.execute("delete from people where id = 'P0003'"); persons.refresh(self.d, DAY); self.assertEqual(self.one("select count(*) from person_keys where person_id = 'P0003'"), 0)

    def test_what_we_sent_stays_known_when_lemlist_forgets_it(self):
        n = self.one("select count(*) from wrote"); self.assertEqual((history.keep_sent(self.d), history.keep_sent(self.d)), (n, 0)); self.d.execute("delete from wrote"); self.assertEqual(self.one("select count(*) from history where what = 'wrote'"), n)
        self.assertNotIn("@", "".join(str(tuple(r)) for r in self.d.execute("select * from history")))


class Forgotten(unittest.TestCase):
    def setUp(self):
        self.d = empty(); self.addCleanup(self.d.close); d = self.d; example.fill(d, DAY)
        a = self.a = dict(d.execute("select * from people where account_id = 'E10' and email <> '' order by id limit 1").fetchone()); self.mail, self.slug = a["email"], a["linkedin"].split("/")[-1]
        self.name = f"{a['first']} {a['last']}"; i = a["id"]
        d.execute("insert into messages(id, account_id, person, signal_id, given, fields, state) values (1, 'E10', ?, '55', ?, ?, 'approved')", (i, json.dumps({"person": {"first": a["first"], "last": a["last"]}}), json.dumps({"sigBody1": f"Hi {a['first']}"})))
        for t in ("launches(message_id, approved_at) values (1, 'x')", "placed(message_id, campaign_id) values (1, 'cam_x1')", "linkedin_steps(message_id, step, at) values (1, 'a', 'x')"): d.execute("insert into " + t)
        for t, v in (("decisions(account_id, person, decision)", "'approve'"), ("ways(account_id, person, way)", "'both'"), ("committee(account_id, person, role)", "'owner'"), ("meetings(account_id, person, name, day, notes)", f"'{self.name}', '2027-01-04', 'Ask {self.name}'")): d.execute(f"insert into {t} values ('E10', ?, {v})", (i,))
        d.execute("insert into found_people(person_id, source, headline) values (?, 'lemlist', ?)", (i, self.name)); d.execute("insert into found_emails(person_id, email, state) values (?, ?, 'Verified')", (i, self.mail)); d.execute("insert into clay(person_id, theirs, state) values (?, 'C1', 'sent')", (i,))
        d.execute("insert into profiles(slug, headline) values (?, ?)", (self.slug, self.name)); d.execute("insert into faces(slug, state) values (?, 'found')", (self.slug,)); d.execute("insert into sheet_rows(tab, ours, theirs, state) values ('leads', ?, 'C5', 'added')", (i,))
        d.execute("insert into campaign_people(campaign_id, lead_id, account_id, first, last, email, linkedin) values ('cam_x1', 'lead1', 'E10', ?, ?, ?, ?)", (a["first"], a["last"], self.mail, a["linkedin"]))
        d.execute("insert into replies(id, account_id, first, last, email, at, text) values ('r1', 'E10', ?, ?, ?, '2026-12-28', 'Please delete my data')", (a["first"], a["last"], self.mail.title())); d.execute("insert into mails(id, contact_id, side, at, text) values ('r1', 'ctc1', 'them', '2026-12-28', ?), ('m0', 'ctc1', 'us', '2026-12-27', ?)", (self.name, f"Hi {a['first']}"))
        for t in ("pages(mail_id, page) values ('r1', 'x')", "boxes(reply_id, email) values ('r1', 'us@ours.example')", "drafts(reply_id) values ('r1')", "outbox(reply_id, state) values ('r1', 'sent')", "counted(name, program, data) values ('site', 'x', 'y')"): d.execute("insert into " + t)
        persons.refresh(d, DAY); history.keep_sent(d); company.refresh(d, "E10", DAY)

    def everything(self, *words):
        """Every cell of every table that holds one of the words"""
        out = []
        for t in store.TABLES:
            for r in self.d.execute(f"select * from {t}"): out += [(t, k) for k, v in dict(r).items() if isinstance(v, str) and any(w.lower() in v.lower() for w in words)]
        return out

    def test_nothing_is_left_but_the_block(self):
        self.assertGreater(len({t for t, _ in self.everything(self.a["last"], self.mail, self.slug)}), 12)
        r = persons.forget(self.d, self.a["id"]); self.assertEqual(r["accounts"], ["E10"]); self.assertGreater(r["rows"], 20); company.refresh(self.d, "E10", DAY)
        self.assertEqual(set(self.everything(self.a["last"], self.mail, self.slug)), {("blocks", "value")}); self.assertEqual({t for t, _ in self.everything(self.a["id"])}, {"blocks"})          # the number in lemlist, which is the same word in the example
        self.assertEqual(self.d.execute("select count(*) from history where field = 'forgotten' and account_id = 'E10'").fetchone()[0], 1); self.assertEqual(self.d.execute("select count(*) from meetings").fetchone()[0], 1)

    def test_the_others_stay(self):
        other = self.d.execute("select count(*) from people").fetchone()[0], self.d.execute("select count(*) from wrote where person <> ?", (self.mail,)).fetchone()[0]; persons.forget(self.d, self.a["id"])
        self.assertEqual((self.d.execute("select count(*) from people").fetchone()[0] + 1, self.d.execute("select count(*) from wrote").fetchone()[0]), other)

    def test_no_door_brings_them_back(self):
        persons.forget(self.d, self.a["id"]); d, a = self.d, self.a; n = lambda: sum(d.execute(f"select count(*) from {t}").fetchone()[0] for t in persons.DOOR); before = n()
        d.execute("insert into people(id, account_id, linkedin) values ('new', 'E10', ?)", (a["linkedin"] + "/",)); d.execute("insert into people(id, account_id, email) values ('new', 'E10', ?) on conflict (id) do update set email = excluded.email", (self.mail.upper(),))
        d.execute("insert or ignore into contacts(account_id, person, kind) values ('E10', ?, 'campaign')", (self.mail,)); d.execute("insert or ignore into campaign_people(campaign_id, lead_id, email) values ('cam_x1', 'again', ?)", (self.mail,))
        d.execute("insert into touches(id, contact_id) values ('t9', 'ctc1')"); d.execute("insert into wrote(id, account_id, name, way, date) values ('t9', 'E10', ?, 'LinkedIn', '2026-12-29')", (self.name,)); d.execute("insert into profiles(slug, headline) values (?, 'x')", (self.slug,))
        d.execute("insert into signal_details(signal_id, account_id, person, email) values ((select max(signal_id) + 1 from signal_details), 'E10', 'x', ?)", (self.mail,)) if not SERVER else None
        self.assertEqual(n(), before); d.execute("insert into people(id, account_id, email) values ('else', 'E10', 'else@rosenquarz.example')"); self.assertEqual(n(), before + 1)

    def test_somebody_who_stands_only_in_a_signal(self):
        self.d.execute("delete from committee"); self.d.execute("delete from people where id = 'P0010'"); persons.refresh(self.d, DAY); self.assertTrue(self.everything("Hestvang"))
        self.assertIsNone(persons.forget(self.d, "nobody")); self.assertIsNone(persons.forget(self.d, "signal:stenhestvang", "E01")); self.assertEqual(persons.forget(self.d, "signal:stenhestvang", "E02")["accounts"], ["E02"]); company.refresh(self.d, "E02", DAY)
        self.assertEqual([x for x in self.everything("Hestvang") if x[0] != "people"], [])

    def test_the_copy_of_the_first_table_is_cleaned_too_and_goes_only_when_pat_says_so(self):
        self.d.execute("drop table if exists people_old"); self.d.execute("create table people_old (id text, email text, linkedin text)"); self.d.execute("insert into people_old values ('x', ?, ''), ('y', 'else@x.example', '')", (self.mail,))
        persons.forget(self.d, self.a["id"]); self.assertEqual([r[0] for r in self.d.execute("select id from people_old")], ["y"])
        self.assertEqual((clean_up.CFG["old_tables"], clean_up.old_tables(self.d)), ("keep", 0))
        with unittest.mock.patch.dict(clean_up.CFG, old_tables="drop"): self.assertEqual((clean_up.old_tables(self.d), clean_up.old_tables(self.d)), (1, 0))


class Helper(unittest.TestCase):
    def test_a_helper_that_fails_or_takes_too_long_does_not_stop_the_run(self):
        import run
        d = empty(); self.addCleanup(d.close); self.addCleanup(run.BROKE.clear); limits = []
        ask = lambda: limits.append(d.execute("select current_setting('statement_timeout')").fetchone()[0]) if SERVER else None
        with unittest.mock.patch.object(run, "db", d, create=True), unittest.mock.patch("builtins.print"): run.helper("Good", ask); run.helper("Bad", lambda: 1 / 0)
        ask(); self.assertEqual((run.BROKE, limits), (["Bad"], ["3min", "0"] if SERVER else []))


class Page(unittest.TestCase):
    def setUp(self):
        where = SERVER
        if not where:
            t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); where = t.name + "/x.db"
        d = store.connect(where) if not SERVER else empty(); example.fill(d, DAY); persons.refresh(d, DAY); d.close(); self.where = where; self.web = TestClient(site.make(where, lambda: DAY), base_url="http://127.0.0.1", follow_redirects=False)

    def test_forgetting_asks_first_and_says_what_is_left_to_do(self):
        at = "/companies/E01/people/P0001"; self.assertIn(f'action="{at}/forget"', self.web.get(at).text)
        r = self.web.post(at + "/forget"); self.assertEqual((r.status_code, r.headers["location"]), (303, at + "#forget")); self.assertEqual(self.web.get(at).status_code, 200)
        self.assertEqual(self.web.post(at + "/forget", data={"sure": "yes"}, headers={"origin": "https://other.example"}).status_code, 403)
        r = self.web.post(at + "/forget", data={"sure": "yes"}); self.assertEqual(r.headers["location"], "/companies/E01?forgotten=1"); self.assertEqual(self.web.get(at).status_code, 404)
        page = self.web.get("/companies/E01?forgotten=1").text; self.assertIn("Delete them in lemlist", page); self.assertNotIn("forgotten.</b>", self.web.get("/companies/E01").text); self.assertNotIn("/companies/E01/people/P0001", self.web.get("/people?q=fennimore").text)

    def test_two_jobs_of_one_human_lead_to_each_other(self):
        d = store.connect(self.where); d.execute("insert into people(id, account_id, first, last, title, linkedin) values ('P9', 'E04', 'Edda', 'Fennimore', 'Adviser', ?)", (P1,)); d.commit(); persons.refresh(d, DAY); d.close()
        self.assertIn('href="/companies/E04">Skovlund Handel A/S</a>', self.web.get("/companies/E01/people/P0001").text); self.assertNotIn("Where we know them from", self.web.get("/companies/E01/people/P0002").text)


if __name__ == "__main__":
    unittest.main()
