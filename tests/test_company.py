import csv
import datetime as dt
import os
import pathlib
import tempfile
import unittest

from starlette.testclient import TestClient

from agents import store
from engine import committee, company, example, import_people
from web import app as site

DAY = dt.date(2026, 12, 29)


def empty():
    d = store.connect(os.environ.get("TEST_DATABASE_URL") or ":memory:")
    if os.environ.get("TEST_DATABASE_URL"):
        d.execute("truncate " + ", ".join(store.TABLES) + " restart identity")
    return d


def filled():
    d = empty()
    example.fill(d, DAY)
    return d


def n(d, table): return d.execute(f"select count(*) from {table}").fetchone()[0]


class Example(unittest.TestCase):
    def setUp(self):
        self.d = filled()
        self.addCleanup(self.d.close)

    def see(self, i): return company.one(self.d, i, DAY)
    def person(self, i, role): return [p["name"] for s in self.see(i)["seats"] if s["id"] == role for p in s["people"]]

    def test_every_case_has_its_state(self):
        want = {"E01": "Ready", "E02": "Ready", "E03": "One step missing", "E04": "No signal yet", "E06": "Ask first", "E07": "Not now", "E08": "Ask first", "E09": "In lemlist", "E10": "Wait", "E11": "Ready", "E12": "Tender"}
        got = {r["account_id"]: r["state"] for r in self.d.execute("select account_id, state from lines")}
        self.assertEqual({k: got[k] for k in want}, want)
        self.assertEqual({k: self.see(k)["state"] for k in want}, want)

    def test_the_large_company(self):
        c = self.see("E02")
        self.assertEqual((c["signals"], c["know"], len(c["newest"])), (41, 276, 5))

    def test_the_parts_add_up_and_nothing_unknown_is_a_zero(self):
        c = self.see("E01")
        self.assertEqual(c["score"], sum(p["points"] for p in c["parts"]))
        self.assertEqual([p["max"] for p in c["parts"]], [50, 20, 30])
        self.assertIsNone(self.see("E04")["score"])
        self.assertEqual([k["say"] for k in self.see("E04")["known"]], [""] * 5)

    def test_nobody_found_says_whom_to_look_for(self):
        c = self.see("E03")
        self.assertEqual((c["step"]["say"], [len(s["people"]) for s in c["seats"]]), ("Find the person", [0] * 5))
        self.assertTrue(all(s["look_for"] for s in c["seats"]))
        self.assertIsNone(c["parts"][2]["points"])

    def test_a_person_we_must_not_write_to_is_seen_but_never_suggested(self):
        c = self.see("E11")
        self.assertEqual(c["write_to"]["name"], "Mads Kjærgaard-Tarnhelm")
        self.assertEqual([(p["name"], p["stop"]) for p in c["seats"][0]["people"]], [("Astrid Højbjerg", True)])
        self.assertIn("Don’t write to Astrid Højbjerg.", c["watch"])

    def test_the_block_list_counts_too(self):
        import_people.load(self.d, {"blocks": [{"email": "", "linkedin": "https://uk.linkedin.com/in/invented-example-1/", "kind": "", "value": "", "note": "", "source": ""}]})
        self.assertNotEqual(self.see("E01")["write_to"]["name"], "Edda Fennimore")

    def test_only_the_blocked_person_is_there(self):
        self.d.execute("update people set may_write = 'no' where account_id = 'E10'")
        c = self.see("E10")
        self.assertIsNone(c["write_to"])
        self.assertEqual([p["stop"] for p in c["seats"][1]["people"]], [True])

    def test_a_wrong_signal_stays_and_no_longer_counts(self):
        before = self.see("E01")
        self.d.execute("insert into signal_reviews(signal_id, answer) values (1, 'wrong company')")
        after = self.see("E01")
        self.assertEqual(after["signals"], before["signals"])
        self.assertLess(after["score"], before["score"])
        self.assertNotEqual(after["why"]["text"], before["why"]["text"])
        self.d.execute("delete from signal_reviews where signal_id = 1")
        self.assertEqual(self.see("E01")["score"], before["score"])

    def test_no_date_and_a_date_in_the_future(self):
        c = self.see("E05")
        self.assertEqual({s["short"]: (s["date"], s["standing"]) for s in c["newest"]}, {"New platform planned": ("2027-02-27", "Check the date"), "Open supplier list": ("", "")})
        self.assertEqual(company.companies(self.d, {"q": "zolta"}, DAY)["rows"][0]["new_at"], "")

    def test_the_list(self):
        see = lambda **q: company.companies(self.d, q, DAY)
        ids = lambda **q: {r["account_id"] for r in see(**q)["rows"]}
        first = see()
        self.assertEqual((first["found"], first["ready"]), (11, 4))
        self.assertEqual([r["score"] for r in first["rows"]], sorted((r["score"] for r in first["rows"]), reverse=True))
        self.assertEqual((ids(q="skovlund"), ids(q="LODZ"), ids(q="strassen"), ids(q="vsh")), ({"E04"}, {"E05"}, {"E12"}, {"E12"}))
        self.assertEqual(ids(q="Edda Fennimore") & {"E01"}, {"E01"})
        self.assertEqual((ids(q="%"), ids(q="_"), ids(q="' or 1=1 --")), (set(), set(), set()))
        self.assertEqual((ids(committee="nobody"), ids(state="Tender"), ids(kind="join"), ids(committee="complete")), ({"E03"}, {"E12"}, {"E08"}, {"E01", "E02"}))
        self.assertNotIn("E05", ids(new="1")); self.assertIn("E01", ids(new="1"))
        self.assertEqual([see(page=p)["page"] for p in ("0", "-1", "²", "999")], [1] * 4)
        self.assertEqual(see(sort="nonsense; drop table lines")["sort"], "score")

    def test_the_lines_follow_a_change(self):
        self.assertEqual(company.refresh(self.d, today=DAY), 0)
        self.d.execute("insert into contacts(account_id, kind, what) values ('E01', 'client', '')")
        self.assertEqual(company.refresh(self.d, "E01", DAY), 1)
        self.assertEqual(self.d.execute("select state from lines where account_id = 'E01'").fetchone()[0], "Not now")

    def test_only_web_links_can_be_opened(self):
        self.assertEqual([company.web(x) for x in ("javascript:alert(1)", "data:text/html,x", "https://a.example/x", "", "see https://a.example/y")], ["", "", "https://a.example/x", "", "https://a.example/y"])


class Committee(unittest.TestCase):
    def man(self, i, title, **k): return {"id": i, "first": "Anna", "last": i, "title": title, "country": "", "linkedin": "x", **k}
    def go(self, who, first=None, picks=()): return {s["id"]: [p["id"] for p in s["people"]] for s in committee.seats(who, first, [{"state": "in", **p} for p in picks])}

    def test_the_rules(self):
        who = [self.man("cfo", "Chief Financial Officer"), self.man("cio", "CIO"), self.man("steel", "Head of Direct Material Procurement"), self.man("buyer", "Head of IT Procurement"), self.man("ciso", "CISO"), self.man("help", "Assistant to the CTO")] + [self.man(f"e{i}", "Engineering Manager") for i in range(5)]
        self.assertEqual(self.go(who, who[6]), {"budget": ["cio"], "problem": ["e0"], "suppliers": ["buyer"], "security": ["ciso"], "shapes": ["e1", "e2", "e3"]})

    def test_one_person_can_hold_two_roles(self):
        cto = self.man("cto", "Chief Technology Officer")
        self.assertEqual({k: v for k, v in self.go([cto], cto).items() if v}, {"budget": ["cto"], "problem": ["cto"]})
        self.assertEqual([r["roles"] for r in company._short(committee.seats([cto], cto, []))][0], ["Holds the budget", "Has the problem"])

    def test_the_choice_of_pat_wins(self):
        who = [self.man("cio", "CIO"), self.man("cto", "CTO"), self.man("odd", "Head of Gardens")]
        self.assertEqual(self.go(who, picks=[dict(person="odd", role="budget")])["budget"], ["odd"])
        self.assertEqual(self.go(who, picks=[dict(person="cio", role="budget", state="out")])["budget"], ["cto"])
        self.assertEqual(self.go(who, who[0], [dict(person="cio", role="", state="left")]), {"budget": ["cto"], "problem": [], "suppliers": [], "security": [], "shapes": []})


class Import(unittest.TestCase):
    PEOPLE = [["Account ID", "First name", "Last name", "Job title", "LinkedIn", "Email", "Email state", "may_write", "Shoe size"], ["A1", "Łucja", "Reed", "CTO", "linkedin.com/in/x-reed", "L@A.example", "verified", "yes", "38"], ["A1", "Łucja", "Reed", "CTO", "https://www.linkedin.com/in/x-reed/", "", "", "no", ""], ["ZZ", "Bo", "Gone", "CIO", "", "", "", "yes", ""]]

    def setUp(self):
        self.d = empty(); self.addCleanup(self.d.close)
        self.d.execute("insert into accounts(id, name) values ('A1', 'Northmoor Bank'), ('A2', 'Elmtree')")
        self.d.execute("insert into signals(id, account_id, signal, title) values (1, 'A1', 'Open tender', 'x'), (2, 'A2', 'Open tender', 'y')")
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.dir = pathlib.Path(t.name)
        self.write("people", self.PEOPLE)
        self.write("contact_history", [["account_id", "kind", "date", "what", "source"], ["A1", "written", "2026-12-01", "", ""], ["A1", "Open deal", "", "Team", "Pipedrive"], ["ZZ", "client", "", "", ""]])
        self.write("do_not_contact", [["email", "linkedin"], ["Stop@a.example", ""], ["", ""], ["", "https://de.linkedin.com/in/Stop-Me/?x=1"]])
        self.write("signal_details", [["db_signal_id", "account_id", "category", "use"], ["1", "A1", "Hiring", "Closed"], ["2", "A1", "Hiring", "Yes"], ["9", "A1", "", ""]])

    def write(self, name, rows):
        with open(self.dir / f"{name}.csv", "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(rows)

    def run_it(self): return import_people.run(self.d, str(self.dir), say=lambda *a: None)

    def test_what_comes_in_and_what_is_skipped(self):
        r = self.run_it()
        self.assertEqual({k: v["saved"] for k, v in r.items()}, {"people": 1, "blocks": 2, "contacts": 2, "signal_details": 1})
        self.assertEqual(r["people"]["skipped"], {"the same person twice": 1, "the company is not in the database": 1})
        self.assertEqual(r["signal_details"]["skipped"], {"the signal belongs to another company in the database": 1, "the signal is not in the database": 1})
        p = dict(self.d.execute("select * from people").fetchone())
        self.assertEqual((p["linkedin"], p["email"], p["email_state"], p["may_write"], p["search"]), ("https://linkedin.com/in/x-reed", "l@a.example", "Verified", "no", "lucja reed"))
        self.assertEqual({x[0] for x in self.d.execute("select value from blocks")}, {"stop@a.example", "stop-me"})

    def test_twice_makes_no_doubles_and_keeps_what_pat_chose(self):
        self.run_it()
        self.d.execute("insert into committee(account_id, person, role, chosen_by) values ('A1', 'A1:x-reed', 'budget', 'Pat')")
        self.d.execute("insert into signal_reviews(signal_id, answer) values (1, 'right')")
        count = lambda: [n(self.d, t) for t in ("people", "blocks", "contacts", "signal_details", "committee", "signal_reviews")]
        before = count(); self.run_it()
        self.assertEqual((count(), before), (before, [1, 2, 2, 1, 1, 1]))

    def test_a_closed_deal_goes_and_an_old_message_stays(self):
        self.run_it()
        self.write("contact_history", [["account_id", "kind", "date"], ["A2", "client", ""]]); self.run_it()
        self.assertEqual({(r[0], r[1]) for r in self.d.execute("select account_id, kind from contacts")}, {("A1", "written"), ("A2", "client")})

    def test_what_we_do_not_understand_stops_everything(self):
        self.write("contact_history", [["account_id", "kind"], ["A1", "blorp"]])
        with self.assertRaisesRegex(SystemExit, "blorp"): self.run_it()
        self.write("contact_history", [["account_id", "date"], ["A1", ""]])
        with self.assertRaisesRegex(SystemExit, "no column for kind"): self.run_it()
        self.assertEqual(n(self.d, "people"), 0)


class Pages(unittest.TestCase):
    def setUp(self):
        where = os.environ.get("TEST_DATABASE_URL")
        if not where:
            t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
            where = t.name + "/x.db"
            d = store.connect(where); example.fill(d, DAY); d.close()
        else:
            filled().close()
        self.web = TestClient(site.make(where, lambda: DAY), base_url="http://127.0.0.1")

    def test_every_page_opens(self):
        self.assertIn("4 companies are ready to write to", self.web.get("/").text)
        for i in range(1, 13):
            r = self.web.get(f"/companies/E{i:02d}")
            self.assertEqual(r.status_code, 200)
            for word in ("account_id", "None", "null", "enrichment"):
                self.assertNotIn(f">{word}<", r.text)
        self.assertEqual(self.web.get("/companies/nobody").status_code, 404)
        self.assertEqual(self.web.get("/companies?page=x&state=%3Cb%3E&sort=;&new=1&q=%25").status_code, 200)
        self.assertEqual([self.web.get(p).status_code for p in ("/assets/brand.css", "/assets/logo-white.svg", "/static/app.css", "/assets/..%2f..%2frun.py")], [200, 200, 200, 404])

    def test_a_headline_cannot_run(self):
        for path in ("/companies", "/companies/E12"):
            r = self.web.get(path)
            self.assertNotIn("<script>alert", r.text); self.assertIn("&lt;script&gt;alert", r.text)
            self.assertIn("script-src 'self'", r.headers["content-security-policy"])

    def test_a_strange_address_does_not_reach_it(self):
        self.assertEqual(self.web.get("/companies", headers={"host": "bad.example"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
