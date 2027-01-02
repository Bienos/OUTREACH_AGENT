"""Companies from outside Europe with an office here (agents/offices.py). All companies and people are invented."""
import unittest
from unittest import mock

from agents import offices
from engine import enrich

from .test_agents import db


class Offices(unittest.TestCase):
    def setUp(self):
        self.d = db(); self.addCleanup(self.d.close); self.n = 0
        for i, land in (("A81", "United States"), ("A82", "United States"), ("A83", "Israel"), ("A84", "Germany")): self.d.execute("insert into accounts(id, name, country, sector, people) values (?, ?, ?, 'Payments', 9000)", (i, f"Farrow {i}", land))
    def staff(self, account, **lands):
        for land, n in lands.items():
            for _ in range(n): self.n += 1; self.d.execute("insert into people(id, account_id, first, last, country) values (?, ?, 'Vera', 'Quist', ?)", (f"p{self.n}", account, land.replace("_", " ")))
        self.d.commit()
    def land(self, i): return self.d.execute("select country from accounts where id = ?", (i,)).fetchone()[0]

    def test_three_people_here_prove_an_office(self):
        self.staff("A81", United_Kingdom=1, Poland=2, United_States=9); self.staff("A82", United_Kingdom=2, United_States=9); self.staff("A83", Sweden=9); self.staff("A84", United_Kingdom=9)
        fit = lambda: enrich.target(dict(self.d.execute("select * from accounts where id = 'A81'").fetchone()))[0]; self.assertEqual(fit(), "no")
        self.assertEqual(offices.run(self.d), {"companies with an office here": 1, "Poland": 1}); self.assertEqual([self.land(i) for i in ("A81", "A82", "A83", "A84")], ["Poland", "United States", "Israel", "Germany"]); self.assertEqual(fit(), "yes")
        self.assertEqual(self.d.execute("select words from facts where account_id = 'A81' and field = 'country'").fetchone()[0], "Head office: United States. 2 of the people whom we know there work in Poland"); self.assertEqual(offices.run(self.d), {"offices": "nothing new"})

    def test_it_can_be_switched_off(self):
        self.staff("A81", Poland=5)
        with mock.patch.dict(offices.CFG, countries=[]): self.assertEqual(offices.run(self.d), {"offices": "nothing new"}); self.assertEqual(self.land("A81"), "United States")


if __name__ == "__main__":
    unittest.main()
