"""The history writes itself. TEST_DATABASE_URL tries it with Postgres too."""
import datetime as dt
import os
import pathlib
import re
import tempfile
import unittest
from unittest import mock

from agents import closer, store
from engine import company, example, history

DAY = dt.date(2026, 12, 29)
SERVER = os.environ.get("TEST_DATABASE_URL", "")


def empty():
    d = store.connect(SERVER or ":memory:")
    if SERVER:
        d.execute("truncate " + ", ".join(store.TABLES) + " restart identity")
    return d


class History(unittest.TestCase):
    def setUp(self):
        self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY); self.d.execute("delete from history")

    def rows(self, **q):
        where = " and ".join(f"{k} = ?" for k in q) or "1 = 1"
        return [(r["account_id"], r["what"], r["field"], r["was"], r["now"], r["who"]) for r in self.d.execute(f"select * from history where {where} order by id", tuple(q.values()))]

    def test_a_new_state_and_new_points_are_kept_with_what_was_before(self):
        before = self.d.execute("select state, score from lines where account_id = 'E01'").fetchone()
        run = store.start(self.d, "guard"); self.d.execute("insert into contacts(account_id, kind, what) values ('E01', 'client', 'x')"); company.refresh(self.d, "E01", DAY); store.finish(self.d, run, {})
        self.assertIn(("E01", "lines", "state", before["state"], "Not now", "guard"), self.rows(what="lines")); self.assertEqual(self.d.who, "engine")

    def test_an_agent_that_calls_another_one_gets_its_name_back(self):
        a = store.start(self.d, "writer"); b = store.start(self.d, "finder"); store.finish(self.d, b, {}); self.assertEqual(self.d.who, "writer"); store.finish(self.d, a, {}); self.assertEqual(self.d.who, "engine")

    def test_nothing_new_writes_nothing(self):
        company.refresh(self.d, today=DAY); company.refresh(self.d, today=DAY); self.assertEqual(self.rows(), [])

    def test_the_second_decision_does_not_hide_the_first(self):
        who = self.d.execute("select person from outreach where account_id = 'E01'").fetchone()[0]; self.d.who = "website"
        for x in ("approve", "approve", "skip"): self.assertTrue(closer.decide(self.d, "E01", who, x, ""))
        self.assertEqual([r[2:] for r in self.rows(what="decisions")], [("decision", "", "approve", "website"), ("decision", "approve", "skip", "website")])
        self.assertEqual({r["person"] for r in self.d.execute("select person from history where what = 'decisions'")}, {who})

    def test_a_person_who_changes_the_job(self):
        self.d.execute("update people set title = 'Chief Information Officer', email_state = 'Bounced' where id = 'P0001'")
        self.assertEqual({r[2:5] for r in self.rows(person="P0001")}, {("title", "Chief Technology Officer", "Chief Information Officer"), ("email_state", "Verified", "Bounced")})

    def test_no_name_and_no_address_stand_in_it(self):
        self.d.execute("update people set email = 'new@northmoor.example', last = 'Otherwise' where id = 'P0001'"); self.assertEqual(self.rows(), [])
        self.assertFalse({f for *_, fields in history.WATCH.values() for f in fields} & {"email", "first", "last", "linkedin", "name", "text", "note"})

    def test_it_begins_once_with_where_everybody_stands(self):
        n = self.d.execute("select count(*) from lines where score is not null").fetchone()[0]
        self.assertEqual((history.begin(self.d), history.begin(self.d)), (2 * n, 0)); self.assertEqual({r[5] for r in self.rows()}, {history.START})

    def test_the_lines_say_when_they_were_worked_out_without_being_written_again(self):
        self.d.execute("update lines set at = '2020-01-01 00:00:00'"); company.refresh(self.d, today=DAY)
        self.assertEqual({r[0] for r in self.d.execute("select distinct at from lines")}, {"2020-01-01 00:00:00"}); self.assertGreater(company.worked_out(self.d), "2026")


class Shape(unittest.TestCase):
    @unittest.skipIf(SERVER, "about the file")
    def test_a_file_from_before_gets_the_triggers_and_keeps_its_rows(self):
        with tempfile.TemporaryDirectory() as t:
            f = str(pathlib.Path(t) / "x.db"); d = store.connect(f); example.fill(d, DAY)
            for r in d.execute("select name from sqlite_master where type = 'trigger'").fetchall(): d.execute(f"drop trigger {r[0]}")
            d.execute("drop table history"); d.execute("pragma user_version = 0"); d.close()
            d = store.connect(f, "website"); self.assertEqual(d.execute("select count(*) from accounts").fetchone()[0], 12); d.execute("delete from history")
            d.execute("update lines set state = 'Wait' where account_id = 'E01'"); self.assertEqual(d.execute("select who from history").fetchone()[0], "website"); d.close()

    def test_every_column_is_really_there(self):
        sql = (store.ROOT / "store.sql").read_text()
        for t, (*_, fields) in history.WATCH.items():
            body = re.search(rf"create table if not exists {t} \((.*?)\);", sql, re.S)[1]
            for f in fields: self.assertRegex(body, rf"\b{f}\b", t)

    @unittest.skipUnless(SERVER, "needs a Postgres database for tests")
    def test_an_older_postgres_gets_what_is_new_once(self):
        d = empty(); d.execute("comment on table history is 'older'"); d.execute("drop index places_source"); d.close()
        d = store.connect(SERVER); self.assertFalse(d._old()); self.assertEqual(d.execute("select count(*) from pg_indexes where indexname = 'places_source' and schemaname = current_schema()").fetchone()[0], 1); d.close()

    @unittest.skipUnless(SERVER, "needs a Postgres database for tests")
    def test_an_upgrade_does_not_wait_for_somebody_who_reads(self):
        d = empty(); d.execute("comment on table history is 'older'"); d.close(); reader = store.connect(SERVER); reader.pg.execute("begin"); reader.execute("select count(*) from accounts").fetchone()
        with mock.patch.object(store, "schema_for_postgres", lambda sql, real=store.schema_for_postgres: "set local lock_timeout = '1s';" + real(sql)): new = store.connect(SERVER)
        self.assertFalse(new._old()); self.assertEqual(new.execute("select count(*) from pg_class where relname = any(%s) and relnamespace = current_schema()::regnamespace and not relrowsecurity".replace("%s", "?"), (store.TABLES,)).fetchone()[0], 0); reader.pg.execute("rollback"); reader.close(); new.close()

    @unittest.skipUnless(SERVER, "needs a Postgres database for tests")
    def test_a_copy_into_an_empty_postgres_brings_the_history_as_it_was(self):
        old = store.connect(":memory:"); example.fill(old, DAY); old.execute("insert into decisions(account_id, person, decision) values ('E01', 'P0001', 'skip')"); old.commit(); new = empty(); out = store.move(old, new)
        self.assertEqual((out["history"], out["people"]), tuple(old.execute(f"select count(*) from {t}").fetchone()[0] for t in ("history", "people"))); new.close()


if __name__ == "__main__":
    unittest.main()
