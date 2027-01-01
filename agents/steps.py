"""The steps of one run. A step that breaks does not stop the others: it is written down, Pat is told once, and only the steps that need it wait for the next run (config/run.json)."""
import json
import pathlib
import traceback

from . import store

CFG = json.loads((store.ROOT / "config" / "run.json").read_text())


class Steps:
    def __init__(self, db, go_on: bool = True):
        """go_on: False for one step started by hand. Then the error is shown as it is."""
        self.db, self.go_on, self.broke, self.out = db, go_on, {}, set()                              # broke: what raised an error. out: every step that later ones can't build on

    def __call__(self, name: str, work, show: str = "", most: int = 0, quiet: bool = False):
        """-> what the step gave, or None. show: the first word in the log. most: seconds for one question to the database, 0 is no limit. quiet: what it gave is not printed"""
        show, who = f"{show or name:<8}", getattr(self.db, "who", "")
        if lost := [n for n in CFG["needs"].get(name, ()) if n in self.out]:
            self.out.add(name)
            print(show, "waits for the next run, because this did not work:", ", ".join(lost), flush=True)
            return None
        try:
            self._limit(most)
            got = work()
            if got is not None and not quiet:
                print(show, *(got if isinstance(got, tuple) else (got,)), flush=True)
            if isinstance(got, dict) and any(str(v).startswith("failed") for v in got.values()):       # the Guard and lemlist say it in their numbers and leave their run open
                self.out.add(name)
            return got
        except Exception as e:
            self.out.add(name)
            self.broke[name] = type(e).__name__
            last = traceback.extract_tb(e.__traceback__)[-1]
            print(show, "failed:", type(e).__name__, str(e)[:300], f"({pathlib.Path(last.filename).name}:{last.lineno})", flush=True)
            if not self.go_on or not self._tidy():                                                     # without the database no step can keep what it does, and lemlist would get people whom nobody wrote down
                raise
            self.db.who = who                                                                          # the history must not say that the broken step did what comes next
            return None
        finally:
            if most and not self._gone():
                self._limit(0)

    def _gone(self) -> bool:
        return hasattr(self.db, "pg") and self.db.pg.closed

    def _limit(self, seconds: int):
        if hasattr(self.db, "pg"):
            self.db.pg.execute(f"set statement_timeout = '{int(seconds)}s'")

    def _tidy(self) -> bool:
        """Takes back what the broken step left half done. -> can the run go on?"""
        if self._gone():
            return False
        if not hasattr(self.db, "pg"):
            self.db.rollback()
        elif self.db.pg.info.transaction_status.name != "IDLE":
            self.db.pg.execute("rollback")
        return True

    def save(self):
        """Keeps what broke for the website and the mail. new: it did not break in the run before."""
        row = self.db.execute("select value from settings where name = 'broken'").fetchone()
        before = json.loads(row[0]) if row else {}
        now = {n: {"why": why, "new": n not in before} for n, why in self.broke.items()}
        if now or before:
            with self.db:
                self.db.execute("insert into settings(name, value) values ('broken', ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (json.dumps(now),))
