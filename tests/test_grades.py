"""One grade for each source, by rules (engine/grades.py). All sources are invented."""
import datetime as dt
import unittest

from engine import grades

from .test_agents import db

DAY = dt.date(2027, 3, 1)


class Grades(unittest.TestCase):
    def grade(self, **s): return grades.grade({"account_id": None, "fits": "", "kind": "Trade press", "last_state": "read", "fails": 0, "last_at": "2027-02-28", "read_count": 40, "good": 0, "since": "2026-12-29", **s}, DAY)[0]

    def test_the_first_rule_that_is_true_decides(self):
        for want, s in (("stays", {"good": 1}), ("switch off", {"good": 1, "account_id": "A1", "fits": "no"}), ("switch off", {"last_state": "said no: robots.txt says no"}), ("repair", {"last_state": "failed: HTTPError 404", "fails": 3}), ("repair", {"read_count": 0}),
                        ("other use", {"kind": "Customers of other software houses"}), ("too young", {"since": "2027-02-20"}), ("too young", {"last_at": None}), ("switch off", {}), ("read less", {"since": "2027-02-01"}), ("read less", {"account_id": "A1", "fits": "yes", "kind": "Company news"})): self.assertEqual(self.grade(**s), want, s)

    def test_a_busy_site_is_no_reason_to_switch_a_source_off(self): self.assertNotEqual(self.grade(last_state="said no: answered 429", since="2027-02-20"), "switch off")

    def test_a_signal_that_was_wrong_does_not_count(self):
        d = db(); self.addCleanup(d.close); d.execute("update sources set last_state = 'read', last_at = '2027-02-28', read_count = 5"); d.execute("insert into seen(source_id, item, first_at) values ('news', 'x', '2026-12-29')")
        d.execute("insert into signals(id, account_id, signal, title, source_id) values (1, 'A1', 'AI project', 'x', 'news')"); get = lambda: {s["id"]: grades.grade(s, DAY)[0] for s in grades.rows(d)}
        self.assertEqual(get()["news"], "stays"); d.execute("insert into signal_reviews(signal_id, answer) values (1, 'wrong company')"); self.assertEqual(get()["news"], "switch off"); self.assertIn("\t", grades.show(d, DAY)[0])


if __name__ == "__main__":
    unittest.main()
