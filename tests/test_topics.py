"""Which signals tell one story. All companies and projects are invented."""
import datetime as dt
import unittest

from engine import example, persons, timeline, topics

from .test_history import DAY, empty

FIRMS = {"A": "Northmoor Bank plc", "B": "Fjordhavn Systemer AS", "C": "Skovlund Handel A/S", "D": "Pellworth Payments Ltd", "E": "Hvidsten Finans A/S"}


def s(i, a, title, date="2026-10-01", signal="New product launched", link=""): return {"id": i, "account_id": a, "signal": signal, "title": title, "link": link, "published": date, "saved_at": "2026-12-01 10:00:00"}
def groups(*signals): return {t["name"]: t["signals"] for t in topics.find(list(signals), FIRMS)}


class Finding(unittest.TestCase):
    def test_the_name_of_a_project_joins_plan_and_step(self):
        self.assertEqual(groups(s(1, "A", "Northmoor Bank plans Bluewater Connect, a new trading platform", "2026-03-01"), s(2, "A", "An engineer is wanted for Bluewater Connect", "2026-09-01"), s(3, "A", "Northmoor Bank sells its offices", "2026-09-02")), {"Bluewater Connect": [1, 2]})

    def test_the_same_name_at_many_companies_joins_nothing(self):
        self.assertEqual(groups(*(s(i, a, f"{FIRMS[a]} works with Megacloud, part {i}") for i, a in enumerate("AABBCCDD"))), {})

    def test_usual_words_places_months_and_the_company_are_no_matter(self):
        self.assertEqual(groups(s(1, "A", "Performance Libraries are renewed in Leeds"), s(2, "A", "Performance Libraries grow, says Leeds in October"), s(3, "B", "they test performance and libraries"), s(4, "C", "good performance of old libraries"), s(5, "A", "Northmoor opens in October"), s(6, "A", "Northmoor closes in October")), {})

    def test_the_short_name_of_the_company_is_not_a_matter(self):
        self.assertEqual(groups(*(s(i, "B", f"FHS {x}") for i, x in enumerate(("moves its billing", "names a leader", "buys a tool", "opens a site", "tests a robot")))), {})

    def test_a_year_apart_is_another_story(self): self.assertEqual(groups(s(1, "A", "Project Heron begins", "2025-01-01"), s(2, "A", "Project Heron ends", "2026-09-01")), {})

    def test_the_same_page_twice_is_one_matter(self): self.assertEqual(groups(s(1, "A", "One thing", link="https://p.example/1", signal="Move to the cloud"), s(2, "A", "another thing", link="https://p.example/1", signal="Replacing an old system")), {"Replacing an old system": [1, 2]})

    def test_adverts_one_after_the_other_are_one_topic_but_not_with_the_news(self):
        self.assertEqual(groups(s(1, "A", "11 open jobs", "2026-09-01", "Several open jobs"), s(2, "A", "12 technology jobs open for 45 days or more: Kraken Engineer", "2026-10-15", "Jobs open for a long time"), s(3, "A", "Kraken is a new platform", "2026-10-16"), s(4, "A", "3 open jobs", "2026-01-01", "Several open jobs")), {"Hiring": [1, 2]})

    def test_two_leaders_on_one_day_are_two_people(self): self.assertEqual(groups(s(1, "A", "Edda Fennimore leads AI", signal="New AI leader"), s(2, "A", "Hugo Tarnhelm leads AI for sales", signal="New AI leader")), {})


class Saving(unittest.TestCase):
    def setUp(self):
        self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY); self.d.execute("update signals set title = 'Northmoor Bank starts Project Heron' where id = 1"); self.d.execute("update signals set title = 'Two partners build Heron' where id = 3"); self.first = topics.refresh(self.d)

    def test_it_is_saved_once_and_follows_the_signals(self):
        t = topics.rows(self.d, "E01"); self.assertEqual([(x["name"], [p["id"] for p in x["steps"]]) for x in t], [("Heron", ["3", "1"])]); self.assertEqual(topics.refresh(self.d)["new or changed"], 0); self.assertEqual(topics.of(self.d, "E01")["1"]["name"], "Heron")
        self.d.execute("insert into signal_reviews(signal_id, answer) values (3, 'wrong company')"); topics.refresh(self.d); self.assertEqual(topics.rows(self.d, "E01"), []); self.assertEqual(self.d.execute("select count(*) from signal_topics where signal_id in (1, 3)").fetchone()[0], 0)

    def test_the_history_page_shows_it(self):
        persons.refresh(self.d, DAY); c = timeline.build(self.d, "E01", {}, DAY); self.assertEqual(c["topics"][0]["name"], "Heron"); self.assertIn("Heron", {e["topic"] for m in c["months"] for e in m["events"]})


if __name__ == "__main__":
    unittest.main()
