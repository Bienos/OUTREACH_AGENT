"""A step that breaks does not stop the others, and a new run waits for one that is just being stopped."""
import contextlib
import io
import pathlib
import re
import runpy
import sys
import tempfile
import threading
import unittest
from unittest import mock

from agents import steps, store
from engine import alarm
from tests.test_history import SERVER, empty

ENV = {"DATABASE_URL": "", "LEMLIST_API_KEY": "", "ANTHROPIC_API_KEY": "", "PIPEDRIVE_API_TOKEN": "", "TREG_TOKEN": "", "WRITER_LIMIT": "0", "RENDER": "", "READER_TRY": ""}


def bang(*a, **k): raise RuntimeError("planted")


class One(unittest.TestCase):
    def setUp(self):
        self.d, self.out = empty(), io.StringIO(); self.addCleanup(self.d.close)
        quiet = contextlib.redirect_stdout(self.out); quiet.__enter__(); self.addCleanup(quiet.__exit__, None, None, None)
        self.step = steps.Steps(self.d)

    def test_the_next_step_runs_and_nothing_half_done_stays(self):
        def half():
            store.start(self.d, "searcher"); self.d.__enter__(); self.d.execute("insert into settings(name, value) values ('half', '1')"); bang()
        who = self.d.who
        self.assertIsNone(self.step("Searcher", half)); self.assertEqual(self.step("Scout", lambda: {"read": 1}), {"read": 1})
        self.assertEqual((self.step.broke, self.d.who), ({"Searcher": "RuntimeError"}, who)); self.assertIsNone(self.d.execute("select 1 from settings where name = 'half'").fetchone())
        self.assertRegex(self.out.getvalue(), r"Searcher failed: RuntimeError planted \(test_steps\.py:\d+\)\nScout    \{'read': 1\}")

    def test_nobody_is_approved_when_clients_or_answers_were_not_looked_up(self):
        never = mock.Mock()
        self.step("Guard", lambda: {"guard": "failed, the old check stays: timeout"}); self.step("Approver people", never); self.step("Approver texts", never)
        never.assert_not_called(); self.assertEqual(self.step.broke, {}); self.assertIn("waits for the next run, because this did not work: Guard", self.out.getvalue())
        other = steps.Steps(self.d); other("Guard", lambda: {"guard": "checked already today"}); other("Lemlist", lambda: {"lemlist": "failed: RuntimeError"}); other("Approver texts", never); never.assert_not_called()
        other("Approver people", never); other("Writer", never); self.assertEqual(never.call_count, 2)

    def test_nothing_that_costs_money_goes_on_without_the_closer(self):
        never = mock.Mock(); self.step("Closer", bang)
        for name in ("Treg", "Writer", "Clay sent", "Approver people"): self.step(name, never)
        never.assert_not_called(); self.step("Sheet", lambda: {}); self.assertEqual(list(self.step.broke), ["Closer"])

    def test_a_step_started_by_hand_shows_its_error(self):
        with self.assertRaises(RuntimeError): steps.Steps(self.d, go_on=False)("Closer", bang)

    def test_it_is_told_once_and_goes_away(self):
        self.step("Persons", bang); self.step.save(); say, new = alarm.after_run(self.d, ""); self.assertEqual((say, new), (["The numbers of the people stopped with an error in the last run. The other steps went on."], True))
        again = steps.Steps(self.d); again("Persons", bang); again.save(); say, new = alarm.after_run(self.d, ""); self.assertEqual((len(say), new), (1, False))
        steps.Steps(self.d).save(); self.assertEqual(alarm.after_run(self.d, ""), ([], False))

    def test_a_step_that_left_its_run_open_is_said_once(self):
        def opened(): store.start(self.d, "searcher"); bang()
        self.step("Searcher", opened); self.step.save(); self.assertEqual(alarm.after_run(self.d, ""), (["The Searcher did not finish its last run. It tries again every hour."], True))

    def test_every_step_of_the_run_has_a_name(self):
        used = set(re.findall(r'step\("([^"]+)"', (store.ROOT / "run.py").read_text())); self.assertEqual(used, set(steps.CFG["names"]))
        self.assertLessEqual({n for k, v in steps.CFG["needs"].items() for n in (k, *v)}, used)

    @unittest.skipUnless(SERVER, "needs a Postgres database for tests")
    def test_one_question_may_not_take_for_ever(self):
        ask = lambda: self.d.execute("select current_setting('statement_timeout')").fetchone()[0]
        self.assertEqual((self.step("Search", ask, most=180), ask()), ("3min", "0"))

    @unittest.skipUnless(SERVER, "needs a Postgres database for tests")
    def test_without_the_database_the_run_ends(self):
        d = store.connect(SERVER); step = steps.Steps(d); pid = d.execute("select pg_backend_pid()").fetchone()[0]; self.d.execute("select pg_terminate_backend(?)", (pid,))
        with self.assertRaises(Exception): step("Lemlist", lambda: d.execute("select 1"))

    @unittest.skipUnless(SERVER, "needs a Postgres database for tests")
    def test_a_new_run_waits_for_the_old_one_but_not_for_ever(self):
        old = store.connect(SERVER); self.assertTrue(old.only_run()); self.assertFalse(self.d.only_run()); self.assertFalse(self.d.only_run(0.3, 0.1))
        t = threading.Timer(0.5, old.close); t.start(); self.assertTrue(self.d.only_run(20, 0.1)); t.join()


class Whole(unittest.TestCase):
    def go(self, *broken, what="once"):
        with tempfile.TemporaryDirectory() as t, contextlib.ExitStack() as s:
            s.enter_context(mock.patch.dict("os.environ", {**ENV, "SIGNAL_DB": str(pathlib.Path(t) / "x.db")})); s.enter_context(mock.patch.object(sys, "argv", ["run.py", what]))
            for name in broken: s.enter_context(mock.patch(name, bang))
            out = s.enter_context(contextlib.redirect_stdout(io.StringIO()))
            try: runpy.run_path(str(store.ROOT / "run.py"), run_name="__main__"); end = ""
            except SystemExit as e: end = str(e.code)
            return out.getvalue(), end

    def test_a_run_with_many_broken_steps_comes_to_its_end(self):
        out, end = self.go("agents.leads.run", "agents.searcher.run", "agents.scout.run", "agents.checker.run", "agents.watcher.run", "agents.letters.run", "agents.sheet.run", "agents.crm.run")
        self.assertEqual(out.count(" failed: RuntimeError planted"), 8); self.assertIn("Something new is broken", end)
        for word in ("Matcher  {", "Closer   {", "Writer   {", "Saved in the database", "Problem  The Searcher stopped"): self.assertIn(word, out)
        self.assertIn("Clay     waits for the next run, because this did not work: Sheet", out)

    def test_by_hand_the_error_comes_out(self):
        with self.assertRaises(RuntimeError): self.go("agents.closer.run", what="close")
