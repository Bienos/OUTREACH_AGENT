"""The same company under two entries: the people of one are used for the signals of the other, and nobody gets two first messages."""
import datetime as dt
import json
import unittest
from unittest import mock

from agents import store
from engine import clean_up, company, join, same
from engine.match import Accounts, match
from engine.text import key

DAY = dt.date(2026, 12, 30)


class Same(unittest.TestCase):
    def setUp(self):
        self.d = store.connect(":memory:")
        for a in (("A1", "Northmoor Bank plc", "United Kingdom", "northmoor.example"), ("N1", "Northmoor Bank", "United Kingdom", ""), ("N2", "Northmoor", "Germany", "https://www.northmoor.example/de"), ("N3", "Northmoor Bank AG", "Germany", ""), ("A2", "Quillfeather Ltd", "United Kingdom", "")):
            self.d.execute("insert into accounts(id, name, country, website, sector, people) values (?,?,?,?,'Banking',9000)", a)
        for i in (1, 2):
            self.person(f"P{i}", "A1", f"p{i}@northmoor.example")

    def person(self, i, a, mail):
        self.d.execute("insert into people(id, account_id, first, last, title, country, email, email_state, linkedin) values (?,?,?,'Reed','Chief Technology Officer','United Kingdom',?,'Verified',?)", (i, a, f"Anna{i}", mail, f"https://www.linkedin.com/in/{i}"))

    def signal(self, a):
        self.d.execute("insert into signals(account_id, signal, title, published, source_id, sure, fits, link) values (?,'Replacing an old system','They replace the old system','2026-12-20','s','certain','yes','https://paper.example/1')", (a,))

    def refresh(self):
        self.d.execute("insert or ignore into company_checks(account_id, checked_at) select id, ? from accounts", (DAY.isoformat(),))
        company.refresh(self.d, today=DAY)
        return {r["account_id"]: (r["state"], r["person"]) for r in self.d.execute("select account_id, state, person from outreach")}

    def test_website_email_and_name_find_the_other_entry_but_never_a_name_in_another_country(self):
        d = company.load(self.d)
        self.assertEqual({i: o for i, (o, _) in d["same"].items()}, {"N1": "A1", "N2": "A1"})
        self.d.execute("update accounts set website = '' where id = 'A1'")
        self.assertEqual(company.load(self.d)["same"]["N2"], ("A1", "Their people use this website in their email"))

    def test_two_possible_entries_are_left_alone(self):
        self.d.execute("insert into accounts(id, name, country) values ('A9', 'Northmoor Bank Group', 'United Kingdom')"); self.person("P9", "A9", "x@other.example")
        self.assertNotIn("N1", same.pairs([dict(r) for r in self.d.execute("select * from accounts")], company.load(self.d)["people"]))

    def test_a_new_company_uses_the_people_of_the_lead_database(self):
        self.signal("N1")
        self.assertEqual(self.refresh()["N1"][0], "Ready"); w = company._open(self.d, "N1", DAY)
        self.assertEqual((w["line"]["person"]["contact_id"] in ("P1", "P2"), w["same"]), (True, ("A1", "The same name and country")))
        self.assertEqual(company.one(self.d, "N1", DAY)["know"], 2)

    def test_a_company_with_only_juniors_uses_the_people_of_its_other_entry(self):
        self.signal("N1"); self.d.execute("insert into people(id, account_id, first, last, title, country, linkedin) values ('J1', 'N1', 'Bo', 'Tarn', 'Software Engineer', 'United Kingdom', 'https://www.linkedin.com/in/j1')")
        now = self.refresh(); self.assertEqual((now["N1"][0], now["N1"][1] in ("P1", "P2")), ("Ready", True))
        w = company._open(self.d, "N1", DAY); self.assertEqual((w["state"], w["same"][0], len(w["everyone"])), ("Ready", "A1", 3))        # alone it says the same, and its own people stay
        self.d.execute("update people set title = 'Head of Software Engineering' where id = 'J1'"); self.assertEqual(self.refresh()["N1"][1], "J1"); self.assertIsNone(company._open(self.d, "N1", DAY)["same"])      # somebody of its own is enough

    def test_only_one_entry_is_written_to(self):
        for a in ("N1", "N2"): self.signal(a)
        now = self.refresh(); self.assertEqual((now["N1"][0], now["N2"][0]), ("Ready", "Not now"))
        self.signal("A1"); now = self.refresh(); self.assertEqual((now["A1"][0], now["N1"][0], now["N2"][0]), ("Ready", "Not now", "Not now"))
        for a in now: self.assertEqual(company._open(self.d, a, DAY)["state"], now[a][0])                 # one company worked out alone says the same as all together

    def test_contact_with_one_entry_counts_for_the_other(self):
        self.signal("N1"); self.d.execute("insert into contacts(account_id, person, kind, date) values ('A1', 'P1', 'written', '2026-12-10')")
        self.assertEqual(self.refresh()["N1"][0], "Wait")
        self.d.execute("delete from contacts"); self.d.execute("insert into contacts(account_id, person, kind, date) values ('N1', 'P1', 'client', '')"); self.signal("A1")
        self.assertEqual(self.refresh()["A1"][0], "Not now"); self.assertEqual(company._open(self.d, "A1", DAY)["state"], "Not now")


class Names(unittest.TestCase):
    """One company is not two because of its legal form or the country behind its name."""
    def find(self, name, country, *known):
        return match({"company": name, "country": country, "link": ""}, Accounts([{"id": f"A{n}", "name": k, "country": c, "website": ""} for n, (k, c) in enumerate(known)]))

    def test_legal_forms(self):
        for name in ("Hansen Versand Aktiebolag", "Aktiebolaget Hansen Versand", "Hansen Versand GmbH & Co. KG", "Hansen Versand S.A.", "Hansen Versand Spółka Akcyjna", "Hansen Versand Aktiengesellschaft", "Hansen Versand SF", "Hansen Versand SCE mbH", "Hansen Versand N.V.", "Hansen Versand AöR", "Hansen Versand & Co."):
            self.assertEqual(key(name), "hansenversand", name)
        self.assertEqual([key(x) for x in ("E.V. Cargo", "SF Studios", "EG A/S", "S.A.")], ["evcargo", "sfstudios", "eg", "sa"])                  # a name that begins with such letters keeps them

    def test_the_country_at_the_end(self):
        r = self.find("Fjordnet Sverige AB", "Sweden", ("Fjordnet", "Sweden")); self.assertEqual((r["account"]["id"], r["sure"]), ("A0", "certain"))
        for name, country, known in (("Fjordnet Sverige AB", "Sweden", ("Fjordnet", "Norway")), ("Fjordnet Bank Polska", "Poland", ("Fjordnet Bank", "Spain"))): self.assertIsNone(self.find(name, country, known)["account"], name)
        self.assertEqual(self.find("Fjordnet Sverige AB", "Sweden", ("Fjordnet", "Sweden"), ("Fjordnet Sverige", "Sweden"))["account"]["id"], "A1")                                            # its own entry comes first
        self.assertEqual(self.find("Fjordnet Bank Abp, filial i Sverige", "Sweden", ("Fjordnet Bank", "Finland"))["account"]["id"], "A0")                                                       # a branch belongs to a company from somewhere else
        self.assertIsNone(self.find("Fjordnet Sverige AB", "Sweden", ("Fjordnet", "Sweden"), ("Fjordnet Group", "Sweden"))["account"])


class Join(unittest.TestCase):
    def setUp(self):
        self.d = d = store.connect(":memory:")
        d.execute("insert into accounts(id, name, country, sector, people, website) values ('A1', 'Fjordnet', 'Sweden', 'Banking', 9000, '')")
        d.execute("insert into accounts(id, name, country, people, website, origin, state, added_at) values ('N1', 'Fjordnet Nordic Services AB', 'Sweden', 12, 'fjordnet.example', 'found by the Searcher', 'new: fill in details', '2026-12-31 10:00:00')")
        d.execute("insert into people(id, account_id, first, last, title, country, linkedin) values ('P1', 'A1', 'Anna', 'Reed', 'Chief Technology Officer', 'Sweden', 'https://www.linkedin.com/in/p1')")
        d.execute("insert into signals(id, account_id, signal, title, published, source_id, sure, fits, link) values (7, 'N1', 'Replacing an old system', 'They replace the old system', '2026-12-20', 's', 'certain', 'unknown', 'https://paper.example/1')")
        for t, rows in (("facts(account_id, field, value)", "('N1', 'website', 'fjordnet.example'), ('N1', 'people', '12')"), ("places(account_id, kind, address)", "('N1', 'news', 'https://fjordnet.example/news')"), ("contacts(account_id, kind)", "('N1', 'written')"), ("company_checks(account_id, checked_at)", "('N1', '2026-12-30'), ('A1', '2026-12-30')"), ("watched(account_id, state)", "('N1', 'read')"), ("lookups(account_id, what, state)", "('N1', 'web', 'none')"),
                        ("topics(id, account_id, name)", "(1, 'N1', 'x')"), ("signal_topics(signal_id, topic_id)", "(7, 1)"), ("sheet_rows(tab, ours, theirs, state)", "('accounts', 'N1', 'A15000', 'added')"), ("same_company(account_id, other_id)", "('N1', 'A1')")):
            d.execute(f"insert into {t} values {rows}")
        d.commit()

    def count(self, table, a): return self.d.execute(f"select count(*) from {table} where account_id = ?", (a,)).fetchone()[0]

    def test_everything_moves_and_what_we_knew_stays(self):
        company.refresh(self.d, today=DAY)
        with self.d: self.assertEqual(join.one(self.d, "N1", "A1"), "")
        a = dict(self.d.execute("select * from accounts where id = 'A1'").fetchone()); self.assertEqual((a["name"], a["people"], a["website"], json.loads(a["aliases"])), ("Fjordnet", 9000, "fjordnet.example", ["Fjordnet Nordic Services AB"]))
        for t in ("signals", "places", "lookups", "facts", "company_checks"): self.assertEqual((self.count(t, "N1"), self.count(t, "A1")), (0, 1), t)
        for t in ("contacts", "watched", "lines", "outreach", "topics", "same_company"): self.assertEqual(self.count(t, "N1"), 0, t)
        self.assertEqual(self.d.execute("select count(*) from accounts where id = 'N1'").fetchone()[0], 0); self.assertEqual(self.d.execute("select ours, theirs from sheet_rows").fetchone()[:], ("A1", "A15000"))
        was = json.loads(self.d.execute("select value from settings where name = 'joined N1'").fetchone()[0]); self.assertEqual((was["to"], was["signals"], was["was"]["name"], was["sheet"]), ("A1", [7], "Fjordnet Nordic Services AB", ["A15000"]))
        company.update(self.d, DAY); self.assertEqual(tuple(self.d.execute("select state, person from outreach where account_id = 'A1'").fetchone()), ("Ready", "P1"))
        m = match({"company": "Fjordnet Nordic Services AB", "country": "Sweden", "link": ""}, Accounts([{**a, "aliases": json.loads(a["aliases"])}])); self.assertEqual(m["account"]["id"], "A1")          # the old name leads there from now on

    def test_its_own_row_in_the_sheet_stays(self):
        self.d.execute("insert into sheet_rows(tab, ours, theirs, state) values ('accounts', 'A1', 'A00001', 'known')")
        with self.d: join.one(self.d, "N1", "A1")
        self.assertEqual([tuple(r) for r in self.d.execute("select ours, theirs from sheet_rows")], [("A1", "A00001")])

    def test_an_entry_that_somebody_worked_with_or_that_came_from_a_file_stays(self):
        for t, rows in (("people(id, account_id)", "('P2', 'N1')"), ("messages(account_id, person)", "('N1', 'P1')"), ("decisions(account_id, person, decision)", "('N1', 'P1', 'skip')"), ("talks(account_id, state)", "('N1', 'Resting')"), ("replies(id, account_id, at)", "('r', 'N1', '2026-12-30')")):
            self.setUp(); self.d.execute(f"insert into {t} values {rows}"); self.assertIn("It has rows in", join.one(self.d, "N1", "A1"), t); self.assertEqual(self.count("signals", "N1"), 1)
        for pair in (("A1", "N1"), ("N1", "N1"), ("N1", "A9"), ("N9", "A1")): self.assertTrue(join.one(self.d, *pair), pair)

    def test_the_list_runs_once_and_never_touches_a_newer_entry(self):
        step = lambda before: {"steps": [{"name": "j", "before": before, "join": {"N1": "A1", "N8": "A1"}}]}
        with mock.patch.dict(clean_up.CFG, step("2026-12-01")): self.assertEqual(clean_up.run(self.d), {"companies joined": 0})
        self.d.execute("delete from settings")
        with mock.patch.dict(clean_up.CFG, step("2027-01-01")): self.assertEqual(clean_up.run(self.d), {"companies joined": 1}); self.assertEqual(clean_up.run(self.d), {})


if __name__ == "__main__":
    unittest.main()
