"""One search for everything and one line of time for each company. TEST_DATABASE_URL tries them with Postgres too."""
import datetime as dt
import json
import tempfile
import unittest

from starlette.testclient import TestClient

from agents import closer, store
from engine import company, example, history, persons, polish, search, timeline
from tests.test_history import SERVER, empty
from web import app as site

DAY = dt.date(2026, 12, 29)


def full(d):
    example.fill(d, DAY)
    d.execute("insert into messages(id, account_id, person, signal_id, given, fields, state) values (1, 'E01', 'P0001', '1', ?, ?, 'approved')", (json.dumps({"person": {"first": "Edda", "last": "Fennimore", "title": "Chief Technology Officer"}, "company": "Northmoor Bank plc"}), json.dumps({"sigSubject": "Your old core", "sigBody1": "Which group moves over the bridge first?"})))
    d.execute("insert into replies(id, account_id, first, last, email, at, preview, text) values ('r1', 'E01', 'Edda', 'Fennimore', 'person1@northmoor.example', '2026-12-28 09:00:00', 'Let us talk', 'Let us talk about the zebra project')")
    persons.refresh(d, DAY); history.keep_sent(d); return search.refresh(d)


class Searching(unittest.TestCase):
    def setUp(self): self.d = empty(); self.addCleanup(self.d.close); self.n = full(self.d)

    def hits(self, q, **k): return [(r["kind"], r["title"]) for r in search.find(self.d, {"q": q, **k})["rows"]]

    def test_every_kind_is_found(self):
        for q, kind in (("northmoor bank", "company"), ("Edda Fennimore technology", "person"), ("retire the current payment", "signal"), ("moves over the bridge", "text"), ("zebra", "answer"), ("backend engineers in munich", "sent")): self.assertIn(kind, {k for k, _ in self.hits(q)}, q)

    def test_marks_order_and_parts_of_words_do_not_matter(self):
        self.assertEqual(self.hits("lodz platnosci")[0], ("company", "Żółta Łódź Płatności S.A.")); self.assertEqual(self.hits("fennimore EDDA")[0][1], self.hits("edda fennimore")[0][1]); self.assertIn(("company", "Hvidsten Finans A/S"), self.hits("vidste"))

    def test_an_address_leads_to_its_person(self): self.assertEqual(self.hits("person1@northmoor.example")[0], ("person", "Edda Fennimore"))

    def test_the_company_stands_before_its_people(self): self.assertEqual(self.hits("northmoor")[0], ("company", "Northmoor Bank plc"))

    def test_signs_of_the_database_are_only_signs(self):
        for q in ("%", "%%", "_a", "!", "a", "", "'; drop"): search.find(self.d, {"q": q})
        self.assertEqual(self.hits("100%zz"), []); self.assertTrue(search.find(self.d, {"q": "x"})["short"])

    def test_one_kind_and_the_pages(self):
        d = search.find(self.d, {"q": "fjordhavn", "kind": "person"}); self.assertEqual((d["found"], len(d["rows"]), d["pages"]), (d["kinds"]["person"], 50, -(-d["found"] // 50))); self.assertGreater(d["all"], d["found"])
        two = search.find(self.d, {"q": "fjordhavn", "kind": "person", "page": "2"}); self.assertFalse({r["ref"] for r in d["rows"]} & {r["ref"] for r in two["rows"]}); self.assertEqual(search.find(self.d, {"q": "fjordhavn", "kind": "nonsense", "page": "-4"})["page"], 1)

    def test_only_what_changed_is_written_again(self):
        self.assertGreater(self.n["person"], 200); self.assertEqual({k for k in search.refresh(self.d)}, {"index"})
        self.d.execute("update people set title = 'Head of Zeppelins' where id = 'P0001'"); self.d.execute("delete from replies"); self.assertEqual({k: v for k, v in search.refresh(self.d).items() if k != "index"}, {"person": 1, "answer gone": 1})
        self.assertEqual(self.hits("zeppelins"), [("person", "Edda Fennimore")]); self.assertEqual(self.hits("zebra"), [])

    def test_who_is_forgotten_is_not_found(self):
        persons.forget(self.d, "P0001"); search.refresh(self.d); self.assertEqual([x for x in self.hits("fennimore") if x[1] == "Edda Fennimore" and x[0] != "person"], []); self.assertEqual(self.hits("zebra") + self.hits("moves over the bridge") + self.hits("person1@northmoor.example"), [])

    @unittest.skipUnless(SERVER, "needs a Postgres database for tests")
    def test_the_index_is_there(self): self.assertTrue(self.n["index"])


class Timeline(unittest.TestCase):
    def setUp(self): self.d = empty(); self.addCleanup(self.d.close); full(self.d)

    def see(self, i="E01", **q): return [e for m in timeline.build(self.d, i, q, DAY)["months"] for e in m["events"]]

    def test_signals_texts_answers_and_decisions_stand_on_one_line(self):
        who = self.d.execute("select person from outreach where account_id = 'E01'").fetchone()[0]; self.d.who = "website"; closer.decide(self.d, "E01", who, "skip", "")
        say = [e["say"] for e in self.see()]
        for x in ("Replacing an old system", "Answer", "Texts are approved", "Skip", "New state", "Points"): self.assertIn(x, say)
        skip = next(e for e in self.see() if e["say"] == "Skip"); self.assertEqual((skip["who"], skip["name"], skip["person"]), ("You, on the website", "Edda Fennimore", "P0001")); self.assertEqual([e["at"] for e in self.see()], sorted((e["at"] for e in self.see()), reverse=True))

    def test_small_steps_of_the_points_are_not_news(self):
        self.d.execute("delete from history")
        for p in (60, 59, 58, 57, 54, 80): self.d.execute("update lines set score = ? where account_id = 'E01'", (p,))
        self.assertEqual([(e["was"], e["now"]) for e in reversed(self.see(show="changes"))], [("", "60"), ("60", "54"), ("54", "80")])

    def test_emails_that_lemlist_forgot_stay(self):
        before = [e["say"] for e in self.see("E10", show="contact")]; self.assertIn("Email sent", before); self.d.execute("delete from wrote"); self.assertEqual([e["say"] for e in self.see("E10", show="contact")], before)

    def test_every_word_of_it_is_there_in_polish(self):
        words = [*search.CFG["kinds"].values(), *search.CFG["groups"].values(), *search.CFG["messages"].values(), *search.CFG["decisions"].values(), *search.CFG["fields"].values(), *search.CFG["who"].values(), "New state", "Points", "Answer", "Email sent"]
        self.assertEqual([w for w in words if w not in polish.WORDS], [])


class Page(unittest.TestCase):
    def setUp(self):
        where = SERVER
        if not where:
            t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); where = t.name + "/x.db"
        d = empty() if SERVER else store.connect(where); full(d); d.close(); self.web = TestClient(site.make(where, lambda: DAY, online=True), base_url="http://127.0.0.1")

    def test_the_pages_open_and_lead_on(self):
        r = self.web.get("/search?q=fennimore").text; self.assertIn('href="/companies/E01/people/P0001"', r); self.assertIn('action="/search"', r); self.assertIn("/search?q=fennimore&amp;kind=person", r)
        for q in ("", "?q=", "?q=a", "?q=%3Cscript%3E", "?q=zzzz&kind=x&page=9"): self.assertEqual(self.web.get("/search" + q).status_code, 200, q)
        self.assertNotIn("<script>alert", self.web.get("/search?q=alert").text)
        for i in range(1, 13): self.assertEqual(self.web.get(f"/companies/E{i:02d}/history").status_code, 200)
        self.assertEqual((self.web.get("/companies/nobody/history").status_code, self.web.get("/companies/E01/history?show=x").status_code), (404, 200)); self.assertIn('aria-current="page">History', self.web.get("/companies/E01/history").text)


if __name__ == "__main__":
    unittest.main()
