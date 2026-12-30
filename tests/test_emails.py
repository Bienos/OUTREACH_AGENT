"""The file for finding email addresses: who is in it, and what happens when it comes back."""
import csv
import gzip
import io
import json

import openpyxl

from agents import closer, emails, guard, leads
from engine import company, import_people

from . import test_lead_sheet, test_messages
from .test_agents import DAY


class Finding(test_messages.Base):
    def setUp(self):
        super().setUp(); self.d.execute("update people set email = '', email_state = 'Missing'"); closer.run(self.d, DAY)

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
