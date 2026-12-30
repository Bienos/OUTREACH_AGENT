import contextlib
import datetime as dt
import io
import pathlib
import runpy
import sys
import tempfile
import unittest
from unittest import mock

from agents import store
from engine import alarm, dashboard

from .test_agents import DAY, db

NOW = dt.datetime(2026, 12, 29, 12, 0)


class Alarm(unittest.TestCase):
    def setUp(self):
        self.d = db()

    def run_of(self, agent, done=True):
        i = store.start(self.d, agent)
        if done:
            store.finish(self.d, i, {})

    def source(self, i, fails, active=1, gave=True, at="2026-12-29T10:00:00"):
        self.d.execute("insert into sources(id, name, reader, address, fails, active, last_at) values (?,?,'rss','https://x.example',?,?,?)", (i, f"Paper {i}", fails, active, at))
        if gave:
            self.d.execute("insert into signals(account_id, signal, title, source_id) values ('A1', 'Hiring', 'x', ?)", (i,))

    def test_nothing_is_wrong(self):
        self.run_of("guard"); self.source("s1", 1); self.source("s2", 5, gave=False)          # one bad day, and a source that never gave anything
        self.assertEqual(alarm.after_run(self.d, ""), ([], False))

    def test_a_part_that_did_not_finish_is_new_only_once(self):
        self.run_of("guard"); self.run_of("guard", False)
        self.assertEqual(alarm.agents(self.d), [])                                            # it may still be at work
        said, new = alarm.after_run(self.d, ""); self.assertTrue(new); self.assertIn("The Guard", said[0])
        self.run_of("guard", False); self.run_of("closer")
        said, new = alarm.after_run(self.d, ""); self.assertEqual((len(said), new), (1, False))
        self.run_of("guard"); self.assertEqual(alarm.after_run(self.d, ""), ([], False))

    def test_a_source_that_stopped_is_new_only_in_the_run_that_saw_it(self):
        self.source("s1", 2)
        self.assertTrue(alarm.after_run(self.d, "2026-12-29T09:59:00")[1]); self.assertFalse(alarm.after_run(self.d, "2026-12-29T11:00:00")[1])
        for i in range(2, 9):
            self.source(f"s{i}", 6, active=0)
        said = alarm.sources(self.d)[0]["say"]; self.assertIn("8 sources", said); self.assertIn("and 3 more", said)

    def test_an_engine_that_stands_still(self):
        self.assertEqual((alarm.silent("", NOW), alarm.silent("2026-12-29 10:00:00", NOW)), ([], []))
        self.assertIn("5 hours", alarm.silent("2026-12-29 07:00:00", NOW)[0]["say"])

    def test_every_page_shows_it(self):
        self.source("s1", 2)
        d = dashboard.collect(self.d, DAY, {})
        for name, _ in dashboard.PAGES.values():
            self.assertIn("Paper s1", dashboard.view(name, d, {})["alarms"][0]["say"])

    def test_the_server_run_ends_as_failed_after_everything_is_saved(self):
        with tempfile.TemporaryDirectory() as t:
            file = pathlib.Path(t) / "x.db"
            store.connect(str(file)).close()
            def broken(db, **k):
                store.start(db, "guard")
                return {"guard": "failed"}
            env = {"SIGNAL_DB": str(file), "DATABASE_URL": "", "LEMLIST_API_KEY": "", "ANTHROPIC_API_KEY": "", "PIPEDRIVE_API_TOKEN": "", "WRITER_LIMIT": "0", "RENDER": ""}
            for again in (False, True):
                out = io.StringIO()
                with mock.patch.dict("os.environ", env), mock.patch("agents.guard.run", broken), mock.patch.object(sys, "argv", ["run.py", "once"]), contextlib.redirect_stdout(out):
                    if again:
                        runpy.run_path(str(store.ROOT / "run.py"), run_name="__main__")
                    else:
                        with self.assertRaises(SystemExit) as e:
                            runpy.run_path(str(store.ROOT / "run.py"), run_name="__main__")
                        self.assertIn("new", str(e.exception.code))
                self.assertIn("Saved in the database", out.getvalue()); self.assertIn("Problem  The Guard", out.getvalue())
