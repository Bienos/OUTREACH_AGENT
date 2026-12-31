"""The file for finding email addresses: who is in it, and what happens when it comes back."""
import csv
import gzip
import io
import json
import datetime as dt
from unittest import mock

import openpyxl

from agents import approver, closer, desk, emails, guard, leads, lemlist, writer
from engine import company, dashboard, import_people, linkedin, message

from . import test_lead_sheet, test_messages
from .test_agents import DAY


class Finding(test_messages.Base):
    def setUp(self):
        test_messages.Base.setUp(self); self.d.execute("update people set email = '', email_state = 'Missing'"); closer.run(self.d, DAY)

    def rows(self): return list(csv.DictReader(io.StringIO(emails.file(self.d).lstrip("\ufeff"))))
    def back(self, **k):
        f = io.StringIO(); w = csv.DictWriter(f, emails.CFG["columns"]); w.writeheader(); w.writerows({**r, **{h.replace("_", " "): v for h, v in k.items()}} for r in self.rows() or [self.old]); return f.getvalue().encode()
    def p(self): return tuple(self.d.execute("select email, email_state from people where id = 'C1'").fetchone())
    def say(self): return self.d.execute("select say from uploads order by id desc").fetchone()[0]

    def test_out_and_back(self):
        r = self.rows()[0]; self.assertEqual([r[k] for k in ("Contact ID", "Account ID", "First name", "Last name", "Job title", "Company", "LinkedIn URL", "Why email needed")], ["C1", "A1", "Anna", "Reed", "Chief Technology Officer", "Northmoor Bank plc", "https://www.linkedin.com/in/c1", "No address yet"])
        self.assertEqual(json.loads(self.d.execute("select line from outreach").fetchone()[0])["start"], "LinkedIn")
        self.assertEqual(leads.take(self.d, gzip.compress(self.back(Found_work_email="Anna.Reed@Northmoor.example", Email_status="valid"))), "")
        self.assertEqual(self.p(), ("anna.reed@northmoor.example", "Verified")); self.assertEqual(self.rows(), []); self.assertIn("1 verified", self.say())
        company.refresh(self.d, today=DAY); self.assertEqual(json.loads(self.d.execute("select line from outreach").fetchone()[0])["start"], "Email and LinkedIn")
        self.assertEqual(leads.about(self.d)["to_find"], 0); self.assertEqual(self.d.execute("select count(*) from uploads where state = 'waiting'").fetchone()[0], 0)

    def test_only_a_clear_yes_counts_as_checked(self):
        for word, state in {"": "Unverified", "catch-all": "Unverified", "risky": "Unverified", "Verified": "Verified", "deliverable": "Verified", "invalid": "", "undeliverable": "", "not valid": "", "unverified": "Unverified"}.items():
            self.assertEqual(emails.state_of(word), state, word)
        emails.take(self.d, self.back(Found_work_email="a@northmoor.example")); self.assertEqual(self.p(), ("a@northmoor.example", "Unverified")); self.assertIn("write Verified", self.say())
        self.assertEqual((self.rows()[0]["Email we have"], self.rows()[0]["Why email needed"]), ("a@northmoor.example", "Not checked yet"))      # it can be checked and brought again

    def test_what_stays_out(self):
        self.old = self.rows()[0]
        take = lambda **k: (emails.take(self.d, self.back(**k)), self.p()[0])[1]
        self.assertEqual(take(Found_work_email="no address"), ""); self.assertEqual(take(Found_work_email="a@b.example", Email_status="invalid"), "")
        self.d.execute("insert into campaigns(id, name) values ('cam', 'x')"); self.d.execute("insert into campaign_people(campaign_id, lead_id, email, events) values ('cam', 'l', 'old@b.example', '[{\"what\": \"bounced\"}]')")
        self.assertEqual(take(Found_work_email="old@b.example", Email_status="ok"), ""); self.assertIn("it bounced before", self.say())
        self.d.execute("insert into blocks(kind, value) values ('email', 'stop@b.example')"); self.assertEqual(take(Found_work_email="stop@b.example", Email_status="ok"), "")
        self.d.execute("update people set may_write = 'no'"); self.assertEqual(take(Found_work_email="a@b.example", Email_status="ok"), ""); self.assertIn("must not be written to", self.say())
        self.assertEqual(self.rows(), []); self.d.execute("update people set may_write = 'yes', email = 'good@b.example', email_state = 'Verified'"); self.assertEqual(take(Found_work_email="a@b.example", Email_status="ok"), "good@b.example")

    def test_skipped_and_blocked_people_are_not_in_the_file(self):
        closer.decide(self.d, "A1", "C1", "skip", ""); self.assertEqual(self.rows(), []); closer.decide(self.d, "A1", "C1", "approve", ""); self.assertEqual(len(self.rows()), 1)
        self.d.execute("insert into blocks(kind, value) values ('linkedin', 'c1')"); self.assertEqual(self.rows(), [])

    def test_a_name_is_never_a_formula(self):
        self.d.execute("update people set first = '=1+1'"); self.assertEqual(self.rows()[0]["First name"], "'=1+1")

    def test_excel_and_a_tool_that_adds_its_own_column(self):
        r = self.rows()[0]; b = openpyxl.Workbook(); b.active.append([*r, "Verification status"]); b.active.append([*({**r, "Found work email": "a@b.example"}).values(), "valid"]); f = io.BytesIO(); b.save(f)
        self.assertEqual(leads.take(self.d, f.getvalue()), ""); self.assertEqual(self.p(), ("a@b.example", "Verified"))
        text = "Contact ID;LinkedIn URL;Email\nC1;x;b@b.example\n".encode("cp1252"); self.assertEqual(emails.read(text), [{"id": "C1", "account": "", "linkedin": "x", "email": "b@b.example", "state": ""}])

    def test_the_tab_leads_is_another_file(self):
        f = io.StringIO(); csv.writer(f).writerows([test_lead_sheet.HEAD, test_lead_sheet.ANNA]); self.assertIsNone(emails.read(f.getvalue().encode())); self.assertIsNone(emails.read(b"a,b\n1,2")); self.assertIsNone(emails.read(b"PK\x03\x04broken"))

    def load(self, **k):
        row = {f: "" for f in import_people.CFG["people"]["columns"]} | {"id": "C1", "account_id": "A1", "first": "Anna", "last": "Reed", "title": "Chief Technology Officer", "may_write": "yes", "email_state": "Missing", "country": "United Kingdom", "linkedin": "https://www.linkedin.com/in/c1"}
        import_people.load(self.d, {"people": [{**row, **k}]})

    def test_a_newer_lead_database_does_not_delete_what_was_found(self):
        emails.take(self.d, self.back(Found_work_email="new@b.example", Email_status="ok")); self.load(); self.assertEqual(self.p(), ("new@b.example", "Verified"))
        self.load(email="old@b.example", email_state="Invalid"); self.assertEqual(self.p(), ("new@b.example", "Verified")); self.load(email="old@b.example", email_state="Unverified"); self.assertEqual(self.p()[0], "new@b.example")
        self.load(email="best@b.example", email_state="Verified"); self.assertEqual(self.p()[0], "best@b.example")
        self.load(email="new@b.example", email_state="Invalid"); self.assertEqual(self.p()[0], "")                                              # the sheet says that exactly this one does not work

    def test_an_address_that_bounced_does_not_come_back(self):
        emails.take(self.d, self.back(Found_work_email="new@b.example", Email_status="ok")); guard.stop_people(self.d, [{"value": "new@b.example", "source": "bounced"}]); self.load(); self.assertEqual(self.p()[0], "")

    def test_the_address_follows_a_person_who_gets_a_number(self):
        self.d.execute("update people set id = 'found:c1'"); closer.run(self.d, DAY); emails.take(self.d, self.back(Found_work_email="new@b.example", Email_status="ok")); self.load()
        self.assertEqual([tuple(r) for r in self.d.execute("select id, email, email_state from people")], [("C1", "new@b.example", "Verified")]); self.load(); self.assertEqual(self.p()[0], "new@b.example")

    def test_somebody_known_only_from_a_signal_gets_a_row(self):
        i = self.d.execute("select id from signals order by id").fetchone()[0]; self.d.execute("delete from people")
        self.d.execute("insert into signal_details(signal_id, account_id, proof, can_use, person, title, sure, linkedin) values (?,'A1','Page opened','Yes','Edda Fenn','Chief Technology Officer','In the signal','https://www.linkedin.com/in/edda')", (i,))
        closer.run(self.d, DAY); r = self.rows()[0]; self.assertEqual((r["Contact ID"], r["First name"]), ("signal:edda", "Edda")); closer.decide(self.d, "A1", "signal:edda", "approve", "")
        emails.take(self.d, self.back(Found_work_email="edda@b.example", Email_status="ok"), DAY)
        self.assertEqual(tuple(self.d.execute("select id, email from people").fetchone()), ("found:edda", "edda@b.example")); self.assertEqual(self.d.execute("select person from decisions").fetchone()[0], "found:edda")
        self.assertEqual(self.d.execute("select person from outreach").fetchone()[0], "found:edda"); self.assertEqual(self.rows(), [])


class WrittenFirst(test_messages.Base):
    """Pat's order: all texts are written, then the addresses come in, then he presses Send."""
    setUp, rows, back = Finding.setUp, Finding.rows, Finding.back
    def lemlist(self):
        self.api = test_messages.Fake()
        with mock.patch.dict(lemlist.CFG, on=True): return lemlist.run(self.d, DAY, self.api, test_messages.Adding.ENV)
    def page(self, state="No address"): return dashboard.view("messages", dashboard.collect(self.d, DAY, {}), {"state": state})
    def box(self): return next(p for c in dashboard.view("sequences", dashboard.collect(self.d, DAY, {}), {})["campaigns"] for p in c["people"])
    def found(self, **k): return emails.take(self.d, self.back(**{"Found_work_email": "anna@northmoor.example", "Email_status": "valid", **k}), DAY)

    def test_the_texts_the_address_and_then_send(self):
        self.assertEqual(self.write()["written"], 1); m = self.m(); self.assertEqual((m["route"], m["state"], json.loads(m["fields"])["sigBody1"]), ("email", "draft", test_messages.GOOD["sigBody1"]))
        n = approver.texts(self.d, DAY); self.assertEqual((n["texts"], n["wait for the click"], n["wait for an email address"]), (1, 0, 1))
        v = self.page(); self.assertEqual((v["tabs"]["No address"], v["tabs"]["Approved"], v["to_push"], v["list"]["rows"][0]["waits"], self.box()["step"], self.box()["at"]), (1, 0, 0, False, "mail", ["start"]))
        self.assertIn("no checked email address", self.send()); self.assertEqual(self.m()["note"], lemlist.WAITS); self.lemlist(); self.assertEqual(self.api.added, [])
        self.found(); v = self.page("Approved"); self.assertEqual((v["tabs"]["No address"], v["tabs"]["Approved"], v["to_push"], self.box()["step"]), (0, 1, 1, "wait")); self.lemlist(); self.assertEqual(self.api.added, [])       # the address alone sends nothing
        self.assertEqual(self.send(), ""); self.assertEqual(self.lemlist()["added"], 1); self.assertEqual((self.api.added[0]["email"], self.m()["state"]), ("anna@northmoor.example", "in lemlist")); self.assertEqual(self.write()["written"], 0)

    def test_an_address_that_nobody_checked_is_not_enough(self):
        self.write(); approver.texts(self.d, DAY); self.found(Email_status="catch-all"); self.assertEqual(self.page()["tabs"]["No address"], 1); self.assertTrue(self.send()); self.lemlist(); self.assertEqual(self.api.added, [])

    def test_a_click_does_not_count_for_an_address_that_comes_later(self):
        self.write(); approver.texts(self.d, DAY); self.d.execute("update messages set note = ''"); self.assertEqual(self.lemlist()["no address yet"], 1); self.assertEqual((self.api.added, self.m()["note"], self.m()["state"]), ([], lemlist.WAITS, "approved"))
        self.found(); self.lemlist(); self.assertEqual(self.api.added, [])

    def test_who_got_an_address_after_the_page_was_opened_is_not_sent(self):
        self.write(); approver.texts(self.d, DAY); self.d.execute("update messages set approved_at = '2026-12-28 08:00:00'"); self.found(); self.d.execute("update found_emails set at = '2026-12-28 10:00:00'")
        self.assertIn("Look again", self.send(until="2026-12-28 09:00:00", n="1")); self.assertEqual(self.send(until=self.page("Approved")["seen"], n="1"), "")

    def test_the_texts_wait_three_weeks_and_then_a_week_from_the_address(self):
        day = lambda n: DAY + dt.timedelta(days=n); start = DAY.isoformat()
        self.assertEqual([message.last_day(start, "email", *x) for x in ((True, ""), (False, ""), (True, day(10).isoformat() + " 09:00:00"), (True, "2026-01-01"))], [day(7), day(21), day(17), day(7)])
        self.write(); self.d.execute("update messages set made_at = ?", (start + " 08:00:00",)); self.assertEqual(writer.tidy(self.d, day(20)), 0)
        self.found(); self.d.execute("update found_emails set at = ?", (day(18).isoformat() + " 08:00:00",)); self.assertEqual((writer.tidy(self.d, day(25)), writer.tidy(self.d, day(26))), (0, 1))

    def only_linkedin_as_before(self):
        self.write({**test_messages.GOOD, **{f: "" for f in message.CFG["email_fields"]}}); m = self.m(); given = {**json.loads(m["given"]), "route": "linkedin", "way": "linkedin"}
        texts = json.dumps({f: t if f.startswith("li") else "" for f, t in json.loads(m["fields"]).items()}); self.d.execute("update messages set route = 'linkedin', state = 'approved', approved_at = '2026-12-28', problems = '[]', given = ?, fields = ?, first = ?", (json.dumps(given), texts, texts))

    def test_older_sets_without_emails_are_written_again_once(self):
        self.only_linkedin_as_before(); r = self.write(); self.assertEqual((r["written again with emails"], r["written"], self.m()["route"]), (1, 1, "email")); self.assertEqual(self.write()["written"], 0); self.assertEqual(self.asked, [])

    def test_what_a_person_chose_or_did_is_not_written_again(self):
        for sql in ("update messages set linkedin = 'helper'", "update messages set fields = '{\"liMessage\": \"Mine\"}'", "insert into ways(account_id, person, way) values ('A1', 'C1', 'linkedin')", "update people set country = 'Germany'"):
            with self.subTest(sql):
                self.d.execute("delete from messages"); self.only_linkedin_as_before(); self.d.execute(sql); closer.run(self.d, DAY) if "country" in sql else None; self.assertEqual(writer.fuller(self.d), 0)
                self.d.execute("update people set country = 'United Kingdom'"); self.d.execute("delete from ways"); closer.run(self.d, DAY)

    def test_without_an_address_linkedin_is_left(self):
        self.write(); approver.texts(self.d, DAY); self.assertEqual(desk.act(self.d, {"do": "only_linkedin"}, DAY), ("", "/messages")); approver.texts(self.d, DAY)
        self.assertEqual((self.m()["route"], self.m()["state"], len(linkedin.queue(self.d, DAY)), self.page()["tabs"]["No address"]), ("linkedin", "approved", 1, 0)); self.assertEqual(self.write()["written"], 0); self.assertEqual(self.asked, [])
        self.assertTrue(desk.act(self.d, {"do": "only_linkedin"}, DAY)[0])

