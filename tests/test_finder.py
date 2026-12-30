import tempfile
import unittest
from unittest import mock

from starlette.testclient import TestClient

from agents import approver, finder, people_db, store
from engine import company, example
from web import app as site

from .test_company import DAY, empty


def firm(i="77", name="Northmoor Bank", site_="https://www.northmoor.example/", country="United Kingdom"): return {"company_id": i, "company_name": name, "company_website_url": site_, "company_headquarters_country": country, "company_size": "5001-10000", "company_linkedin_url": "https://www.linkedin.com/company/x"}


def job(title, company_id=77, order=1, to=None, text=""): return {"title": title, "company_name": "Northmoor Bank", "company_id": company_id, "order_in_profile": order, "date_from": "May 2024", "date_to": to, "description": text}


def who(n, name, title, *more, **k): return {"lead_id": n, "full_name": name, "country": "United Kingdom", "linkedin_short": f"in-{n}", "lead_linkedin_url": f"https://www.linkedin.com/in/in-{n}", "headline": "I run software", "summary": "I choose our <b>suppliers</b> and move old systems to the cloud.", "skills": ["Java"], "experiences": [job(title, **k), *more]}


class Lemlist:
    """The people database, with invented companies and people"""
    def __init__(self, firms=(), people=(), error=None): self.firms, self.people, self.error, self.asked = list(firms), list(people), error, []
    def ask(self, what, filters, fields, page=1, size=50):
        self.asked.append((what, filters, page))
        if self.error: raise self.error
        if what == "companies": return self.firms
        if "leadLinkedInSlug" in filters: return [p for p in self.people if p["linkedin_short"] in filters["leadLinkedInSlug"]]
        return self.people[(page - 1) * 50:page * 50]


class Which(unittest.TestCase):
    A = {"id": "A", "name": "Northmoor Bank plc", "aliases": '["NMB Group"]', "website": "northmoor.example", "country": "United Kingdom"}

    def test_the_website_decides_and_the_name_only_when_nothing_speaks_against_it(self):
        see = lambda *f, **a: finder.which({**self.A, **a}, list(f))[:2]
        state, ones = see(firm(), firm("78", "Northmoor Bank Charity", "")); self.assertEqual((state, [c["id"] for c in ones]), ("found", ["77"]))
        self.assertEqual(see(firm(site_="https://bit.ly/x"))[0], "found")                                        # a short link says nothing about the website
        self.assertEqual(see(firm(site_="https://other.example"))[0], "unsure"); self.assertEqual(see(firm(site_="", country="Canada"))[0], "unsure"); self.assertEqual(see(firm(site_="", country=""))[0], "unsure")
        self.assertEqual(see(firm(site_=""), firm("78", site_=""))[0], "unsure"); self.assertEqual(see(firm(), firm("78", "Northmoor Leasing"))[1][0]["id"], "77"); self.assertEqual(see(firm("1", "One"), firm("2", "Two"))[0], "unsure")
        self.assertEqual(see(firm(name="NMB Group", site_=""))[0], "found"); self.assertEqual(see(firm(name="Quarry", site_=""))[0], "none"); self.assertEqual(see()[0], "none")


class Finding(unittest.TestCase):
    def setUp(self):
        self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY)
        with self.d: self.d.execute("delete from committee"); self.d.execute("delete from people where account_id = 'E01'"); self.d.execute("update signal_details set person = '' where account_id = 'E01'")
        company.refresh(self.d, today=DAY)

    def find(self, *people, a="E01", firms=(firm(),), **k): self.api = Lemlist(firms, people, **k); return finder.find(self.d, a, self.api, DAY)
    def known(self): return {r["title"]: dict(r) for r in self.d.execute("select * from people where account_id = 'E01'")}
    def line(self): return dict(self.d.execute("select state, person from outreach where account_id = 'E01'").fetchone())

    def test_people_who_fit_the_signal_come_in_and_one_of_them_is_the_one_to_write_to(self):
        self.assertEqual(self.line()["person"], ""); self.assertIn("E01", finder.todo(self.d, 99))
        r = self.find(who(1, "Ada Reedmark MBA", "Chief Technology Officer", job("Head of IT", 5, 2, "May 2024")), who(2, "Ben Oakwell", "Head of IT Procurement"), who(3, "Cy Falk", "Head of Sustainability"), who(4, "Di Falk", "Office Manager"))
        self.assertEqual(r, {"state": "found", "added": 2}); p = self.known(); self.assertEqual(set(p), {"Chief Technology Officer", "Head of IT Procurement"})
        ada = p["Chief Technology Officer"]; self.assertEqual((ada["id"], ada["first"], ada["last"], ada["since"], ada["email"], ada["level"]), ("lem-1", "Ada", "Reedmark", "May 2024", "", "C-Level"))
        self.assertEqual(self.line()["person"], "lem-1"); self.assertNotIn("E01", finder.todo(self.d, 99))
        filters = self.api.asked[-1][1]; self.assertEqual(filters["currentCompanyByIds"], ["77"]); self.assertIn("Chief Technology Officer", filters["currentTitle"])
        self.assertIn("the people database", company.the_person(self.d, "E01", "lem-1", DAY)["p"]["why"])

    def test_only_who_works_there_today_and_only_with_a_full_name_and_address(self):
        cto = "Chief Technology Officer"
        for n, bad in enumerate((who(1, "Ada Reedmark", cto, to="May 2025"), who(1, "Ada Reedmark", cto, company_id=5), who(1, "Ada Reedmark", cto, order=2), who(1, "Ada", cto), {**who(1, "Ada Reedmark", cto), "lead_linkedin_url": "javascript:x()"}, {**who(1, "Ada Reedmark", cto), "experiences": None}, who(1, "Ada Reedmark", ""))):
            self.assertEqual(self.find(bad)["added"], 0, n)

    def test_nobody_twice_and_nobody_who_must_be_left_alone(self):
        with self.d: self.d.execute("insert into blocks(kind, value) values ('linkedin', 'in-2')")
        ones = who(1, "Ada Reedmark", "Chief Technology Officer"), who(2, "Ben Oakwell", "Chief Information Officer"); self.assertEqual(self.find(*ones)["added"], 1); self.assertEqual(self.find(*ones)["added"], 0)
        with self.d: self.d.execute("insert into people(id, account_id, first, last, title, linkedin, email, email_state) values ('C1', 'E01', 'Ada', 'Reedmark', 'Chief Technology Officer', 'https://linkedin.com/in/in-1/', 'ada@northmoor.example', 'Verified')")
        company.refresh(self.d, today=DAY); self.assertEqual(self.line()["person"], "C1"); self.assertEqual([p["id"] for p in company.load(self.d, "E01")["people"]["E01"]], ["C1"])      # the lead database knows more

    def test_the_button_brings_the_next_ones(self):
        many = [who(n, f"Ada Falk{'abcdefghijklmnopqrstuvwxyz'[n // 26]}{'abcdefghijklmnopqrstuvwxyz'[n % 26]}", "Engineering Manager") for n in range(1, 61)]
        self.assertEqual([self.find(*many)["added"] for _ in range(8)], [8, 8, 8, 8, 8, 8, 8, 4]); self.assertEqual(self.find(*many)["added"], 0)

    def test_pat_decides_when_two_companies_could_be_meant(self):
        two = firm("5", site_="", country="Canada"), firm("6", site_="", country="Ireland"); self.assertEqual(self.find(who(1, "Ada Reedmark", "Chief Technology Officer", company_id=6), firms=two), {"state": "unsure", "added": 0})
        self.assertNotIn("E01", finder.todo(self.d, 99)); self.assertFalse(finder.choose(self.d, "E01", "77")); self.assertTrue(finder.choose(self.d, "E01", "6")); self.assertFalse(finder.choose(self.d, "E01", "5"))
        self.assertEqual(self.find(who(1, "Ada Reedmark", "Chief Technology Officer", company_id=6), firms=two)["added"], 1); self.assertNotIn("companies", [x[0] for x in self.api.asked])

    def test_each_run_takes_a_share_and_stops_when_lemlist_does_not_answer(self):
        with mock.patch.dict("os.environ", clear=True): self.assertEqual(finder.run(self.d), {"finder": "no key for lemlist"})
        self.assertEqual(finder.run(self.d, Lemlist(error=RuntimeError("429")), today=DAY), {"lemlist did not answer": 1}); self.assertIn("E01", finder.todo(self.d, 99))
        n = finder.run(self.d, Lemlist([firm()], [who(1, "Ada Reedmark", "Chief Technology Officer")]), today=DAY); self.assertGreaterEqual(n["people found"], 1); self.assertNotIn("E01", finder.todo(self.d, 99))

    def test_the_approver_leaves_them_to_pat(self):
        self.find(who(1, "Ada Reedmark", "Chief Technology Officer"))
        with self.d: self.d.execute("delete from decisions"); self.d.execute("update outreach set state = 'Ready' where account_id = 'E01'")
        approver.people(self.d, DAY); self.assertIsNone(self.d.execute("select 1 from decisions where account_id = 'E01'").fetchone())
        with mock.patch.dict(finder.CFG, approve_by_itself=True): approver.people(self.d, DAY)
        self.assertIsNotNone(self.d.execute("select 1 from decisions where account_id = 'E01'").fetchone())


class Pages(unittest.TestCase):
    def setUp(self):

        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup); self.file = folder.name + "/x.db"; d = store.connect(self.file); example.fill(d, DAY); d.close()
        self.api = Lemlist([firm()], [who(1, "Ada Reedmark", "Head of Engineering", job("Developer", 5, 2, "May 2024", "<script>alert(1)</script> I wrote Kotlin")), {**who(2, "Edda Fennimore", "Chief Technology Officer"), "linkedin_short": "invented-example-1"}])
        self.web = TestClient(site.make(self.file, lambda: DAY, lemlist=lambda: self.api), base_url="http://127.0.0.1")

    def test_find_more_people_and_the_profile_of_each(self):
        self.assertIn("Find more people", self.web.get("/companies/E01").text); r = self.web.post("/companies/E01/people"); self.assertIn("One new person found", r.text); self.assertIn("Ada Reedmark", r.text)
        page = self.web.get("/companies/E01/people/lem-1").text
        for words in ("Head of Engineering", "I run software", "I choose our suppliers", "Works with suppliers", "Cloud", "Developer", "I wrote Kotlin", "What this role usually cares about", "not a fact about this person", "Don’t quote it", "https://www.linkedin.com/in/in-1"): self.assertIn(words, page, words)
        self.assertNotIn("<script>alert", page); self.assertIn("Nobody new", self.web.post("/companies/E01/people").text)

    def test_everybody_has_a_page_and_the_profile_is_fetched_on_a_click(self):
        d = store.connect(self.file); people = [(r[0], r[1]) for r in d.execute("select id, account_id from people")]; d.close()
        for i, a in people[:40]: self.assertEqual(self.web.get(f"/companies/{a}/people/{i}").status_code, 200, i)
        page = self.web.get("/companies/E01/people/P0002").text; self.assertIn("Get their profile", page); self.assertIn("lemlist has nothing more", self.web.post("/companies/E01/people/P0002").text)
        self.assertEqual([self.web.get(x).status_code for x in ("/companies/E01/people/nobody", "/companies/nobody/people/P0001")], [404, 404])

    def test_only_our_own_page_may_press_it_and_without_a_key_it_is_not_there(self):
        for path in ("/companies/E01/people", "/companies/E01/people/P0001"): self.assertEqual(self.web.post(path, headers={"origin": "https://other.example"}).status_code, 403)
        self.assertEqual(self.api.asked, []); self.assertEqual(self.web.post("/companies/nobody/people").status_code, 404)
        self.api.error = RuntimeError("500"); self.assertIn("lemlist did not answer", self.web.post("/companies/E01/people").text)
        self.api = None; self.assertNotIn("Find more people", self.web.get("/companies/E01/committee").text); self.assertIn("needs the lemlist key", self.web.post("/companies/E01/people").text)

    def test_the_choice_between_two_companies(self):
        self.api.firms = [firm("5", site_="", country="Canada"), firm("6", site_="", country="Ireland")]; page = self.web.post("/companies/E01/people").text; self.assertIn("Which one is Northmoor Bank plc?", page); self.assertIn("Ireland", page)
        self.assertIn("lemlist does not know this company", self.web.post("/companies/E01/people", data={"firm": "none"}).text)

    def test_who_may_not_be_written_to_shows_no_profile(self):
        d = store.connect(self.file); slug_ = company.profile(dict(d.execute("select linkedin from people where id = 'P0002'").fetchone())); people_db.save_profile(d, slug_, {"headline": "Private words"})
        self.assertIn("Private words", self.web.get("/companies/E01/people/P0002").text)
        with d: d.execute("insert into blocks(kind, value) values ('linkedin', ?)", (slug_,))
        d.close(); page = self.web.get("/companies/E01/people/P0002").text; self.assertNotIn("Private words", page); self.assertIn("Don’t write to this person", page)


class Guide(unittest.TestCase):
    def test_every_role_has_a_guide_and_titles(self):
        teams = set(finder.rules.CFG["why_team"]); self.assertEqual(set(company.GUIDE["roles"]), teams); self.assertEqual(set(finder.CFG["titles"]), teams)
        for kind in finder.rules.CFG["team_points"]: self.assertLessEqual(len(finder.titles(kind)), 60)
        self.assertEqual(company.signs({"headline": "", "about": "I am available", "skills": [], "jobs": []}), [])      # 'AI' is not in 'available'


