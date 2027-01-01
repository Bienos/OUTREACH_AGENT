"""New finds go into the global lead database. The sheet here is a pretend one with invented companies: formulas in row 2, tick boxes far below the last row, and lists of allowed words."""
import json
import re
import unittest
from unittest import mock

from agents import closer, leads, sheet
from engine import company, import_people

from .test_agents import DAY, db, feed, go

HEADS = {"ACCOUNTS": ["Account ID", "Company", "Website / domain", "Country", "Region (auto)", "Sector", "Employees", "Eligibility (auto)", "Account source URL", "Last researched", "Research notes"],
         "LEADS": ["Contact ID", "Account ID", "Company (auto)", "First name", "Last name", "Job title", "Persona", "Seniority", "Contact country", "LinkedIn URL", "Work email", "Email status", "Send to Clay"],
         "BUYING SIGNALS": ["Signal ID", "Account ID", "Company (auto)", "Signal type", "Observed fact", "Publication date", "Source URL", "Confidence", "Relevant persona", "Status"],
         "TAXONOMY": ["Country", "Sector", "Persona", "Seniority", "Signal type", "Email status"]}


class Book:
    """The questions of sheet.Google, on lists. It refuses to write into a cell that has something in it."""
    def __init__(self, ends=100):
        self.t = {n: [list(h)] for n, h in HEADS.items()}; self.rows = {n: 120 for n in HEADS}; self.puts, self.longer_by, self.fail = [], 0, None
        self.t["ACCOUNTS"] += [["A00001", "Northmoor Bank plc", "https://northmoor.example", "United Kingdom", "", "Banking", 9000, f"=ARRAYFORMULA(IF(A2:A{ends}=\"\",\"\",1))"]]
        self.t["LEADS"] += [["C00007", "A00001", f"=ARRAYFORMULA(IF(B2:B{ends}=\"\",\"\",1))", "Ola", "Berg", "CTO", "", "", "", "https://linkedin.com/in/ola", "", "", False], *([None] * 12 + [False] for _ in range(60))]
        self.t["BUYING SIGNALS"] += [["S00001", "A00001", f"=ARRAYFORMULA(IF(B2:B{ends}=\"\",\"\",1))", "Other", "x", 1, "https://paper.example/old"]]
        self.t["TAXONOMY"] += [["United Kingdom", "Banking", "C-Level Technology", "C-Level", "Platform modernisation", "Missing"], ["Norway", "Payments", "Other / Review", "Other / Review", "Other", "Verified"]]
    def sizes(self): return {n: (i, self.rows[n]) for i, n in enumerate(self.t)}
    def longer(self, number, rows): self.rows[list(self.t)[number]] += rows; self.longer_by += rows
    def get(self, ranges, formulas=False):
        out = []
        for x in ranges:
            tab, a, r1, b, r2 = re.fullmatch(r"'(.+)'!([A-Z]*)(\d+):([A-Z]*)(\d*)", x).groups(); n = lambda c: sum((ord(k) - 64) * 26 ** i for i, k in enumerate(reversed(c))) - 1
            rows = [r[n(a) if a else 0:n(b) + 1 if b else None] for r in self.t[tab][int(r1) - 1:int(r2) if r2 else None]]
            rows = [r if any(v not in (None, "") for v in r) else [] for r in rows]
            while rows and not rows[-1]: rows.pop()                                              # Google leaves out empty rows at the end
            out.append(rows)
        return out
    def put(self, area, rows):
        if self.fail == area.split("'")[1]: raise RuntimeError("Google answered 500")
        tab, first = re.match(r"'(.+)'!A(\d+)", area).groups(); self.puts.append(tab)
        for i, new in enumerate(rows, int(first) - 1):
            while len(self.t[tab]) <= i: self.t[tab].append([])
            old = self.t[tab][i]; old += [None] * (len(HEADS[tab]) - len(old))
            for c, v in enumerate(new):
                if v is not None: assert old[c] in (None, ""), (area, old[c]); old[c] = v
    def found(self, tab, start): return [dict(zip(HEADS[tab], r)) for r in self.t[tab][start:] if r and r[0]]


class Sheet(unittest.TestCase):
    def setUp(self):
        self.d, self.b = db(), Book(); self.addCleanup(self.d.close)
        self.d.execute("delete from accounts where id not in ('A1', 'A2')"); self.d.execute("insert into accounts(id, name, country, sector, people, website, origin) values ('N00001', 'Tarnhelm Pay Ltd', 'United Kingdom', 'Banking', 6000, 'https://tarnhelm.example', 'found by the Searcher')")
        self.signal("N00001", "Tarnhelm Pay replaces its core payment system", "https://paper.example/1"); self.person("found:edda", "Edda", "Fenn")

    def signal(self, a, title, link, short="Replacing an old system"):
        self.d.execute("insert into signals(account_id, signal, title, proof, link, published, source_id, how, sure, fits) values (?,?,?,'We will retire the old system.',?,'2026-12-28','news','x','certain','yes')", (a, short, title, link))

    def person(self, i, first, last, a="N00001", title="Chief Technology Officer"):
        self.d.execute("insert into people(id, account_id, first, last, title, team, level, country, linkedin) values (?,?,?,?,?,'C-Level Technology','C-Level','United Kingdom',?)", (i, a, first, last, title, f"https://www.linkedin.com/in/{i.split(':')[-1]}"))
        self.d.execute("insert into found_people(person_id, source) values (?, 'lemlist’s people database')", (i,))

    def run_it(self): closer.run(self.d, DAY); return sheet.run(self.d, DAY, self.b, {})
    def state(self): return {(r["tab"], r["ours"]): (r["theirs"], r["state"]) for r in self.d.execute("select * from sheet_rows")}

    def test_a_new_company_goes_in_with_its_people_and_signals(self):
        self.assertEqual(self.run_it(), {"companies added": 1, "people added": 1, "signals added": 1}); self.assertEqual(self.b.puts, ["ACCOUNTS", "LEADS", "BUYING SIGNALS"])
        a, p, s = self.b.found("ACCOUNTS", 2)[0], self.b.found("LEADS", 2)[0], self.b.found("BUYING SIGNALS", 2)[0]
        self.assertEqual([a[k] for k in ("Account ID", "Company", "Country", "Sector", "Employees", "Eligibility (auto)", "Last researched")], ["A00002", "Tarnhelm Pay Ltd", "United Kingdom", "Banking", 6000, None, 46385])
        self.assertEqual([p[k] for k in ("Contact ID", "Account ID", "Company (auto)", "First name", "Persona", "Email status", "Send to Clay")], ["C00008", "A00002", None, "Edda", "C-Level Technology", "Missing", False])       # right below the last person, not below the tick boxes
        self.assertEqual([s[k] for k in ("Signal ID", "Account ID", "Signal type", "Publication date", "Source URL", "Confidence", "Status")], ["S00002", "A00002", "Platform modernisation", 46384, "https://paper.example/1", "High", "New"]); self.assertIn("“We will retire the old system.”", s["Observed fact"])
        self.assertEqual(self.run_it(), {"sheet": "nothing new"}); self.assertEqual(len(self.b.puts), 3); a = leads.about(self.d)["sheet"]; self.assertEqual((a["state"], a["accounts"], a["leads"], a["signals"]), ("good", 1, 1, 1))

    def test_a_number_is_never_given_twice(self):
        self.run_it(); self.b.t["ACCOUNTS"] = self.b.t["ACCOUNTS"][:2]; self.b.t["BUYING SIGNALS"] = self.b.t["BUYING SIGNALS"][:2]          # somebody deleted the last rows
        self.d.execute("insert into accounts(id, name, country, sector, people, website, origin) values ('N00002', 'Quillfeather Bank', 'United Kingdom', 'Banking', 7000, 'https://quillfeather.example', 'found by the Searcher')"); self.signal("N00002", "Quillfeather replaces its core system", "https://paper.example/2")
        self.run_it(); self.assertEqual([(r["Account ID"], r["Company"]) for r in self.b.found("ACCOUNTS", 2)], [("A00003", "Quillfeather Bank")]); self.assertEqual(self.b.found("BUYING SIGNALS", 2)[0]["Signal ID"], "S00003")

    def test_nothing_goes_under_the_name_of_another_company(self):
        self.run_it(); self.b.t["ACCOUNTS"][2][1:3] = ["Quillfeather Bank", "https://quillfeather.example"]; self.signal("N00001", "Tarnhelm Pay buys a new platform", "https://paper.example/3")
        self.assertEqual(self.run_it(), {"companies whose number belongs to another one now": 1}); self.assertEqual(len(self.b.found("BUYING SIGNALS", 2)), 1)

    def test_two_facts_from_one_page_are_two_rows(self):
        self.signal("N00001", "Tarnhelm Pay has a new CTO", "https://paper.example/1", "New technology leader"); self.run_it(); self.assertEqual(len(self.b.found("BUYING SIGNALS", 2)), 2)

    def test_two_entries_of_one_company_give_one_row(self):
        self.d.execute("insert into accounts(id, name, country, sector, people, website, origin) values ('N00002', 'Tarnhelm Pay', 'United Kingdom', 'Banking', 6000, 'https://tarnhelm.example', 'found by the Searcher')"); self.signal("N00002", "Tarnhelm buys a bank", "https://paper.example/4")
        self.run_it(); self.assertEqual(len(self.b.found("ACCOUNTS", 2)), 1); self.assertEqual({r["Account ID"] for r in self.b.found("BUYING SIGNALS", 2)}, {"A00002"})

    def test_what_is_there_is_not_added_twice(self):
        self.b.t["ACCOUNTS"].append(["A00005", "Tarnhelm Pay", "", "United Kingdom"]); self.b.t["LEADS"][2] = ["C00009", "A00005", None, "Edda", "Fenn", None, None, None, None, "https://uk.linkedin.com/in/edda/"]
        self.assertEqual(self.run_it(), {"signals added": 1}); self.assertEqual(self.b.puts, ["BUYING SIGNALS"]); self.assertEqual(self.b.found("BUYING SIGNALS", 2)[0]["Account ID"], "A00005")
        self.assertEqual(self.state()[("accounts", "N00001")], ("A00005", "known")); self.assertEqual(self.state()[("leads", "found:edda")], ("C00009", "known"))

    def test_a_maybe_is_left_for_a_person(self):
        self.b.t["ACCOUNTS"].append(["A00005", "Another name", "https://www.tarnhelm.example/", "Norway"])
        self.assertEqual(self.run_it(), {"companies not sure": 1}); self.assertEqual((self.b.puts, self.state()), ([], {})); self.assertIn("Tarnhelm Pay Ltd", leads.about(self.d)["sheet"]["say"])

    def test_only_what_is_marked_as_wrong_stays_out(self):
        self.d.execute("insert into signal_reviews(signal_id, answer) select id, 'wrong company' from signals"); self.assertEqual(self.run_it(), {"sheet": "nothing new"}); self.assertEqual(self.b.puts, [])

    def test_all_signals_go_in_but_people_only_where_we_may_write_soon(self):
        for change in ("update accounts set people = 40 where id = 'N00001'", "update signals set signal = 'Open tender'", "update signals set published = '2026-01-05'", "update accounts set country = 'France' where id = 'N00001'; update signals set signal = 'Open tender'"):
            self.setUp()
            for c in change.split("; "): self.d.execute(c)
            self.assertEqual(self.run_it(), {"companies added": 1, "signals added": 1}, change)
        self.setUp(); self.d.execute("update accounts set people = 40 where id = 'N00001'"); self.run_it(); self.assertIn("Not for us today: ", self.b.found("ACCOUNTS", 2)[0]["Research notes"])
        for i in range(8): self.signal("N00001", f"Tarnhelm Pay replaces system {i}", f"https://paper.example/more{i}")
        self.assertEqual(self.run_it(), {"signals added": 8})                                       # no limit for one company

    def test_a_lead_outside_the_main_group_goes_in_with_the_reason(self):
        self.d.execute("update accounts set country = 'France' where id = 'N00001'"); self.assertEqual(self.run_it(), {"companies added": 1, "people added": 1, "signals added": 1}); a = self.b.found("ACCOUNTS", 2)[0]
        self.assertIn(a["Country"], (None, "")); self.assertIn("outside the main group: France is not one of our main countries.", a["Research notes"]); self.assertIn("Country: France.", a["Research notes"])      # the list of the sheet has no France

    def test_signals_from_the_list_that_pat_brought(self):
        self.d.execute("update signals set source_id = null, how = 'Your sheet'"); self.d.execute("update accounts set origin = 'signal sheet' where id = 'N00001'"); self.assertEqual(self.run_it()["signals added"], 1); self.assertEqual(self.b.found("BUYING SIGNALS", 2)[0]["Status"], "Needs verification")
        self.setUp(); self.d.execute("update signals set source_id = null"); self.d.execute("update accounts set origin = 'lead database' where id = 'N00001'"); self.assertEqual(self.run_it(), {"companies not sure": 1}); self.assertEqual(self.b.puts, [])      # somebody took this company out of the sheet

    def test_people_at_a_ready_company_go_in_wherever_the_reason_came_from(self):
        self.b.t["ACCOUNTS"].append(["N00001", "Tarnhelm Pay Ltd", "https://tarnhelm.example", "United Kingdom"]); self.d.execute("update signals set source_id = null"); self.d.execute("update accounts set origin = 'lead database' where id = 'N00001'"); closer.run(self.d, DAY)
        for state, people in (("Not now", 0), ("Ready", 1)):
            real = company.work_out
            with mock.patch.object(company, "work_out", lambda *a: (lambda w: {**w, "line": {**w["line"], "state": state}})(real(*a))): x = sheet.wanted(self.d, DAY)
            self.assertEqual([len(c["people"]) for c in x], [people], state)

    def test_the_main_group_has_no_such_note(self):
        self.run_it(); self.assertNotIn("main group", self.b.found("ACCOUNTS", 2)[0]["Research notes"])

    def test_people_we_must_not_write_to_stay_out(self):
        self.d.execute("update people set may_write = 'no'"); self.assertEqual(self.run_it(), {"companies added": 1, "signals added": 1})

    def test_nothing_goes_below_the_end_of_the_formulas(self):
        self.b = Book(ends=2); self.b.t["ACCOUNTS"][1][7] = "=ARRAYFORMULA(A2:A)"; self.b.t["BUYING SIGNALS"][1][2] = "=ARRAYFORMULA(IF(B2:B3=\"\",1))"; self.signal("N00001", "Tarnhelm Pay moves its billing to the cloud", "https://paper.example/2", "Move to the cloud")
        self.assertEqual(self.run_it(), {"companies added": 1, "signals added": 1, "rows without room in LEADS": 1, "rows without room in BUYING SIGNALS": 1}); self.assertIn("LEADS end at row 2", leads.about(self.d)["sheet"]["say"])
        self.b.t["LEADS"][1][2] = self.b.t["BUYING SIGNALS"][1][2] = "=ARRAYFORMULA(IF(B2:B=\"\",\"\",VLOOKUP(B2:B,ACCOUNTS!A2:N2,2,FALSE)))"; self.assertEqual(self.run_it(), {"people added": 1, "signals added": 1})                              # they go in as soon as there is room

    def test_a_full_tab_gets_more_rows(self):
        self.b = Book(ends=""); self.b.rows["ACCOUNTS"] = 2; self.run_it(); self.assertEqual(self.b.longer_by, 501); self.assertEqual(len(self.b.found("ACCOUNTS", 2)), 1)

    def test_a_run_that_broke_is_finished_by_the_next_one(self):
        self.b.fail = "LEADS"; self.assertEqual(self.run_it(), {"tries again": 1}); self.assertEqual(self.b.puts, ["ACCOUNTS"]); self.assertIsNotNone(self.d.execute("select ended from runs where agent = 'sheet'").fetchone()[0])
        self.b.fail = None; self.assertEqual(self.run_it(), {"people added": 1, "signals added": 1}); self.assertEqual([len(self.b.found(t, 2)) for t in ("ACCOUNTS", "LEADS", "BUYING SIGNALS")], [1, 1, 1]); self.assertEqual({s for _, s in self.state().values()}, {"added"})

    def test_a_row_of_somebody_else_with_the_same_id_is_not_taken_for_ours(self):
        self.d.execute("insert into sheet_rows(tab, ours, theirs, state) values ('accounts', 'N00001', 'A00002', 'writing')"); self.b.t["ACCOUNTS"].append(["A00002", "Somebody else", "", "Norway"])
        self.assertEqual(self.run_it()["companies added"], 1); self.assertEqual(self.state()[("accounts", "N00001")], ("A00003", "added"))

    def test_rows_typed_at_the_same_moment_are_never_written_over(self):
        self.d.execute("select 1"); real = self.b.get; seen = []
        def get(ranges, formulas=False):
            if ranges[0] == "'ACCOUNTS'!A3:A3": seen.append(1); self.b.t["ACCOUNTS"].append(["A00002", "Typed just now"])
            return real(ranges, formulas)
        with mock.patch.object(self.b, "get", get): self.assertEqual(self.run_it(), {"tries again": 1})
        self.assertEqual((seen, self.b.puts), ([1], [])); self.assertEqual(self.run_it()["companies added"], 1); self.assertEqual([r["Company"] for r in self.b.found("ACCOUNTS", 2)], ["Typed just now", "Tarnhelm Pay Ltd"])

    def test_a_company_that_was_taken_out_does_not_come_back(self):
        self.run_it(); self.b.t["ACCOUNTS"].pop(); self.signal("N00001", "Tarnhelm Pay moves its billing to the cloud", "https://paper.example/2", "Move to the cloud")
        self.assertEqual(self.run_it(), {"companies that are gone from the sheet": 1}); self.assertEqual(len(self.b.puts), 3)

    def test_a_tab_that_changed_stops_everything(self):
        self.b.t["LEADS"][0][3] = "Vorname"; self.assertEqual(self.run_it(), {"stopped": 1}); self.assertEqual((self.b.puts, self.state()), ([], {})); self.assertIn("First name", leads.about(self.d)["sheet"]["say"])

    def test_the_people_come_back_to_the_right_company(self):
        self.run_it(); row = {f: "" for f in import_people.CFG["people"]["columns"]} | {"first": "Edda", "last": "Fenn", "title": "CTO", "may_write": "yes"}
        import_people.load(self.d, {"people": [{**row, "id": "C00008", "account_id": "A00002", "linkedin": "https://linkedin.com/in/edda", "email": "edda@tarnhelm.example", "email_state": "Verified"}]})
        self.assertEqual([tuple(r) for r in self.d.execute("select id, account_id, email from people")], [("C00008", "N00001", "edda@tarnhelm.example")]); company.refresh(self.d, today=DAY); self.assertEqual(self.run_it(), {"sheet": "nothing new"})

    def test_off_without_the_settings(self):
        self.assertIn("missing", sheet.run(self.d, DAY, None, {})["sheet"])
        with mock.patch.dict(sheet.CFG, on=False): self.assertEqual(sheet.run(self.d, DAY, self.b, {}), {"sheet": "off"})
        closer.run(self.d, DAY); self.assertEqual(sheet.run(self.d, DAY, None, {"GLOBAL_SHEET_ID": "x", "GOOGLE_SHEETS_KEY": "{\"private_key\": \"secret\"}"}), {"stopped": 1}); say = leads.about(self.d)["sheet"]["say"]; self.assertIn("GOOGLE_SHEETS_KEY", say); self.assertNotIn("secret", say)

    def test_the_letters_of_the_columns(self):
        self.assertEqual([sheet.letter(n) for n in (0, 25, 26, 41, 701, 702)], ["A", "Z", "AA", "AP", "ZZ", "AAA"])

    def test_the_words_of_the_config(self):
        names = {k for k in json.loads((sheet.store.ROOT / "config" / "scoring.json").read_text())["signals"]}; self.assertLessEqual(set(sheet.CFG["signal_types_by_name"]), names)


class Door(unittest.TestCase):
    """What Google answers, in words for Pat."""
    def test_words_for_what_is_wrong(self):
        g = sheet.Google.__new__(sheet.Google); g.who, g.url, g.s = "engine@project.example", "https://sheets.example/x", mock.Mock()
        for code, text, words in ((403, "SERVICE_DISABLED", "not switched on"), (403, "no", "engine@project.example"), (404, "", "GLOBAL_SHEET_ID")):
            g.s.request.return_value = mock.Mock(status_code=code, text=text)
            with self.assertRaisesRegex(sheet.Trouble, words): g.sizes()
        g.s.request.return_value = mock.Mock(status_code=429, text="")
        with self.assertRaises(RuntimeError): g.sizes()


if __name__ == "__main__":
    unittest.main()
