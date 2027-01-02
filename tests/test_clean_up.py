"""What older rules saved wrongly is corrected once, and only in the database that has it."""
import unittest
from unittest import mock

from engine import clean_up, company

from .test_agents import DAY, db

STEP = {"steps": [{"name": "x", "before": "2026-12-31 14:00", "wrong company": [1, 2, 3], "country unknown": [1], "size": {"N1": 2025}}]}


class CleanUp(unittest.TestCase):
    def test_it_marks_once_and_never_overrules_a_person(self):
        d = db(); d.execute("insert into accounts(id, name, country, people, origin) values ('N1', 'Quillfeather', 'United Kingdom', 2025, 'found by the Searcher')"); d.execute("insert into facts(account_id, field, value) values ('N1', 'people', '2025')")
        for i, (source, at) in enumerate((("news", "2026-12-30 10:00:00"), ("news", "2026-12-30 10:00:00"), ("news", "2027-01-05 10:00:00")), 1): d.execute("insert into signals(id, account_id, signal, title, source_id, saved_at) values (?, 'N1', 'Takeover done', 'x', ?, ?)", (i, source, at))
        d.execute("insert into signal_reviews(signal_id, answer) values (2, 'right')"); d.commit()
        with mock.patch.dict(clean_up.CFG, STEP):
            self.assertEqual(clean_up.run(d), {"marked": 1, "countries emptied": 1, "sizes emptied": 1}); self.assertEqual(clean_up.run(d), {})
        self.assertEqual({r[0]: r[1] for r in d.execute("select signal_id, answer from signal_reviews")}, {1: "wrong company", 2: "right"})          # 3 came later, so it is another one
        self.assertEqual(tuple(d.execute("select country, people from accounts where id = 'N1'").fetchone()), ("", None)); self.assertEqual(d.execute("select count(*) from facts").fetchone()[0], 0)

    def test_a_source_that_was_none_is_not_read_any_more(self):
        d = db(); d.execute("insert into sources(id, name, reader, address, active) values ('news:N1', 'x', 'rss', 'https://trk.counter.example/1', 1)"); d.commit()
        with mock.patch.dict(clean_up.CFG, {"steps": [{"name": "y", "before": "2026-12-31 14:00", "sources off": ["news:N1", "news:N2"]}]}):
            self.assertEqual(clean_up.run(d), {"sources off": 1})
        self.assertEqual(d.execute("select active from sources where id = 'news:N1'").fetchone()[0], 0)

    def test_sources_that_nobody_asked_have_their_turn_once(self):
        d = db(); put = lambda i, state, count=0: d.execute("insert into sources(id, name, reader, address, last_state, last_at, next_at, read_count) values (?, 'x', 'rss', 'https://x.example', ?, '2026-12-29', '2027-01-05', ?)", (i, state, count))
        put("a", "said no: x.example asked us to slow down"); put("b", "said no: answered 403"); put("c", "said no: x.example asked us to slow down", 7); d.commit()
        with mock.patch.dict(clean_up.CFG, {"steps": [{"name": "z", "before": "2027-01-02 12:00", "ask again": "asked us to slow down"}]}): self.assertEqual(clean_up.run(d), {"sources asked again": 1}); self.assertEqual(clean_up.run(d), {})
        self.assertEqual({r[0] for r in d.execute("select id from sources where id in ('a', 'b', 'c') and next_at < '2027'")}, {"a"})

    def test_a_company_that_is_no_consultant_gets_its_sector_once(self):
        d = db(); put = lambda i, sector, at="2026-12-20": d.execute("insert into accounts(id, name, country, people, sector, website, added_at) values (?, ?, 'Germany', 4000, ?, 'https://www.quill.example/de', ?)", (i, i, sector, at))
        put("A91", "Consulting & IT Services"); put("A92", "Banking"); put("A93", "Consulting & IT Services", "2027-02-01"); d.commit()
        with mock.patch.dict(clean_up.CFG, {"steps": [{"name": "s", "before": "2027-01-02 12:00", "from": "Consulting & IT Services", "sector": {"SaaS": ["A91", "A92", "A93", "A94"]}}]}): self.assertEqual(clean_up.run(d), {"sectors corrected": 1}); self.assertEqual(clean_up.run(d), {})
        self.assertEqual([r[0] for r in d.execute("select sector from accounts where id in ('A91', 'A92', 'A93') order by id")], ["SaaS", "Banking", "Consulting & IT Services"])                      # somebody changed the second one, and the third is another one
        self.assertEqual([tuple(r) for r in d.execute("select value, link from facts where account_id = 'A91'")], [("SaaS", "https://quill.example/")])

    def test_the_real_list_gives_each_company_one_known_sector(self):
        ids = [i for s in clean_up.CFG["steps"] for v in s.get("sector", {}).values() for i in v]; self.assertEqual(len(ids), len(set(ids))); self.assertTrue(all(i[0] in "AN" and i[1:].isdigit() for i in ids))
        self.assertNotIn("Consulting & IT Services", [k for s in clean_up.CFG["steps"] for k in s.get("sector", {})])

    def test_the_real_list_holds_only_numbers_and_known_answers(self):
        for s in clean_up.CFG["steps"]:
            self.assertEqual(set(s) - {"name", "before", "country unknown", "size", "sources off", "join", "banner", "ask again", "sector", "from", "about_sector"} - company.WRONG, set()); self.assertTrue(all(isinstance(i, int) for k in company.WRONG for i in s.get(k, [])))


if __name__ == "__main__":
    unittest.main()
