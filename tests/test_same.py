"""The same company under two entries: the people of one are used for the signals of the other, and nobody gets two first messages."""
import datetime as dt
import unittest

from agents import store
from engine import company, same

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


if __name__ == "__main__":
    unittest.main()
