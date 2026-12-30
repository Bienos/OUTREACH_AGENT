"""Contact so far: which touch it was, what it said and asked, and what came back."""
import json
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from agents import guard, letters, store
from engine import company, touches
from web import app

from .test_agents import DAY, db

STEPS = {"seq_1": {"_id": "seq_1", "steps": [{"_id": "s1", "type": "linkedinVisit"}, {"_id": "s2", "type": "email"}, {"_id": "s3", "type": "email"}, {"_id": "s4", "type": "email"}]}}
LONG = "<p>Hi Anna,</p><p>I saw your new payment service. It starts in 2027.</p><p>I'm Robin from Example.</p><p>Who builds it?</p><p>Best,</p><p>Robin Example</p>"


class Lemlist:
    def __init__(self, **data): self.data, self.asked = data, []
    def get(self, path, **k):
        self.asked.append(path)
        x = self.data.get(path)
        if x is None: raise RuntimeError(f"{path} answered 404")
        return x


def sent(i, step, day, **k): return {"_id": i, "leadEmail": "c1@people.example", "leadFirstName": "Anna", "leadLastName": "Reed", "leadCompanyName": "Northmoor Bank", "sendUserName": "Robin Example", "subject": "Re: Core" if step != "s2" else "Core", "campaignName": "Wave 1", "createdAt": f"2026-12-{day}T08:00:00Z", "contactId": "ctc_1", "campaignId": "cam_1", "leadId": "lea_1", "stepId": step, "lead": {"isPaused": False, "variables": {"jobTitle": "CTO"}}, **k}


class Touches(unittest.TestCase):
    def setUp(self):
        self.d = db(); self.addCleanup(self.d.close)
        self.d.execute("insert into people(id, account_id, first, last, title, email) values ('C1', 'A1', 'Anna', 'Reed', 'CTO', 'c1@people.example')")
        self.write(sent("a", "s2", "10"), sent("b", "s3", "14"))
        self.api = Lemlist(**{"campaigns/cam_1/sequences": STEPS, "inbox/ctc_1": {"data": [{"_id": i, "type": "emailsSent", "createdAt": "2026-12-10T08:00:00Z", "message": LONG} for i in ("a", "b")]}})

    def write(self, *mails):
        """The same way as in the Guard."""
        rows = [guard._message("emailsSent", x) for x in mails]
        with self.d:
            for t in ("wrote", "touches"): self.d.execute(f"delete from {t}")
            self.d.executemany("insert into wrote(id, account_id, person, name, title, sender, way, subject, campaign, date) values (?,?,?,?,?,?,?,?,?,?)", guard.wrote(guard.Finder(self.d), rows))
            self.d.executemany("insert into touches(id, contact_id, campaign_id, lead_id, step, paused) values (?,?,?,?,?,?)", [(x["id"], x["contact"], x["campaign_id"], x["lead"], x["step"], x["paused"]) for x in rows])
            self.d.executemany("insert or ignore into contacts(account_id, person, kind, date, source) values ('A1',?,'written',?,'x')", [(x["email"], x["day"]) for x in rows])

    def lead(self, result, *events):
        with self.d:
            self.d.execute("insert or ignore into campaigns(id, name, status) values ('cam_1', 'Wave 1', 'running')")
            self.d.execute("delete from campaign_people")
            self.d.execute("insert into campaign_people(campaign_id, lead_id, account_id, result, events) values ('cam_1', 'lea_1', 'A1', ?, ?)", (result, json.dumps([{"_id": i, "what": w, "step": s, "at": at} for i, w, s, at in events])))

    def see(self): return company.one(self.d, "A1", DAY)["touches"]
    def run_(self): return self.see()["people"][0]["campaigns"][0]

    def test_the_number_the_text_and_the_question(self):
        self.assertEqual([(r["n"], r["about"], r["read"]) for r in self.run_()["rows"]], [(2, "", False), (1, "", False)]); self.assertEqual(self.run_()["all"], 0)      # nothing read yet: no total and no guess
        out = letters.run(self.d, self.api); self.assertEqual((out["people"], out["texts"], out["still waiting"]), (1, 2, 0))
        g = self.run_(); self.assertEqual((g["all"], g["say"], g["subject"], [r["other"] for r in g["rows"]]), (3, "2 of 3 sent, no answer yet", "Core", ["", ""]))      # a visit on LinkedIn is no touch
        self.assertEqual([(r["n"], r["about"], r["asked"]) for r in g["rows"]], [(n, "I saw your new payment service.", "Who builds it?") for n in (2, 1)])
        self.assertNotIn("Best", g["rows"][0]["text"])
        before = len(self.api.asked); letters.run(self.d, self.api); self.assertEqual(len(self.api.asked), before)          # nothing is asked twice

    def test_what_a_text_says_is_never_made_up(self):
        for text, want in {"": ("", ""), "Hi Anna,\n\nWould a team help?": ("", "Would a team help?"), "Hi Anna,\n\nJust a last note.": ("Just a last note.", ""), "Hi Anna,\n\nAre you testing AI? We do.\n\nCan we talk?": ("Are you testing AI?", "Can we talk?")}.items():
            self.assertEqual(touches.said(text), want)

    def test_where_somebody_stands(self):
        letters.run(self.d, self.api)
        say = lambda: self.run_()["say"]
        self.lead("opened", ("a", "sent", 2, "2026-12-10 08:00:00"), ("b", "sent", 3, "2026-12-14 08:00:00"), ("x", "opened", 2, "2026-12-12 09:00:00"), ("y", "opened", 2, "2026-12-11 09:00:00"))
        self.assertEqual([r["opened"] for r in self.run_()["rows"]], ["", "2026-12-11"]); self.assertEqual(say(), "2 of 3 sent, no answer yet")
        self.d.execute("update campaigns set status = 'paused'"); self.assertEqual(say(), "The campaign is paused, 2 of 3 sent")
        self.lead("stopped"); self.assertEqual(say(), "Asked us to stop"); self.lead("bounced"); self.assertEqual(say(), "The email came back")
        self.lead("opened"); self.write(sent("a", "s2", "10", lead={"isPaused": True})); self.assertEqual(say(), "Paused after 1 of 3")
        self.write(sent("a", "s2", "10"), sent("b", "s3", "14"), sent("c", "s4", "18")); self.assertEqual(say(), "All 3 sent, no answer")
        self.write(sent("a", "s2", "10"), sent("c", "gone", "18")); self.d.execute("update campaigns set status = 'running'"); self.assertEqual((say(), self.run_()["rows"][0]["n"]), ("2 sent, no answer yet", 2))      # the campaign was changed since: no total

    def test_an_answer_stands_with_the_person_and_only_there(self):
        answer = lambda i, text, kind: self.d.execute("insert into replies(id, account_id, first, last, email, campaign, at, text, kind) values (?, 'A1', 'Anna', 'Reed', 'c1@people.example', 'Wave 1', '2026-12-15 09:00:00', ?, ?)", (i, text, kind))
        answer("r1", "I am out of the office.", "away"); self.assertIn("no answer yet", self.run_()["say"]); self.assertTrue(self.see()["sum"].endswith("Nobody answered yet."))
        answer("r2", "Hi Robin,\n\nSend me two times.", "meeting"); c = company.one(self.d, "A1", DAY)
        self.assertEqual((self.run_()["say"], {a["text"] for a in self.run_()["answers"]}), ("Answered", {"I am out of the office.", "Send me two times."})); self.assertEqual(c["story"], []); self.assertTrue(c["touches"]["sum"].endswith("Anna Reed answered."))

    def test_branches_mean_no_total(self):
        self.assertIsNone(letters.steps({"a": {"steps": [{"_id": "1"}]}, "b": {"steps": [{"_id": "2"}]}})); self.assertEqual(len(letters.steps(STEPS)), 4); self.assertEqual(letters.steps({}), [])
        self.api.data["campaigns/cam_1/sequences"] = {"a": {"steps": [{"_id": "s2", "type": "email"}]}, "b": {"steps": [{"_id": "s3", "type": "email"}]}}
        letters.run(self.d, self.api); self.assertEqual(self.run_()["say"], "2 sent, no answer yet")

    def test_lemlist_down_or_a_text_that_is_gone(self):
        out = letters.run(self.d, Lemlist()); self.assertEqual((out["not read"], out["still waiting"]), (1, 1)); self.assertFalse(self.run_()["rows"][0]["read"])
        self.api.data["inbox/ctc_1"] = {"data": []}; self.assertEqual(letters.run(self.d, self.api)["still waiting"], 0); self.assertEqual([(r["read"], r["text"]) for r in self.run_()["rows"]], [(True, "")] * 2)
        with mock.patch.dict("os.environ", {"LEMLIST_API_KEY": ""}): self.assertEqual(letters.run(self.d), {"letters": "no key for lemlist"})

    def test_companies_with_a_signal_come_first(self):
        self.d.execute("insert into signals(id, account_id, signal, title) values (1, 'A1', 'Open tender', 'x')")
        self.write(sent("a", "s2", "10"), sent("z", "s2", "20", leadEmail="", leadCompanyName="Tide", contactId="ctc_2"))
        self.assertEqual((letters.missing(self.d), letters.missing(self.d, ["A3"])), (["ctc_1", "ctc_2"], ["ctc_2"]))


class Page(unittest.TestCase):
    def test_the_page_reads_the_texts_of_the_company_that_is_open(self):
        import os, tempfile
        from engine import example
        with tempfile.TemporaryDirectory() as t:
            where = os.path.join(t, "x.db"); d = store.connect(where); example.fill(d, DAY); d.execute("delete from letters"); d.commit(); d.close()
            with mock.patch.dict("os.environ", {"LEMLIST_API_KEY": "k"}), mock.patch.object(letters, "now") as now:
                page = TestClient(app.make(where, lambda: DAY, fetch=True), base_url="http://127.0.0.1").get("/companies/E10").text
                end = time.time() + 5
                while not now.called and time.time() < end: time.sleep(0.01)
            self.assertTrue(now.called); self.assertIn('data-soon="1"', page); self.assertIn("Touch 4 of 4", page); self.assertIn("We have not read the text yet", page)
            quiet = TestClient(app.make(where, lambda: DAY), base_url="http://127.0.0.1").get("/companies/E10").text
            self.assertNotIn("data-soon", quiet)
