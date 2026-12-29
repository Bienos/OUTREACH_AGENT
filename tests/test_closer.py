import datetime as dt
import importlib.util
import json
import os
import unittest

from agents import closer, store
from engine import dashboard, import_sheets

from .test_agents import DAY, db, feed, go

LINK = "https://paper.example/news"
WEEK_AGO = (DAY - dt.timedelta(days=8)).isoformat()


class Closing(unittest.TestCase):
    def setUp(self):
        self.d = db()
        go(self.d, own=feed("We are replacing our core banking system"))

    def person(self, i="C1", title="Chief Technology Officer", account="A1", **k):
        p = {**dict.fromkeys(import_sheets.PERSON, ""), "id": i, "account_id": account, "first": "Anna", "last": "Reed" + i, "title": title, "country": "United Kingdom", "linkedin": "https://www.linkedin.com/in/" + i, "suppressed": 0, **k}
        self.d.execute(f"insert into people({','.join(p)}) values ({','.join('?' * len(p))})", tuple(p.values()))

    def block(self, state="", why="", until="", company="Northmoor Bank plc", at=DAY.isoformat()):
        self.d.execute("delete from blocks"); self.d.execute("insert into blocks values (?,?,?,?,?,?)", ("A1", company, state, why, until, at))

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
        self.assertEqual((self.line()["state"], self.line()["steps"][0]), ("One step missing", closer.NOT_CHECKED))
        self.block(at=WEEK_AGO); self.assertEqual(self.line()["state"], "One step missing")
        self.block(company="Another company"); self.assertEqual(self.line()["state"], "One step missing")

    def test_blocks_come_first_and_a_wait_ends(self):
        self.person()
        self.block("In lemlist", "Already in a campaign."); self.assertEqual(self.line()["state"], "In lemlist")
        self.block("Wait", "Written to.", "2027-02-01"); self.assertEqual(self.line()["state"], "Wait")
        self.block("Wait", "Written to.", "2026-12-01"); self.assertEqual(self.line()["state"], "Ready")

    def test_nobody_found_and_nobody_who_must_not_be_contacted(self):
        self.block(); self.person(suppressed=1)
        x = self.line()
        self.assertEqual((x["state"], x["person"]), ("One step missing", None)); self.assertIn("Find the person", x["steps"])

    def test_a_link_that_nobody_opened_is_a_step(self):
        self.d.execute("delete from signals"); self.person(); self.block()
        i = self.d.execute("insert into signals(account_id, signal, title, link, published) values ('A1', 'Replacing an old system', 'x', ?, '2026-12-20') returning id", (LINK,)).fetchone()[0]
        self.assertIn("Open the link and check the fact", self.line()["steps"])
        self.d.execute("insert into checks(signal_id, state) values (?, 'named')", (i,)); self.assertEqual(self.line()["state"], "Ready")

    def test_the_person_named_in_the_news_comes_first(self):
        self.d.execute("delete from signals"); self.d.execute("insert into signals(account_id, signal, title, link, published) values ('A1', 'Replacing an old system', 'x', ?, '2026-12-20')", (LINK,))
        self.person(); self.person("S1", "Head of Platform", from_signal="In the signal", for_link=LINK, why="Is named in the news.")
        self.assertEqual(self.line()["person"]["contact_id"], "S1")

    def test_a_decision_counts_only_for_the_person_who_was_shown(self):
        self.person(); self.block(); self.line()
        self.assertFalse(closer.decide(self.d, "A1", "C9", "approve", "")); self.assertFalse(closer.decide(self.d, "A1", "C1", "send", "")); self.assertFalse(closer.decide(self.d, "A9", "C1", "skip", ""))
        self.assertTrue(closer.decide(self.d, "A1", "C1", "approve", "call first"))
        see = lambda: dashboard.view("outreach", dashboard.collect(self.d, DAY, {}), {"state": "Ready"})
        self.assertEqual((see()["approved"], see()["list"]["rows"][0]["note"]), (1, "call first"))
        self.d.execute("delete from people"); self.person("C2"); self.line()
        self.assertEqual((see()["approved"], see()["list"]["rows"][0]["decision"]), (0, "none"))


class Import(unittest.TestCase):
    ROW = {"Contact ID": "C1", "Account ID": "A1", "First name": "Anna", "Last name": "Reed", "Job title": "Chief Technology Officer", "Persona": "C-Level Technology", "Seniority": "C-Level", "Contact country": "Norway", "LinkedIn URL": "https://linkedin.com/in/anna-reed", "Work email": "a@northmoor.example", "Email status": "Verified"}

    def test_only_people_we_could_write_to(self):
        lead = lambda **k: import_sheets.lead({**self.ROW, **{a.replace("_", " "): b for a, b in k.items()}})
        self.assertEqual(lead()["email_state"], "Verified")
        for no in ({"Job_title": "Sales Director"}, {"Seniority": "Individual Contributor", "Job_title": "Engineer"}, {"Employer check (export 21 Dec)": "Check employer: signals conflict"}, {"Contact_ID": ""}):
            self.assertIsNone(lead(**no), no)
        for bad in ({"Email_status": "Invalid"}, {"Email verification (auto)": "Clay: do not send"}):
            self.assertEqual((lead(**bad)["email"], lead(**bad)["linkedin"]), ("", self.ROW["LinkedIn URL"]))

    def test_the_named_person_keeps_what_the_lead_database_knows(self):
        s = [""] * 35
        s[14], s[15], s[16], s[17], s[18], s[28], s[29], s[30] = "Anna Reed", "CTO", "In the signal", "Leads it.", "https://no.linkedin.com/in/anna-reed/", LINK + " | https://b.example", "S7", "A1"
        rows = {p["id"]: p for p in import_sheets.people_rows([self.ROW], [s])}
        self.assertEqual(set(rows), {"C1", "S" + "S7"})
        self.assertEqual((rows["SS7"]["email"], rows["SS7"]["for_link"], rows["SS7"]["from_signal"], rows["SS7"]["team"]), ("a@northmoor.example", LINK, "In the signal", "C-Level Technology"))

    def test_what_the_earlier_check_said(self):
        b = lambda s, w="": import_sheets.block({"account_id": "A1", "company": "X", "state": s, "state_why": w}, "2026-12-29")
        self.assertEqual((b("Ready")["state"], b("Not now", "Too small."), b("Not now", "Already a client.")["state"]), ("", None, "Not now"))
        self.assertEqual(b("Wait", "Someone there got an email from us on 3 December. Free again on 3 March 2027.")["until"], "2027-03-03")

    @unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "needs Postgres")
    def test_the_copy_adds_and_updates_and_leaves_out_unknown_companies(self):
        spec = importlib.util.spec_from_file_location("receive", store.ROOT / "tools" / "receive.py"); r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
        d, one = db(), import_sheets.people_rows([self.ROW], [])[0]
        send = lambda *rows: d.pg.execute(r.save("people"), (json.dumps(rows),))
        send(one, {**one, "id": "C2", "account_id": "A999"}); d.execute("update people set suppressed = 1"); send({**one, "title": "CIO"})
        self.assertEqual([(p["id"], p["title"], p["suppressed"]) for p in d.execute("select * from people")], [("C1", "CIO", 1)])
        d.pg.execute(r.save("blocks"), (json.dumps([import_sheets.block({"account_id": "A1", "company": "X", "state": "Ready"}, "2026-12-29")]),))
        self.assertEqual(d.execute("select count(*) from blocks").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
