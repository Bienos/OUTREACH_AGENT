"""The hourly run looks only at companies where something changed. It has to say the same as looking at all of them. TEST_DATABASE_URL tries it with Postgres too."""
import datetime as dt
import random
import unittest
from unittest import mock

from agents import store
from engine import company, example, touched

from .test_history import DAY, SERVER, empty

CHANGES = ["insert into signals(id, account_id, signal, title, published, source_id, sure, fits, how, link) values (9{n}, '{a}', 'Replacing an old system', 'x {n}', '2026-12-2{k}', 'paper', 'certain', 'yes', 'x', 'https://p.example/{n}')", "insert into contacts(account_id, person, kind, date, what) values ('{a}', '', 'written', '2026-12-1{k}', '{n}')",
           "delete from contacts where account_id = '{a}'", "insert into contacts(account_id, kind, what) values ('{a}', 'open deal', '{n}')", "update people set may_write = 'no' where id = (select min(id) from people where account_id = '{a}' and may_write = 'yes')", "update people set title = 'Head of IT {n}' where id = (select max(id) from people where account_id = '{a}')",
           "delete from company_checks where account_id = '{a}'", "update accounts set people = {n} where id = '{a}'", "update accounts set sector = 'Banking', country = 'Germany' where id = '{a}'", "insert into signal_reviews(signal_id, answer) select min(id), 'wrong company' from signals s where account_id = '{a}' and not exists (select 1 from signal_reviews r where r.signal_id = s.id) having min(id) is not null",
           "delete from signal_reviews", "insert into checks(signal_id, state) select min(id), 'named' from signals s where account_id = '{a}' and not exists (select 1 from checks c where c.signal_id = s.id) having min(id) is not null", "insert into people(id, account_id, first, last, title, linkedin) values ('X{n}', '{a}', 'New', 'Person{n}', 'Chief Technology Officer', 'https://www.linkedin.com/in/x{n}')",
           "insert into talks(account_id, state, next_at) values ('{a}', 'Resting', '2027-03-01') on conflict (account_id) do update set state = 'Talking'", "delete from talks where account_id = '{a}'", "update signals set published = '2026-01-0{m}' where id = (select min(id) from signals where account_id = '{a}')", "update accounts set website = 'northmoor.example' where id = '{a}'"]


class Touched(unittest.TestCase):
    def setUp(self):
        self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY); self.d.execute("insert into accounts(id, name, country, website) values ('N1', 'Northmoor Bank', 'United Kingdom', '')"); self.d.commit() if not SERVER else None
        company.refresh(self.d, today=DAY)

    def lines(self): return [tuple(r) for r in self.d.execute("select account_id, state, state_why, score, fits, signals, best, seats, last_contact, new_at, name, people from lines order by account_id")], [tuple(r) for r in self.d.execute("select account_id, state, score, person, line from outreach order by account_id")]

    def test_nothing_happened_nothing_is_looked_at(self):
        self.assertEqual(company.update(self.d, DAY), {"changed": 0, "looked at": 0}); self.assertEqual(company.update(self.d, DAY + dt.timedelta(1))["looked at"], 13)

    def test_one_change_looks_at_one_company(self):
        self.d.execute("insert into contacts(account_id, kind, what) values ('E06', 'client', 'x')"); self.assertEqual(company.update(self.d, DAY)["looked at"], 1); self.assertEqual(touched.waiting(self.d), {})

    def test_the_other_entry_of_the_same_company_is_looked_at_too(self):
        self.assertEqual(self.d.execute("select other_id from same_company where account_id = 'N1'").fetchone()[0], "E01"); self.d.execute("insert into contacts(account_id, kind, what) values ('E01', 'client', 'x')"); self.assertEqual(company.update(self.d, DAY)["looked at"], 2)

    def test_new_rules_a_new_company_and_a_block_look_at_everybody(self):
        with mock.patch.object(company, "program", lambda: "other rules"): self.assertEqual(company.update(self.d, DAY)["looked at"], 13)
        company.refresh(self.d, today=DAY)
        for q in ("insert into accounts(id, name) values ('N2', 'Somebody New Ltd')", "insert into blocks(kind, value) values ('email', 'person1@northmoor.example')"): self.d.execute(q); self.assertGreaterEqual(company.update(self.d, DAY)["looked at"], 13, q)

    def test_a_change_while_it_works_is_not_lost(self):
        self.d.execute("insert into contacts(account_id, kind, what) values ('E06', 'client', 'x')"); was = touched.waiting(self.d); self.d.execute("delete from contacts where account_id = 'E06'"); touched.done(self.d, was); self.assertIn("E06", touched.waiting(self.d))

    def test_it_says_the_same_as_looking_at_all_of_them(self):
        dice = random.Random(5)
        for n in range(20, 20 + (25 if SERVER else 60)):
            for _ in range(dice.randint(1, 3)):
                q = dice.choice(CHANGES).format(a=dice.choice([f"E{i:02d}" for i in range(1, 13)] + ["N1"]), n=n * 10 + _, k=dice.randint(0, 8), m=dice.randint(1, 9)); self.d.execute(q)
            company.update(self.d, DAY); few = self.lines(); company.refresh(self.d, today=DAY); self.assertEqual(few, self.lines(), (n, q))

    def test_parts_of_any_size_say_the_same(self):
        all_ = self.lines()
        for size in (1, 5): self.d.execute("delete from lines"); self.d.execute("delete from outreach"); changed = sum(company._save(self.d, d, ids, DAY) for ids, d in company.parts(self.d, size)); self.assertEqual((changed, self.lines()), (13, all_))


if __name__ == "__main__":
    unittest.main()
