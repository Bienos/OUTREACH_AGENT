import base64
import csv
import gzip
import io
import pathlib
import tempfile
import unittest

import openpyxl

from agents import leads, store
from engine import company, import_people, lead_sheet

HEAD = ["Contact ID", "Account ID", "First name", "Last name", "Job title", "Persona", "Seniority", "Contact country", "LinkedIn URL", "Work email", "Email status", "Email verification (auto)", "Employer check (export 21 Dec)", "Notes"]
ANNA = ["C1", "A1", "Anna", "Reed", "Chief Technology Officer", "C-Level Technology", "C-Level", "Norway", "https://linkedin.com/in/anna-reed", "a@n.example", "Verified", "", "", "x"]


class LeadSheet(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.dir = pathlib.Path(t.name)

    def but(self, **k): return [k.get(h.split(" (")[0].replace(" ", "_"), v) for h, v in zip(HEAD, ANNA)]

    def make(self, *rows, head=HEAD, tab="LEADS"):
        b = openpyxl.Workbook(); b.active.title = "Read me"; s = b.create_sheet(tab)
        for r in (["Lead database"], head, *rows): s.append(r)
        b.save(self.dir / "leads.xlsx")

    def run_it(self): return lead_sheet.run(str(self.dir / "leads.xlsx"), str(self.dir), say=lambda *a: None)

    def test_from_the_sheet_to_the_company_page(self):
        self.make(ANNA, self.but(Contact_ID="C2", First_name="Bo", Employer_check="Check employer: signals conflict"), self.but(Contact_ID="C3", First_name="Cy", Email_verification="Clay: do not send"),
                  self.but(Contact_ID="C4", First_name="Di", Email_status="Invalid"), self.but(Contact_ID=None), [None] * 14, self.but(Contact_ID="C5", First_name="Ed", Job_title="Software Engineer", Seniority="Individual Contributor"))
        self.assertEqual(self.run_it(), {"rows read": 6, "left out, no Contact ID or Account ID": 1, "people": 5, "of them: don't write": 1})
        d = store.connect(":memory:"); self.addCleanup(d.close)
        d.execute("insert into accounts(id, name) values ('A1', 'Northmoor Bank')")
        import_people.run(d, str(self.dir), say=lambda *a: None)
        self.assertEqual({r["first"]: (r["email"], r["may_write"]) for r in d.execute("select * from people")}, {"Anna": ("a@n.example", "yes"), "Bo": ("a@n.example", "no"), "Cy": ("", "yes"), "Di": ("", "yes"), "Ed": ("a@n.example", "yes")})
        self.assertEqual(company.one(d, "A1")["know"], 5)

    def test_it_stops_when_something_is_not_as_expected(self):
        self.make(ANNA, tab="Other")
        with self.assertRaisesRegex(SystemExit, "Read me, Other"): self.run_it()
        self.make(ANNA, head=[h for h in HEAD if not h.startswith("Employer")])
        with self.assertRaisesRegex(SystemExit, "Employer check"): self.run_it()
        self.assertFalse((self.dir / "people.csv").exists())

    def sheet(self, *rows):
        f = io.StringIO(); csv.writer(f).writerows([HEAD, *([x or "" for x in r] for r in rows)]); return f.getvalue().encode()

    def test_a_csv_dropped_on_the_website_is_loaded_by_the_next_run(self):
        d = store.connect(":memory:"); self.addCleanup(d.close); quiet = lambda *a: None
        d.execute("insert into accounts(id, name) values ('A1', 'Northmoor Bank')")
        self.assertEqual(leads.run(d, quiet), {"lead database": "no new file"})
        self.assertIn("Contact ID", leads.take(d, b"a,b\n1,2")); self.assertIn("Contact ID", leads.take(d, b"\x1f\x8bbroken")); self.assertEqual(d.execute("select count(*) from uploads").fetchone()[0], 0)
        self.assertEqual(leads.take(d, self.sheet(ANNA)), ""); self.assertEqual(leads.take(d, gzip.compress(self.sheet(ANNA, self.but(Contact_ID="C2", First_name="Bo", Account_ID="A9"), self.but(Contact_ID="C3", First_name="Cy", Work_email="", Email_status="Missing")))), "")
        self.assertEqual(leads.run(d, quiet)["saved"], 2); a = leads.about(d); self.assertEqual({k: a[k] for k in ("people", "emails", "verified", "companies")}, {"people": 2, "emails": 1, "verified": 1, "companies": 1})
        self.assertEqual([f["state"] for f in a["files"]], ["done", "replaced"]); self.assertIn("1: the company is not in the database", a["files"][0]["say"]); self.assertEqual({r[0] for r in d.execute("select data from uploads")}, {""})
        self.make(ANNA, self.but(Contact_ID="C4", First_name="Di")); self.assertEqual(leads.take(d, (self.dir / "leads.xlsx").read_bytes()), ""); leads.run(d, quiet); self.assertEqual(leads.about(d)["people"], 3)
        d.execute("insert into uploads(kind, data) values ('csv', ?)", (base64.b64encode(b"Contact ID,x\n1,2").decode(),)); self.assertEqual(leads.run(d, quiet)["lead database"], "failed"); self.assertEqual(leads.about(d)["people"], 3)

    def test_a_newer_file_does_not_undo_what_we_learned(self):
        d = store.connect(":memory:"); self.addCleanup(d.close); quiet = lambda *a: None
        d.execute("insert into accounts(id, name) values ('A1', 'Northmoor Bank')")
        four = [self.but(Contact_ID=f"C{n}", First_name=x) for n, x in enumerate(("Anna", "Bo", "Cy", "Di"), 1)]
        load = lambda *rows: (leads.take(d, self.sheet(*rows)), leads.run(d, quiet))[1]; load(*four)
        d.execute("update people set may_write = 'no', why_not = 'Must not be contacted' where id = 'C1'"); d.execute("update people set may_write = 'no', why_not = ? where id = 'C2'", (lead_sheet.DOUBT,)); d.execute("update people set email = '', email_state = 'Bounced' where id = 'C3'")
        out = load(*four[:3]); got = {r["id"]: (r["may_write"], r["why_not"], r["email"], r["email_state"]) for r in d.execute("select * from people")}
        self.assertEqual(got, {"C1": ("no", "Must not be contacted", "a@n.example", "Verified"), "C2": ("yes", "", "a@n.example", "Verified"), "C3": ("yes", "", "", "Bounced"), "C4": ("yes", "", "a@n.example", "Verified")})
        self.assertEqual(out["skipped"], {"still not to be written to, as before": 1, "address left out, it bounced": 1})

    def test_a_file_that_is_there_is_not_lost(self):
        self.make(ANNA); self.run_it(); before = (self.dir / "people.csv").read_text()
        with self.assertRaisesRegex(SystemExit, "already there"): self.run_it()
        self.assertEqual((self.dir / "people.csv").read_text(), before)


if __name__ == "__main__":
    unittest.main()
