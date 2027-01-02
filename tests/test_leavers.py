"""Who left the company, says the profile (agents/leavers.py). Everybody is invented."""
import datetime as dt
import json
import unittest

from agents import leavers
from engine import company

from .test_agents import db

DAY = dt.date(2027, 1, 2)
job = lambda end="", firm="Northmoor Bank plc", start="May 2020", title="Chief Technology Officer": {"title": title, "company": firm, "from": start, "to": end, "text": ""}


class Leavers(unittest.TestCase):
    def setUp(self): self.d = db(); self.addCleanup(self.d.close); self.home = self.d.execute("select id from accounts where name like 'Northmoor%'").fetchone()[0]
    def person(self, who, *jobs):
        self.d.execute("insert into people(id, account_id, first, last, title, linkedin, may_write) values (?, ?, 'Vera', ?, 'Chief Technology Officer', ?, 'yes')", (who, self.home, who.title(), f"https://www.linkedin.com/in/{who}")); self.d.execute("insert into profiles(slug, jobs) values (?, ?)", (who, json.dumps(jobs))); self.d.commit()
    def left(self): return {r["person"]: r["note"] for r in self.d.execute("select person, note from committee where state = 'left' and chosen_by = 'profile'")}

    def test_who_left_and_who_did_not(self):
        self.person("gone", job("October 2026"), job(firm="Ostwerk", start="November 2026")); self.person("free", job("2020")); self.person("here", job()); self.person("higher", job("March 2026"), job(start="April 2026"))
        self.person("renamed", job(firm="NMB Group")); self.person("later", job("June 2027")); self.person("unclear", job("some day"))
        self.assertEqual(leavers.run(self.d, DAY), {"left the company": 2}); self.assertEqual(self.left(), {"gone": "There until October 2026, says the profile", "free": "There until 2020, says the profile"}); self.assertEqual(leavers.run(self.d, DAY), {"known": 2})

    def test_nobody_writes_to_them_and_a_new_profile_brings_them_back(self):
        self.person("gone", job("October 2026")); leavers.run(self.d, DAY)
        self.assertEqual([(p["person"], p["state"]) for p in company.load(self.d, self.home)["picks"][self.home]], [("gone", "left")])          # the same row as after the button Left the company
        self.d.execute("update profiles set jobs = ? where slug = 'gone'", (json.dumps([job()]),)); self.assertEqual(leavers.run(self.d, DAY), {"back": 1}); self.assertEqual(self.left(), {})

    def test_a_person_wins(self):
        self.person("gone", job("October 2026")); leavers.run(self.d, DAY); self.assertTrue(company.choose(self.d, self.home, "gone", "", "undo", DAY))
        self.assertEqual(leavers.run(self.d, DAY), {"leavers": "nobody new"}); self.assertEqual(self.left(), {}); self.assertEqual(company.load(self.d, self.home)["picks"].get(self.home, []), [])


if __name__ == "__main__":
    unittest.main()
