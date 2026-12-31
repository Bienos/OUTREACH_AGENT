"""Clay finds the addresses: who goes there, that nobody goes twice, and what comes back. A pretend sheet, all people are invented."""
import datetime as dt
import re
import unittest
from unittest import mock

from agents import clay, closer, leads, sheet

from . import test_messages
from .test_agents import DAY

HEAD = ["Contact ID", "Account ID", "First name", "Last name", "Outreach permission", "Outreach status", "LinkedIn URL", "Work email", "Email status", "Send to Clay", "Clay status", "Employer check (export 1 Jan)"]
NOW = dt.datetime(2026, 12, 29, 12)


class Book:
    def __init__(self, *rows): self.rows, self.ticks, self.sorted = [list(HEAD), *map(list, rows)], [], False
    def get(self, ranges, formulas=False):
        out = []
        for x in ranges:
            m = re.fullmatch(r"'LEADS'!([A-Z]?)(\d+)(?::([A-Z]?)(\d*))?", x); a, r1, b, r2 = m.groups(); c = ord(a) - 65 if a else None
            if b is None and self.sorted: self.rows[1:] = self.rows[:0:-1]; self.sorted = False                  # somebody sorts the tab right before the tick
            rows = self.rows[int(r1) - 1:int(r2) if r2 else None if b is not None else int(r1)]
            out.append([r if c is None else [r[c]] if r[c] not in (None, "") else [] for r in rows])
        return out
    def tick(self, cells):
        for c in cells: self.rows[int(re.search(r"!J(\d+)$", c)[1]) - 1][9] = True; self.ticks.append(c)
    def says(self, i, status, mail=""):
        r = next(r for r in self.rows if r[0] == i); r[7], r[10], r[9] = mail, status, False


def row(i="C1", first="Anna", last="Reed", link="https://linkedin.com/in/c1/", **k):
    r = dict.fromkeys(HEAD, "") | {"Contact ID": i, "First name": first, "Last name": last, "LinkedIn URL": link, "Email status": "Missing", "Send to Clay": False}
    return list((r | {h.replace("_", " "): v for h, v in k.items()}).values())


class Clay(test_messages.Base):
    def setUp(self):
        on = mock.patch.dict(clay.CFG, send=True); on.start(); self.addCleanup(on.stop)
        test_messages.Base.setUp(self); self.d.execute("update people set email = '', email_state = 'Missing'"); closer.run(self.d, DAY); self.b = Book(row(link="x", i="C9", first="Bo"), row())

    def send(self, now=NOW): return clay.send(self.d, self.b, {}, now)
    def back(self, now=NOW): return clay.back(self.d, self.b, {}, now)
    def state(self): return [tuple(r) for r in self.d.execute("select person_id, theirs, state from clay")]
    def p(self): return tuple(self.d.execute("select email, email_state from people where id = 'C1'").fetchone())

    def test_out_and_back(self):
        self.assertEqual(self.send(), {"sent to Clay": 1}); self.assertEqual((self.b.ticks, self.state()), (["'LEADS'!J3"], [("C1", "C1", "sent")]))
        self.assertEqual(self.back(), {"clay": "nothing new"}); self.assertEqual(self.p()[0], "")
        self.b.says("C1", "Done: verified", "Anna.Reed@northmoor.example"); self.assertEqual(self.back(), {"addresses": 1, "answers": 1})
        self.assertEqual((self.p(), self.state()), (("anna.reed@northmoor.example", "Verified"), [("C1", "C1", "verified")]))
        closer.run(self.d, DAY); self.assertEqual(self.send(), {"clay": "nobody to send"}); a = leads.about(self.d)["clay"]; self.assertEqual(a["state"], "good"); self.assertIn("1 verified", a["say"])

    def test_nobody_goes_twice(self):
        self.send(); self.b.says("C1", "Done: no email found"); self.assertEqual(self.back(), {"answers": 1}); self.assertEqual((self.p()[0], self.state()[0][2]), ("", "no address found"))
        self.assertEqual(self.send(NOW + dt.timedelta(days=9)), {"clay": "nobody to send"}); self.assertEqual(len(self.b.ticks), 1)
        self.d.execute("delete from clay"); self.assertEqual(self.send(), {"went to Clay before": 1}); self.assertEqual(len(self.b.ticks), 1)          # the sheet knows it too

    def test_only_a_clear_yes_brings_an_address(self):
        for status in ("Done: unknown, hold", "Done: do not send", "Excluded: Open deal or active client", "Check: LinkedIn shows a different company", "Sent to Clay", ""):
            self.b.says("C1", status, "a@b.example"); self.back(); self.assertEqual(self.p()[0], "", status)
        self.b.says("C1", "Skipped: verified on 2026-12-01", "a@b.example"); self.back(); self.assertEqual(self.p(), ("a@b.example", "Verified"))        # Pat ticked this one himself

    def test_who_must_not_be_written_to_gets_no_address(self):
        self.b.says("C1", "Done: verified", "a@b.example"); self.d.execute("insert into blocks(kind, value) values ('email', 'a@b.example')"); self.assertEqual(self.back(), {"addresses": 0}); self.assertEqual(self.p()[0], "")

    def test_who_does_not_go(self):
        for k, why in (({"Outreach_permission": "Do not contact"}, "not for Clay"), ({"Outreach_status": "Opted out"}, "not for Clay"), ({"Employer_check_(export_1_Jan)": "Check employer: signals conflict"}, "not for Clay"), ({"link": "https://linkedin.com/in/other"}, "another person in the sheet"),
                       ({"i": "C5"}, "not in the sheet yet"), ({"Send_to_Clay": True}, "went to Clay before"), ({"Work_email": "a@b.example", "Email_status": "Verified"}, "verified in the sheet already")):
            self.b = Book(row(**k)); self.assertEqual(self.send(), {why: 1}); self.assertEqual((self.b.ticks, self.state()), ([], []))
        self.b = Book(row(), row()); self.assertEqual(self.send(), {"not in the sheet yet": 1})                                     # the same number twice
        self.b = Book(row()); closer.decide(self.d, "A1", "C1", "skip", ""); self.assertEqual(self.send(), {"clay": "nobody to send"})

    def test_only_countries_with_email(self):
        self.d.execute("update people set country = 'Germany'"); closer.run(self.d, DAY); self.assertEqual(self.send(), {"clay": "nobody to send"})
        with mock.patch.dict(clay.CFG, countries="all"): self.assertEqual(self.send(), {"sent to Clay": 1})

    def test_the_limits(self):
        with mock.patch.dict(clay.CFG, per_day=0): self.assertEqual(self.send(), {"wait for tomorrow": 1})
        self.d.executemany("insert into clay(person_id, theirs, state, at) values (?, ?, ?, ?)", [(f"x{i}", f"x{i}", "verified", "2026-12-29 08:00:00") for i in range(clay.CFG["per_day"])])
        self.assertEqual(self.send(), {"wait for tomorrow": 1}); self.assertEqual(self.send(NOW + dt.timedelta(days=1)), {"sent to Clay": 1})

    def test_when_clay_does_not_answer_nobody_new_goes(self):
        self.d.executemany("insert into clay(person_id, theirs, state, at) values (?, ?, 'sent', '2026-12-20 08:00:00')", [(f"x{i}", f"x{i}") for i in range(clay.CFG["most_waiting"])])
        self.assertEqual(self.send(), {"wait": 1}); self.back(); a = clay.about(self.d); self.assertEqual(a["state"], "look"); self.assertIn("credits", a["say"])

    def test_when_clay_finds_nothing_only_one_goes_each_day(self):
        self.d.executemany("insert into clay(person_id, theirs, state, at, answered_at) values (?, ?, ?, '2026-12-20 08:00:00', ?)", [("x", "x", "verified", "2026-12-20 09:00:00"), *((f"x{i}", f"x{i}", "no address found", "2026-12-21 09:00:00") for i in range(clay.CFG["empty"]))])
        self.assertTrue(clay.dry(self.d)); self.back(); a = clay.about(self.d); self.assertEqual(a["state"], "look"); self.assertIn("only one person", a["say"])
        self.d.execute("insert into clay(person_id, theirs, state, at) values ('y', 'y', 'sent', '2026-12-29 08:00:00')"); self.assertEqual(self.send(), {"wait for tomorrow": 1}); self.assertEqual(self.send(NOW + dt.timedelta(days=1)), {"sent to Clay": 1})
        self.d.execute("update clay set state = 'verified', answered_at = '2026-12-30 09:00:00' where person_id = 'y'"); self.assertFalse(clay.dry(self.d))                              # it works again

    def test_the_tab_was_sorted_in_between(self):
        self.b.sorted = True; self.assertIn("rows moved", self.send()["tries again"]); self.assertEqual((self.b.ticks, self.state()), ([], [])); self.assertEqual(self.send(), {"sent to Clay": 1}); self.assertEqual(self.b.ticks, ["'LEADS'!J2"])

    def test_a_run_that_broke(self):
        with mock.patch.object(self.b, "tick", side_effect=RuntimeError("Google answered 500")): self.assertIn("500", self.send()["tries again"])
        self.assertEqual(self.state()[0][2], "ticking"); self.back(); self.assertEqual(self.state(), []); self.assertEqual(self.send(), {"sent to Clay": 1})      # the tick never arrived
        self.d.execute("update clay set state = 'ticking'"); self.back(); self.assertEqual(self.state()[0][2], "sent")                                           # it did arrive

    def test_people_of_the_engine_have_another_number_there(self):
        self.d.execute("insert into sheet_rows(tab, ours, theirs, state) values ('leads', 'C1', 'C77', 'added')"); self.b = Book(row("C77")); self.assertEqual(self.send(), {"sent to Clay": 1}); self.assertEqual(self.state(), [("C1", "C77", "sent")])
        self.b.says("C77", "Done: verified", "a@b.example"); self.assertEqual(self.back(), {"addresses": 1, "answers": 1})

    def test_off(self):
        self.assertIn("missing", clay.send(self.d, None, {})["clay"]); self.assertIn("missing", clay.back(self.d, None, {})["clay"])
        with mock.patch.dict(clay.CFG, on=False): self.assertEqual((self.send(), self.back()), ({"clay": "off"},) * 2)
        self.b.rows[0][10] = "Something else"; self.assertIn("Clay status", self.send()["stopped"]); self.assertEqual(clay.about(self.d)["state"], "look")

    def test_paused_nobody_goes_and_answers_still_come(self):
        with mock.patch.dict(clay.CFG, send=False):
            self.assertEqual((self.send(), self.b.ticks, self.state()), ({"clay": "sending is paused"}, [], []))
            self.b.says("C1", "Done: verified", "a@b.example"); self.assertEqual(self.back(), {"addresses": 1}); a = clay.about(self.d); self.assertEqual(a["state"], "look"); self.assertIn("paused", a["say"])

    def test_only_the_tick_is_pressed(self):
        g = sheet.Google.__new__(sheet.Google); g._ask = mock.Mock(); g.tick(["'LEADS'!AF7"]); self.assertEqual(g._ask.call_args.kwargs["json"], {"valueInputOption": "RAW", "data": [{"range": "'LEADS'!AF7", "values": [[True]]}]})


if __name__ == "__main__":
    unittest.main()
