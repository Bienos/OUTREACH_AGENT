import json
import re
import unittest

from engine import activity, dashboard

from .test_agents import DAY, db


class Activity(unittest.TestCase):
    """What the engine did, hour by hour. DAY is the day of the tests."""
    def setUp(self):
        self.d, self.day = db(), DAY.isoformat()
        self.d.execute("delete from runs"); self.d.execute("delete from accounts")
        self.d.executemany("insert into accounts(id, name, origin) values (?,?,?)", [("N1", "Northmoor Bank", "found by the Searcher"), ("K1", "Quillfeather", "lead database"), ("K2", "Pellworth", "signal sheet")])

    def run_(self, agent, at, **n): self.d.execute("insert into runs(agent, started, ended, numbers) values (?,?,?,?)", (agent, at, at, json.dumps({k.replace("_", " "): v for k, v in n.items()})))
    def signal(self, account, at, source="s1"): self.d.execute("insert into signals(account_id, signal, title, source_id, saved_at) values (?, 'x', 'x', ?, ?)", (account, source, at))
    def look(self, at, n): self.d.execute("insert into lookups(account_id, what, state, numbers, at) values ('N1', 'people', 'done', ?, ?)", (json.dumps({"searches": n, "auto": 1}), at))
    def hours(self): return {h: {k: v for k, v in zip(activity.WHAT, n) if v} for h, n in activity.by_hour(self.d, DAY)["hours"].items()}

    def test_the_three_kinds_of_search_are_counted_in_their_hour(self):
        self.run_("searcher", f"{self.day} 08:10:00", sources_read=300, items=5000); self.run_("searcher", f"{self.day} 08:50:00", sources_read=20)
        self.run_("scout", f"{self.day} 08:12:00", searches=4); self.run_("filler", f"{self.day} 09:12:00", searches=3)
        self.assertEqual(self.hours(), {f"{self.day} 08": {"places": 320, "web": 4}, f"{self.day} 09": {"web": 3}})

    def test_people_searches_are_not_counted_twice(self):
        self.look(f"{self.day} 08:10:00", 6); self.look(f"{self.day} 09:10:00", 5)
        self.run_("finder", f"{self.day} 08:10:00", searches=6); self.run_("finder", f"{self.day} 09:10:00", searches=11)          # the Finder writes the total of the day
        self.assertEqual(sum(n["people_searches"] for n in self.hours().values()), 11)

    def test_a_company_is_added_once_with_its_first_reason(self):
        self.signal("N1", f"{self.day} 08:00:00"); self.signal("N1", f"{self.day} 09:00:00"); self.signal("K1", f"{self.day} 09:00:00")
        self.signal("K2", "2026-01-01 00:00:00", None); self.signal("K2", f"{self.day} 09:00:00")                                  # it had a reason from the sheet
        self.assertEqual(self.hours(), {f"{self.day} 08": {"unknown": 1, "reasons": 1}, f"{self.day} 09": {"known": 1, "reasons": 3}})

    def test_only_people_that_the_engine_found_count(self):
        self.d.execute("insert into people(id, account_id) values ('P1', 'N1')")
        self.d.execute("insert into found_people(person_id, source, at) values ('found:edda', 'x', ?)", (f"{self.day} 10:00:00",))
        self.assertEqual(self.hours(), {f"{self.day} 10": {"people": 1}})

    def test_what_is_older_is_left_out_and_a_run_that_did_not_finish_breaks_nothing(self):
        self.run_("searcher", "2020-01-01 08:10:00", sources_read=9); self.d.execute("insert into runs(agent, started, numbers) values ('searcher', ?, null)", (f"{self.day} 08:10:00",))
        a = activity.by_hour(self.d, DAY)
        self.assertEqual((a["hours"], a["first"]), ({}, "2020-01-01 08:10:00"))

    def test_the_page_stands_in_the_engine_room_and_holds_no_names(self):
        self.signal("N1", f"{self.day} 08:00:00")
        html = dashboard.page("/activity", dashboard.collect(self.d, DAY, {}), "show=14")
        data = json.loads(re.search(r'id="data">(.*?)</script>', html, re.S)[1])
        self.assertIn(("/activity", "Activity"), [tuple(p) for p in dashboard.FLOW["room"]["pages"]]); self.assertEqual(data["q"]["show"], "14")
        self.assertNotIn("Northmoor", json.dumps(data)); self.assertEqual(len(data["activity"]["what"]), 7)


if __name__ == "__main__":
    unittest.main()
