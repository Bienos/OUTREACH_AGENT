import datetime as dt
import os
import tempfile
import unittest
from unittest import mock

from starlette.testclient import TestClient

from agents import approver, finder, profiles, store
from engine import company, example, people
from web import app as site

from .test_company import DAY, empty
from .test_finder import KEYS, NOW, TEAM, Lemlist, firm, man


@mock.patch.dict(finder.CFG["auto"]["thin"], on=False)
class Switch(unittest.TestCase):
    """Pat switched the search by itself off on 31 December 2026, and on again on 1 January 2027, for companies that only a missing person holds up."""
    def setUp(self): self.d, self.api = empty(), Lemlist([firm()]); self.addCleanup(self.d.close); example.fill(self.d, DAY)

    def test_it_is_on_and_takes_only_who_waits_for_a_person(self):
        waits = finder.waiting(self.d); self.assertIn("E03", waits); finder.auto(self.d, self.api, KEYS, NOW); self.assertTrue(self.api.asked)
        self.assertLessEqual({r[0] for r in self.d.execute("select account_id from lookups")}, set(waits)); self.assertTrue(0 < finder.CFG["auto"]["per_run"] <= 50)          # so many that a run does not get too long

    def test_it_can_be_switched_off_and_the_button_still_works(self):
        with mock.patch.dict(finder.CFG["auto"], per_run=0): self.assertEqual(finder.auto(self.d, self.api, KEYS, NOW), {"finder": "off"}); self.assertEqual(self.api.asked, [])
        finder.run(self.d, "E03", "people", api=self.api, env=KEYS, now=NOW); self.assertTrue(self.api.asked); self.assertIsNotNone(self.d.execute("select 1 from found_people").fetchone())


@mock.patch.dict(finder.CFG["auto"]["thin"], on=False)
@mock.patch.dict(finder.CFG["auto"], per_run=None)
class ByItself(unittest.TestCase):
    """The hourly search, when it is switched on. E03 has a signal and nobody."""
    def setUp(self): self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY); self.ask(0)
    def ask(self, limit=None, api=None, now=NOW): self.api = api or Lemlist([firm()]); return finder.auto(self.d, self.api, KEYS, now, limit)

    def test_a_company_without_anybody_gets_people_once(self):
        self.assertIn("E03", finder.alone(self.d, NOW)); n = self.ask(); self.assertGreaterEqual(n["people found"], 5); self.assertNotIn("E03", finder.alone(self.d, NOW))
        self.assertTrue(self.d.execute("select person from outreach where account_id = 'E03'").fetchone()[0].startswith("found:")); self.assertNotIn("web", [r[0] for r in self.d.execute("select what from lookups")])
        self.assertIsNotNone(self.d.execute("select ended from runs where agent = 'finder'").fetchone()[0])

    def test_what_waits_for_pat_is_not_asked_again_and_nobody_found_rests(self):
        two = [firm("5", site="", country="Canada"), firm("6", site="", country="Ireland")]; self.ask(api=Lemlist(two)); self.assertEqual(finder.last(self.d, "E03")["state"], "choose"); self.assertNotIn("E03", finder.alone(self.d, NOW + dt.timedelta(days=99)))
        self.d.execute("delete from lookups"); self.d.commit(); self.ask(api=Lemlist([firm()], team=[])); self.assertNotIn("E03", finder.alone(self.d, NOW)); self.assertIn("E03", finder.alone(self.d, NOW + dt.timedelta(days=61)))

    def test_limits(self):
        self.assertEqual(self.ask(0), {"finder": "off"}); self.assertEqual(finder.auto(self.d, None, {}, NOW), {"finder": "no key for lemlist"})
        n = self.ask(api=Lemlist(error=RuntimeError("lemlist answered 500"))); self.assertEqual((n["did not work"], n["companies"]), (1, 1)); self.assertIn("E03", finder.alone(self.d, NOW))
        with mock.patch.dict(finder.CFG["auto"], searches_per_day=0): self.assertIn("the searches for today are used", self.ask()); self.assertEqual(self.api.asked, [])

    @mock.patch.dict(finder.CFG["auto"], leave_free=300)
    def test_it_leaves_searches_for_the_button(self):
        for free, companies in ((299, 1), (300, 2)):
            with self.d: self.d.execute("delete from lookups")
            api = Lemlist([], team=[]); search = api.search; api.search = lambda *a: {**search(*a), "limitation": free}
            with mock.patch.object(finder, "alone", lambda *a: ["E03", "E05"]): n = self.ask(api=api)
            self.assertEqual((n["companies"], n["left today, says lemlist"]), (companies, free))

    def test_whom_it_brought_is_approved_unless_that_is_switched_off(self):
        chosen = lambda: self.d.execute("select 1 from decisions where account_id = 'E03'").fetchone()
        self.ask(); self.d.execute("update outreach set state = 'Ready' where account_id = 'E03'"); self.d.commit()
        with mock.patch.dict(finder.CFG["auto"], approve_by_itself=False): approver.people(self.d, DAY); self.assertIsNone(chosen())
        self.assertTrue(finder.CFG["auto"]["approve_by_itself"]); approver.people(self.d, DAY); self.assertIsNotNone(chosen())

    def test_after_a_click_it_is_as_for_everybody_else(self):
        finder.run(self.d, "E03", "people", api=self.api, env=KEYS, now=NOW); self.d.execute("update outreach set state = 'Ready' where account_id = 'E03'"); self.d.commit(); approver.people(self.d, DAY)
        self.assertIsNotNone(self.d.execute("select 1 from decisions where account_id = 'E03'").fetchone())


class Page(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup); self.file = folder.name + "/x.db"; self.d = store.connect(self.file); self.addCleanup(self.d.close); example.fill(self.d, DAY)
        vera = man("Vera Quist", "Head of Software Engineering"); vera |= {"headline": "I run software", "summary": "I choose our <b>suppliers</b> and move old systems to the cloud.", "skills": ["Java"], "linkedin_short": "vera-quist"}
        vera["experiences"] = [{**vera["experiences"][0], "description": "I own the budget for the claims platform."}, {"order_in_profile": 2, "title": "Developer", "company_name": "Quarry", "date_from": "May 2020", "date_to": "May 2024", "description": "<script>alert(1)</script> I wrote Kotlin"}]
        self.api = Lemlist([firm()], [vera, *TEAM[1:]]); env = mock.patch.dict(os.environ, KEYS); env.start(); self.addCleanup(env.stop); door = mock.patch.object(finder, "door", lambda env=None: self.api); door.start(); self.addCleanup(door.stop)
        self.web = TestClient(site.make(self.file, lambda: DAY), base_url="http://127.0.0.1")
    see = lambda self, path: self.web.get("/companies/" + path).text

    def test_the_page_is_complete_right_after_find_people(self):
        self.web.post("/companies/E03/people", data={"what": "people"}); page = self.see("E03/people/found:vera-quist")
        for words in ("Head of Software Engineering", "I run software", "I choose our suppliers", "I own the budget", "Works with suppliers", "Owns a budget", "Quarry", "I wrote Kotlin", "What this role usually cares about", "not a fact about this person", "Don’t quote it", "https://www.linkedin.com/in/vera-quist"): self.assertIn(words, page, words)
        self.assertNotIn("<script>alert", page); self.assertNotIn("Get their profile", page); self.assertIn("Open the full profile", self.see("E03/committee?person=found:vera-quist"))

    def test_everybody_has_a_page_and_a_click_brings_the_profile(self):
        for i, a in self.d.execute("select id, account_id from people").fetchall()[:40]: self.assertEqual(self.web.get(f"/companies/{a}/people/{i}").status_code, 200, i)
        self.assertEqual([self.web.get(f"/companies/{x}").status_code for x in ("E01/people/nobody", "nobody/people/P0001")], [404, 404])
        self.assertIn("Get their profile", self.see("E01/people/P0002")); who = company.profile(dict(self.d.execute("select linkedin from people where id = 'P0002'").fetchone()))
        self.api.team = [{**TEAM[0], "linkedin_short": who}]; self.assertIn("I build things.", self.web.post("/companies/E01/people/P0002").text); self.api.team = []; self.assertIn("We found nothing more", self.web.post("/companies/E01/people/P0003").text)
        self.api.error = RuntimeError("500"); self.assertIn("Get their profile", self.web.post("/companies/E01/people/P0004").text)
        self.assertEqual(self.web.post("/companies/E01/people/P0002", headers={"origin": "https://other.example"}).status_code, 403)

    def test_who_may_not_be_written_to_shows_no_profile(self):
        who = company.profile(dict(self.d.execute("select linkedin from people where id = 'P0002'").fetchone())); profiles.save(self.d, who, {"headline": "Private words"}); self.assertIn("Private words", self.see("E01/people/P0002"))
        with self.d: self.d.execute("insert into blocks(kind, value) values ('linkedin', ?)", (who,))
        page = self.see("E01/people/P0002"); self.assertNotIn("Private words", page); self.assertIn("Don’t write to this person", page); self.assertNotIn("Get their profile", page)

    def test_every_team_has_a_guide_and_a_word_inside_another_is_no_sign(self):
        self.assertEqual(set(company.GUIDE["roles"]), set(people.CFG["why_team"])); self.assertEqual(company.signs({"headline": "", "about": "I am available and email daily", "skills": [], "jobs": []}), [])


if __name__ == "__main__":
    unittest.main()
