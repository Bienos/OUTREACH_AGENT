"""Job adverts whose words no rule understood, read by the AI. All companies are invented and the AI is a pretend one."""
import datetime as dt
import json
import subprocess
import sys
import unittest
from unittest import mock

import requests

from agents import advert_line, advert_reader as reader, matcher, scout, searcher, store

from engine import company, score

from .test_agents import DAY, db

NOW = dt.datetime(2026, 12, 29, 12, tzinfo=dt.timezone.utc)
TEXT = "Du blir en del av et sterkt fagmiljø. Ditt første oppdrag blir i transformasjonsprogrammet for oppgjør. We offer fruit and coffee."
WORDS = "Ditt første oppdrag blir i transformasjonsprogrammet for oppgjør"
on = lambda **k: mock.patch.dict(reader.CFG, {"on": True, "trial": 0, **k})


def says(*finds, cost=0.001):
    def ask(system, content, want, key, bill, tools=None): ask.asked.append(content); bill.usd += cost; return {"finds": list(finds)}
    ask.asked = []; return ask


def advert(n, title="Senior Java Developer", body=TEXT, place="Oslo, Norway", published="2026-12-20"): return dict(item=str(n), title=title, body=body, link=f"https://jobs.example/{n}", published=published, company="", country="", place=place)


class Loading(unittest.TestCase):
    def test_each_part_of_the_engine_can_be_loaded_first(self):
        """On 2 January 2027 two modules needed each other, and only the order of the tests hid it."""
        for name in sorted(p.stem for p in (store.ROOT / "agents").glob("*.py") if p.stem != "__init__"):
            r = subprocess.run([sys.executable, "-c", f"import agents.{name}"], capture_output=True, text=True, cwd=store.ROOT); self.assertEqual(r.returncode, 0, f"{name}: {r.stderr[-300:]}")


class Telling(unittest.TestCase):
    def test_only_the_sentences_that_may_say_something(self):
        self.assertEqual(advert_line.telling(TEXT), WORDS + "."); self.assertEqual(advert_line.telling("We like tea. Our mission to transform the way people shop is great."), "")
        for t in ("Experience with migration of legacy systems is a plus here.", "Alle sind willkommen, unabhängig von Migrationshintergrund oder Alter."): self.assertEqual(advert_line.telling(t), "", t)
        self.assertLessEqual(len(advert_line.telling("We replace our old billing system with a new one. " * 90)), reader.CFG["letters"] + 90)

    def test_which_adverts_wait(self):
        see = lambda items, finds=(), known=(): [i["item"] for i in advert_line.waiting(items, list(finds), set(known), lambda i: i["title"] != "Nurse", DAY)]
        self.assertEqual(see([advert(1), advert(2), advert(3, "Nurse"), advert(4, "Tester", body="We like tea."), advert(5, "Architect", published="2025-01-01"), advert(6, "Cloud Engineer", published="")]), ["1", "6"])          # 2 is the same job in another town
        self.assertEqual(see([advert(1)], known=["1"]), []); self.assertEqual(see([advert(1)], [{"signal": "Rebuilding the software"}]), []); self.assertEqual(see([advert(1)], [{"signal": "Several open jobs"}]), ["1"])


class Line(unittest.TestCase):
    """From the job list of a company to the AI"""
    def setUp(self):
        self.d = db(); self.addCleanup(self.d.close); self.d.execute("delete from sources"); self.d.execute("insert into sources(id, name, reader, address, account_id, country) values ('jobs:A2', 'Jobs', 'greenhouse', 'x', 'A2', 'Norway')")
        self.d.execute("insert into lines(account_id, name, state, fits) values ('A2', 'Fjordkraft Pay AS', 'x', 'yes')"); self.d.commit()
    def search(self, *items):
        self.d.execute("update sources set next_at = '1970-01-01'"); self.d.commit()
        with mock.patch.dict(searcher.READERS, {"greenhouse": lambda web, s: list(items)}): return searcher.run(self.d, web=object(), today=DAY, workers=1, say=lambda *a, **k: None)
    def rows(self): return {r["item"]: r["state"] for r in self.d.execute("select item, state from to_read")}
    def answer(self, **k): return {"number": 0, "signal": "Replacing an old system", "exact_words": WORDS, "grade": 8, **k}

    def test_nothing_waits_when_nobody_reads(self):
        with on(on=False): self.search(advert(1)); self.assertEqual(self.rows(), {}); self.assertEqual(reader.run(self.d, says(), "k", NOW), {"adverts": "off"})
        with on(): self.assertEqual(reader.run(self.d, says(), "", NOW) if not reader.os.environ.get("ANTHROPIC_API_KEY") else {"adverts": "off"}, {"adverts": "off"})

    def test_only_companies_that_fit(self):
        self.d.execute("update lines set fits = 'low'")
        with on(): self.search(advert(1)); self.assertEqual(self.rows(), {})

    def test_from_the_advert_to_the_signal(self):
        with on():
            self.assertEqual(self.search(advert(1), advert(2, "Nurse"))["adverts for the AI"], 1); ask = says(self.answer()); n = reader.run(self.d, ask, "k", NOW); self.assertEqual((n["read"], n["saved"], n["still waiting"]), (1, 1, 0))
            self.assertIn("0. [Fjordkraft Pay AS] Senior Java Developer", ask.asked[0]); self.assertNotIn("fruit", ask.asked[0]); matcher.Matcher(self.d, DAY).run()
            s = self.d.execute("select * from signals").fetchone(); self.assertEqual((s["account_id"], s["signal"], s["sure"], s["proof"]), ("A2", "Replacing an old system", "certain", WORDS)); self.assertTrue(s["title"].startswith("A job advert names"))
            self.search(advert(1)); self.assertEqual(reader.run(self.d, says(), "k", NOW), {"adverts": "nothing to read"}); self.assertEqual(self.rows(), {"1": "found"})          # each advert is paid for once

    def test_the_grade_decides_and_counts_in_the_points(self):
        with on():
            self.search(advert(1)); n = reader.run(self.d, says(self.answer(grade=6)), "k", NOW); self.assertEqual((n.get("saved", 0), n["too weak"]), (0, 1)); self.assertEqual(reader.wrong(self.answer(grade=11), TEXT), "too weak")
            self.search(advert(1), advert(2, "Cloud Engineer")); reader.run(self.d, says(self.answer(grade=8)), "k", NOW); matcher.Matcher(self.d, DAY).run(); s = self.d.execute("select * from signals").fetchone()
            self.assertEqual(s["how"], "Read by AI in a job advert, grade 8 of 10"); full = score.points({"short": s["signal"], "date": DAY.isoformat(), "proof": "Page opened"}, DAY)["points"]; self.assertEqual(s["points"], round(full * 0.8, 1))
            row = self.d.execute(company.SIGNALS + " where s.id = ?", (s["id"],)).fetchone(); x = company.signal(row); self.assertEqual((x["grade"], x["proof"], x["use"]), (8, "Page opened", "Yes")); self.assertEqual(score.points(x, DAY)["points"], s["points"])

    def test_a_signal_without_a_grade_counts_in_full(self): x = {"short": "Data project", "date": "2026-12-28", "proof": "Page opened"}; self.assertEqual(score.points(x, DAY), score.points({**x, "grade": None}, DAY)); self.assertEqual(score.points({**x, "grade": 5}, DAY)["points"], score.points(x, DAY)["points"] / 2)

    def test_it_stays_fresh_as_long_as_the_advert_stands_there(self):
        with on():
            self.search(advert(1)); reader.run(self.d, says(self.answer()), "k", NOW); matcher.Matcher(self.d, DAY).run(); self.d.execute("update still_open set at = '2026-12-01'"); self.search(advert(1))
            self.assertEqual(self.d.execute("select at from still_open").fetchone()[0], DAY.isoformat()); self.search(advert(9, "Nurse")); self.assertEqual(self.rows(), {})

    def test_what_the_advert_does_not_prove_is_thrown_away(self):
        with on():
            self.search(advert(1)); n = reader.run(self.d, says(self.answer(exact_words="We are replacing the whole core banking system now")), "k", NOW); self.assertEqual((n.get("saved", 0), n["words not in the advert"]), (0, 1))
            body = "You replace the legacy systems of our customers in many countries with your team."; self.assertEqual(reader.wrong({"grade": 9, "exact_words": body[:-1]}, body), "about the systems of customers"); self.assertEqual(reader.wrong({"grade": 9, "exact_words": "too short"}, "too short"), "words not in the advert")

    def test_what_we_know_already_is_not_saved_again(self):
        self.d.execute("insert into signals(account_id, signal, title, published) values ('A2', 'Replacing an old system', 't', '2026-12-10')")
        with on(): self.search(advert(1)); n = reader.run(self.d, says(self.answer()), "k", NOW); self.assertEqual((n.get("saved", 0), n["known already"]), (0, 1))

    def test_the_money_of_the_month_and_a_service_that_does_not_answer(self):
        with on(batch=1, month_usd=0.0015):
            self.search(advert(1), advert(2, "Cloud Engineer"), advert(3, "Data Engineer")); n = reader.run(self.d, says(), "k", NOW); self.assertEqual((n["read"], n["still waiting"]), (2, 1)); self.assertIn("rests", reader.run(self.d, says(), "k", NOW)["adverts"])
        with on(month_usd=9):
            def down(*a, **k): raise requests.ConnectionError("down")
            def odd(*a, **k): raise ValueError("no form")
            reader.run(self.d, down, "k", NOW); self.assertEqual(list(self.rows().values()).count("new"), 1); reader.run(self.d, odd, "k", NOW); reader.run(self.d, odd, "k", NOW); self.assertIn("no answer", self.rows().values())

    def test_the_trial_shows_answers_and_changes_nothing(self):
        with on(on=False, trial=2):
            self.search(advert(1)); self.assertIn("1 wait", reader.run(self.d, says(), "k", NOW)["adverts"]); self.search(advert(1), advert(2, "Cloud Engineer"))
            n = reader.run(self.d, says(self.answer(), self.answer(number=1, exact_words="Something that does not stand in the advert")), "k", NOW); self.assertEqual((n["tried"], n["trial: a change"], n["trial: words not in the advert"]), (2, 1, 1))
            kept = json.loads(self.d.execute("select value from settings where name = 'advert trial'").fetchone()[0]); self.assertEqual((kept["tried"], len(kept["answers"]), kept["answers"][0]["firm"]), (2, 2, "Fjordkraft Pay AS"))
            self.assertEqual(self.d.execute("select count(*) from finds").fetchone()[0], 0); self.assertEqual(set(self.rows().values()), {"new"}); self.assertEqual(reader.run(self.d, says(), "k", NOW), {"adverts": "off"}); self.search(advert(3, "Data Engineer")); self.assertNotIn("3", self.rows())          # once

    def test_a_trial_takes_from_every_company(self): self.assertEqual([r["n"] for r in reader.spread([{"source_id": s, "n": n} for s, n in (("a", 1), ("a", 2), ("a", 3), ("b", 4))], 3)], [1, 4, 2])

    def test_the_cost_stands_on_the_page(self): self.assertIn("adverts", scout.AI["agents"]); self.assertLess(reader.CFG["month_usd"], 5.01)


if __name__ == "__main__":
    unittest.main()
