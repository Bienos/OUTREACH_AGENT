"""The tab COMPANIES NOW on a pretend sheet. It is off in the config, so each test switches it on by itself."""
import unittest
from unittest import mock

from agents import closer, sheet_now
from engine import company, example

from .test_history import DAY, empty
from .test_sheet import Book

C = {c: i for i, c in enumerate(sheet_now.COLUMNS)}


class Pretend(Book):
    def __init__(self): super().__init__(); self.touched, self.moved = [], None
    def make(self, name): self.t[name], self.rows[name] = [list(sheet_now.COLUMNS)], 3
    def set(self, rows):
        for i, new in rows.items():
            while len(self.t[sheet_now.TAB]) < i: self.t[sheet_now.TAB].append([""] * len(C))
            assert i <= self.rows[sheet_now.TAB]; old = self.t[sheet_now.TAB][i - 1]; self.t[sheet_now.TAB][i - 1] = [old[k] if k == C["Your decision"] else v for k, v in enumerate(new)]; self.touched.append(i)
    def get(self, ranges, formulas=False):
        out = super().get(ranges, formulas)
        if self.moved and TABLE in ranges[0]: self.moved -= 1; self.t[sheet_now.TAB][1:] = self.t[sheet_now.TAB][:0:-1] if not self.moved else self.t[sheet_now.TAB][1:]
        return out


TABLE = sheet_now.TAB


class Now(unittest.TestCase):
    def setUp(self):
        self.d, self.b = empty(), Pretend(); self.addCleanup(self.d.close); example.fill(self.d, DAY); p = mock.patch.dict(sheet_now.NOW, on=True); p.start(); self.addCleanup(p.stop); self.first = self.write()

    def write(self): return sheet_now.write(self.d, self.b, {})
    def take(self): return sheet_now.take(self.d, self.b, {})
    def row(self, a): return next(r for r in self.b.t[TABLE] if r[0] == a)
    def say(self, a, word): self.row(a)[C["Your decision"]] = word; r = self.take(); self.write(); return r, self.row(a)[C["What the engine did"]]
    def decided(self, a): r = self.d.execute("select decision from decisions where account_id = ?", (a,)).fetchone(); return r and r[0]

    def test_it_is_off_until_pat_says_yes(self):
        with mock.patch.dict(sheet_now.NOW, on=False): self.assertEqual((self.write(), self.take()), ({"tab": "off"}, {"decisions": "off"}))
        import json; self.assertFalse(json.loads((closer.store.ROOT / "config" / "sheet.json").read_text())["now"]["on"])

    def test_every_company_on_our_desk_has_one_row_as_it_stands_today(self):
        r = self.row("E01"); self.assertEqual([r[C[k]] for k in ("Company", "State", "Person", "Employees", "Reason date")], ["Northmoor Bank plc", "Ready", "Edda Fennimore", 8400, "2026-12-23"]); self.assertEqual(self.first, {"added": len(self.b.t[TABLE]) - 1})
        self.assertTrue({r[C["State"]] for r in self.b.t[TABLE][1:]} <= set(sheet_now.NOW["states"])); self.assertEqual(self.write(), {"tab": "nothing new"})

    def test_a_new_state_changes_only_that_row_and_no_other_tab(self):
        before = {n: [list(r) for r in t] for n, t in self.b.t.items() if n != TABLE}; self.b.touched.clear(); self.d.execute("insert into contacts(account_id, kind, what) values ('E01', 'open deal', 'x')"); company.refresh(self.d, "E01", DAY)
        self.assertEqual(self.write(), {"brought up to date": 1}); self.assertEqual(self.row("E01")[C["State"]], "Ask first"); self.assertEqual(len(self.b.touched), 1); self.assertEqual({n: t for n, t in self.b.t.items() if n != TABLE}, before)

    def test_a_word_in_the_sheet_is_a_decision_like_on_the_website(self):
        for word, what in (("skip", "skip"), ("Tak", "approve"), ("później", "later"), ("", "")): self.assertEqual(self.say("E01", word)[0], {"saved": 1}); self.assertEqual(self.decided("E01"), what)
        self.assertEqual({r[0] for r in self.d.execute("select who from history where what = 'decisions'")}, {"sheet"}); self.assertEqual(self.take(), {"decisions": "nothing new"})

    def test_a_later_press_on_the_website_is_not_turned_back(self):
        self.say("E01", "yes"); self.assertTrue(closer.decide(self.d, "E01", "P0001", "skip", "")); self.take(); self.write(); self.take(); self.assertEqual(self.decided("E01"), "skip")

    def test_what_is_not_clear_changes_nothing_and_says_so(self):
        self.assertIn("write yes, later or skip", self.say("E01", "maybe")[1]); missing = next(r[0] for r in self.b.t[TABLE][1:] if r[C["State"]] != "Ready" and r[C["Person"]]); self.assertIn("not Ready yet", self.say(missing, "yes")[1]); self.assertIsNone(self.decided("E01")); self.assertIsNone(self.decided(missing))

    def test_a_decision_for_somebody_else_does_not_count(self):
        self.d.execute("update people set may_write = 'no' where id = 'P0001'"); company.refresh(self.d, "E01", DAY); self.assertNotEqual(self.d.execute("select person from outreach where account_id = 'E01'").fetchone()[0], "P0001")
        self.assertIn("person has changed", self.say("E01", "yes")[1]); self.assertIsNone(self.decided("E01")); self.assertNotEqual(self.row("E01")[C["Person"]], "Edda Fennimore")

    def test_a_sorted_tab_keeps_each_decision_with_its_company(self):
        self.row("E01")[C["Your decision"]] = "skip"; self.b.t[TABLE][1:] = self.b.t[TABLE][:0:-1]; self.take(); self.write(); self.assertEqual(self.decided("E01"), "skip"); self.assertEqual(self.row("E01")[C["Company"]], "Northmoor Bank plc"); self.assertEqual(self.row("E01")[C["Your decision"]], "skip")

    def test_nothing_is_written_while_somebody_sorts(self):
        self.d.execute("insert into contacts(account_id, kind, what) values ('E01', 'open deal', 'x')"); company.refresh(self.d, "E01", DAY); self.b.moved, self.b.touched = 1, []; self.assertIn("somebody is working", self.write()["tab"]); self.assertEqual(self.b.touched, [])

    def test_a_company_twice_or_a_row_of_somebody_else_is_left_alone(self):
        self.b.t[TABLE].append(list(self.row("E01"))); self.b.t[TABLE].append(["my notes"] + ["x"] * (len(C) - 1)); self.b.rows[TABLE] += 5; self.row("E01")[C["Your decision"]] = "skip"; self.assertEqual(self.take(), {"twice in the tab, left out": 1}); self.assertIsNone(self.decided("E01")); self.write(); self.assertEqual(self.b.t[TABLE][-1], ["my notes"] + ["x"] * (len(C) - 1))

    def test_other_columns_stop_everything(self):
        self.b.t[TABLE][0][3] = "Firm"; self.assertIn("other columns", sheet_now.safely(lambda d: self.write(), self.d)["stopped"])

    def test_the_real_door_refuses_the_column_of_the_decision(self):
        sent = []; g = sheet_now.Own.__new__(sheet_now.Own); g._ask = lambda *a, **k: sent.extend(x["range"] for x in k["json"]["data"]); g.set({7: list(range(len(C)))}); self.assertEqual(sent, ["'COMPANIES NOW'!A7:A7", "'COMPANIES NOW'!C7:R7"])


if __name__ == "__main__":
    unittest.main()
