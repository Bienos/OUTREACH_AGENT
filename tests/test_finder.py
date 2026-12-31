import datetime as dt
import json
import types
import unittest
from unittest import mock

import requests

from agents import finder, guard, store
from engine import company, example, import_people

from . import test_serve
from .test_company import DAY, empty

NOW = dt.datetime(2026, 12, 29, 9)
KEYS = {"LEMLIST_API_KEY": "x", "ANTHROPIC_API_KEY": "y"}


def firm(i="77", name="Brunnwald Versicherung AG", site="https://www.brunnwald.example", country="Germany", many="2600", page="brunnwald"):
    return {"company_id": i, "company_name": name, "company_website_url": site, "company_headquarters_country": country, "company_employee_count": many, "company_linkedin_url": f"https://www.linkedin.com/company/{page}"}


def man(name, title, country="Germany", at="77", **job):
    s = name.lower().replace(" ", "-")
    return {"lead_id": s, "full_name": name, "country": country, "headline": f"{title} at Brunnwald", "summary": "I build things. " * 60, "lead_linkedin_url": f"https://www.linkedin.com/in/{s}", "experiences": [{"order_in_profile": 1, "title": title, "company_id": at, "company_name": "Brunnwald", "date_from": "May 2024", **job}]}


TEAM = [man("Vera Quist", "Chief Information Officer"), man("Otto Brand", "Head of Software Engineering"), man("Lena Falk", "Head of IT Procurement"), man("Kurt Maas", "Chief Information Security Officer"), man("Ida Horn", "Solution Architect"),
        man("Rolf Sande", "Head of Sales"), man("Nora Lind", "Chief Technology Officer", at="99"), man("Paul Wirth", "Chief Technology Officer", date_to="June 2025"), man("Jana Roth", "Chief Technology Officer", order_in_profile=2)]


class Lemlist:
    """An invented people database."""
    def __init__(self, firms=(), team=TEAM, total=None, error=None): self.firms, self.team, self.total, self.error, self.asked = list(firms), team, total, error, []
    def search(self, what, filters, includes):
        self.asked.append((what, filters))
        if self.error: raise self.error
        if what == "companies":
            rows = [f for f in self.firms if ("currentCompanyWebsiteUrl" in filters) == (filters.get("currentCompanyWebsiteUrl", [""])[0] in f["company_website_url"] and "currentCompanyWebsiteUrl" in filters) and filters.get("currentCompanyCountry", [f["company_headquarters_country"]]) == [f["company_headquarters_country"]]]
            return {"results": rows, "total": len(rows)}
        rows = [p for p in self.team if "username" not in filters or p["full_name"] in filters["username"]]
        return {"results": rows, "total": self.total or len(rows)}


class Finding(unittest.TestCase):
    """E03 has a signal and nobody. E01 has nine people. E11 has somebody who asked us to stop."""
    def setUp(self): self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY)
    def go(self, i="E03", api=None, what="people", **k): self.api = api or Lemlist([firm()]); return finder.run(self.d, i, what, api=self.api, env=KEYS, now=k.pop("now", NOW), **k)
    def last(self, i="E03"): return finder.last(self.d, i)
    def names(self, i="E03"): return {r[0] for r in self.d.execute("select last from people where account_id = ?", (i,))}

    def test_an_empty_committee_gets_its_people(self):
        self.assertEqual(company.the_committee(self.d, "E03", {}, DAY)["filled"], 0); self.assertTrue(self.go())
        c, l = company.the_committee(self.d, "E03", {"person": "found:vera-quist"}, DAY), self.last()
        self.assertEqual((c["filled"], l["state"], l["note"]["new"], l["note"]["left"], l["company_id"]), (5, "done", 5, [], "77")); self.assertEqual(self.names(), {"Quist", "Brand", "Falk", "Maas", "Horn"})
        p = c["person"]; self.assertEqual((p["headline"], len(p["about"]), p["linkedin"], p["email"]), ("Chief Information Officer at Brunnwald", 400, "https://www.linkedin.com/in/vera-quist", ""))
        self.assertIn("from the people search", p["why"]); self.assertNotIn("lemlist", p["why"]); self.assertIn("since May 2024", p["why"])
        self.assertEqual(self.d.execute("select count(*) from runs").fetchone()[0], 0)              # a row there while the engine works would look like a broken engine

    def test_only_who_works_there_now(self):
        self.go(); self.assertFalse(self.names() & {"Lind", "Wirth", "Roth", "Sande"})

    def test_a_second_click_brings_nobody_twice(self):
        self.go(); self.go(now=NOW + dt.timedelta(hours=1)); self.assertEqual((self.last()["note"]["new"], len(self.names())), (0, 5))
        self.assertNotIn("companies", [a[0] for a in self.api.asked])                               # the company is settled
        self.d.execute("insert into lookups(account_id, what, state, at) values ('E03', 'people', 'busy', '2026-12-29 11:00:00')"); self.d.commit()
        self.go(now=NOW + dt.timedelta(hours=2, minutes=1)); self.assertEqual(self.api.asked, []); self.go(now=NOW + dt.timedelta(hours=3)); self.assertTrue(self.api.asked)

    def test_who_asked_us_to_stop_does_not_come_back(self):
        with self.d: self.d.execute("insert into blocks(kind, value) values ('linkedin', 'vera-quist')")
        self.go(); self.assertNotIn("Quist", self.names())

    def test_two_companies_with_one_name_are_for_pat(self):
        two = [firm("77", site="https://bit.ly/x"), firm("78", site="", many="4", page="other")]; self.go(api=Lemlist(two)); l = self.last()
        self.assertEqual((l["state"], [c["id"] for c in l["note"]["choices"]], self.names()), ("choose", ["77", "78"], set()))
        self.go(api=Lemlist(two), chosen="5", now=NOW + dt.timedelta(minutes=1)); self.assertEqual((self.last()["state"], self.api.asked), ("failed", []))
        self.go(api=Lemlist(two), chosen="77", now=NOW + dt.timedelta(minutes=2)); self.assertEqual((self.last()["state"], len(self.names())), ("done", 5))

    def test_an_empty_copy_of_the_company_page_does_not_stop_the_search(self):
        copies = [firm("78", name="Brunnwald Versicherung AG-", country=None, many=None, page="copy"), firm("79", name="Brunnwald Test", many=None, page="test")]
        self.go(api=Lemlist([*copies, firm()])); self.assertEqual((self.last()["state"], self.last()["company_id"], len(self.names())), ("done", "77", 5))
        for other, state in ((firm("80", many="400", page="second"), "choose"), (firm("80", many="40", page="second"), "done"), (firm("80", many=None, page="second"), "choose")):      # a second real one is for Pat, and so is one of unknown size. A tiny second page of a big company is not
            with self.d: self.d.execute("delete from lookups")
            self.go(api=Lemlist([firm(), other])); self.assertEqual((self.last()["state"], self.last()["company_id"]), (state, "77" if state == "done" else ""), other)

    def test_the_name_alone_must_fit_the_country_and_the_website(self):
        for f, state in ((firm(site="https://bit.ly/x"), "done"), (firm(site="https://else.example"), "choose"), (firm(site="", country="Austria"), "choose"), (firm(site="", name="Brunnwald Stiftung"), "no company")):
            with self.d: self.d.execute("delete from lookups")
            self.go(api=Lemlist([f])); self.assertEqual(self.last()["state"], state, f)

    def test_our_own_data_says_which_one_it_is(self):
        w = {"website": "brunnwald.example", "mails": [], "names": ["Brunnwald Versicherung AG"], "seat": "Germany", "people": 2500}; no = {**w, "website": ""}
        a = lambda i, site="", many=2600, country="Germany", name="Brunnwald Versicherung": {"id": i, "name": name, "site": site, "many": many, "country": country}
        ours = "brunnwald.example"
        for who, choices, want in ((w, [a("1", ours), a("2", "else.example")], "1"), (w, [a("1", ours), a("2", ours, 400)], "1"), (w, [a("1", ours), a("2", ours, 1000)], ""), ({**no, "mails": [ours]}, [a("1", ours), a("2")], "1"),
                                   (no, [a("1"), a("2", many=90)], "1"), (no, [a("1"), a("2", many=3000)], ""), (no, [a("1", country="Austria")], ""), (no, [a("1", name="Brunnwald Stiftung")], ""), ({**no, "people": None}, [a("1")], ""), (w, [a("1", "else.example")], "")):
            self.assertEqual(finder.settle(who, choices), want, choices)

    @mock.patch.dict(finder.CFG["auto"], per_run=None)
    def test_what_our_data_settles_is_searched_by_itself_but_not_after_a_no(self):
        two = [firm(), firm("80", many="400", page="second")]
        with self.d: self.d.execute("update outreach set state = 'One step missing', person = '', line = ? where account_id = 'E03'", (json.dumps({"steps": ["Find the person"], "state_why": "Find the person."}),))
        self.go(api=Lemlist(two)); self.assertEqual(finder.nobody(self.d).get("you have to say which company it is"), 1)
        self.assertEqual(finder.settled(self.d, NOW), [("E03", "77")])
        with self.d: self.d.execute("insert into lookups(account_id, what, state, at) values ('E03', 'people', 'wrong', '2026-12-01 09:00:00')")
        self.assertEqual(finder.settled(self.d, NOW), [])
        with self.d: self.d.execute("delete from lookups where state = 'wrong'")
        api = Lemlist(two); r = finder.auto(self.d, api, KEYS, NOW + dt.timedelta(minutes=9)); self.assertEqual(r["settled by our own data"], 1); self.assertEqual((self.last()["state"], self.last()["company_id"], len(self.names())), ("done", "77", 5))

    def test_the_wrong_company_can_be_taken_back(self):
        self.go(); self.assertTrue(finder.run(self.d, "E03", "wrong", env=KEYS)); self.assertEqual((self.names(), self.last()["note"]["gone"]), (set(), 5)); self.assertEqual(self.d.execute("select count(*) from found_people").fetchone()[0], 0)
        self.go(api=Lemlist([firm(), firm("80", page="second")]), now=NOW + dt.timedelta(days=9)); l = self.last(); self.assertEqual((l["state"], [c["id"] for c in l["note"]["choices"]]), ("choose", ["80"]))

    def test_a_profile_is_added_to_somebody_we_know(self):
        self.go("E05", Lemlist([firm(site="https://zoltalodz.example")], [man("Łucja Żółkiewska-Błońska", "Chief Technology Officer")])); self.assertEqual(self.last("E05")["note"]["new"], 0)
        with self.d: self.d.execute("update people set linkedin = '' where last like 'Ż%'")
        self.go("E05", Lemlist([], [man("Łucja Żółkiewska-Błońska", "Chief Technology Officer")]), now=NOW + dt.timedelta(hours=1)); self.assertEqual(self.last("E05")["note"]["profiles"], 1)

    def test_too_many_people_ask_once_more_for_the_country(self):
        self.go(api=Lemlist([firm()], total=500)); self.assertEqual(sum("country" in f for w, f in self.api.asked if w == "people"), 5)

    def test_lemlist_is_down_or_full(self):
        self.go(api=Lemlist(error=RuntimeError("lemlist answered 500"))); self.assertIn("did not answer", self.last()["note"]["why"])
        self.go(api=Lemlist(error=RuntimeError("lemlist answered 429")), now=NOW + dt.timedelta(minutes=1)); self.assertIn("tomorrow", self.last()["note"]["why"])
        with mock.patch.dict(finder.CFG, searches_per_day=1): self.go(now=NOW + dt.timedelta(minutes=2)); self.assertIn("limit", self.last()["note"]["why"]); self.assertEqual(self.api.asked, [])

    def test_nothing_without_a_key(self):
        self.assertFalse(finder.run(self.d, "E03", "people", env={})); self.assertFalse(finder.run(self.d, "nobody", "people", env=KEYS)); self.assertFalse(finder.run(self.d, "E03", "delete", env=KEYS))

    def test_the_excel_brings_the_same_person_later(self):
        self.go(); company.choose(self.d, "E03", "found:vera-quist", "security", "in", DAY)
        with self.d: self.d.execute("insert into decisions(account_id, person, decision) values ('E03', 'found:vera-quist', 'approve')")
        row = {f: "" for f in import_people.CFG["people"]["columns"]}
        import_people.load(self.d, {"people": [{**row, "id": "L1", "account_id": "E03", "first": "Vera", "last": "Quist", "title": "CIO", "linkedin": "https://linkedin.com/in/vera-quist/", "may_write": "yes"}]})
        self.assertEqual([r[0] for r in self.d.execute("select id from people where last = 'Quist'")], ["L1"]); self.assertEqual(self.d.execute("select person from decisions").fetchone()[0], "L1")
        self.assertEqual(next(s for s in company.one(self.d, "E03", DAY)["seats"] if s["id"] == "security")["people"][0]["id"], "L1")

    def test_the_search_only_searches(self):
        door = finder.Door("https://api.example/"); door.s = mock.Mock(); door.s.request.return_value = mock.Mock(status_code=200, json=lambda: {"results": [], "total": 0}); door.search("people", {"country": ["Poland"]}, ["lead_id"])
        self.assertEqual(door.s.request.call_args[0], ("POST", "https://api.example/database/people")); self.assertFalse(door.s.request.call_args[1]["allow_redirects"])
        door.s.request.return_value.status_code = 402
        with self.assertRaises(RuntimeError): door.search("people", {}, [])


LINK, SAID = "https://www.brunnwald.example/management", "Vera Quist, Chief Information Officer, leads the technology of the group."
PAGE = f"<div>Our management. {SAID} Otto Brand is our Head of Software Engineering since 2024.</div>" + "<p>Brunnwald Versicherung AG is an insurer.</p>"


class Pages:
    def __init__(self, page=PAGE): self.page, self.asked = page, []
    def allowed(self, url): return "closed" not in url
    def get(self, url): self.asked.append(url); return self.page.encode(), types.SimpleNamespace(headers={"Content-Type": "text/html"}, encoding="utf8", url=url)


def claude(*people, usd=.04, website=""):
    def ask(system, content, want, key, bill, tools=None): ask.asked.append(content); bill.usd += usd; bill.n.update(input_tokens=100, output_tokens=10); return {"people": list(people), "website": website}
    ask.asked = []; return ask


def said(name="Vera Quist", job="Chief Information Officer", link=LINK, words=SAID): return {"name": name, "job_title": job, "link": link, "exact_words": words}


class OnTheWeb(unittest.TestCase):
    setUp, go, last, names = Finding.setUp, Finding.go, Finding.last, Finding.names

    def web(self, ask, page=PAGE, **k): self.pages = Pages(page); return self.go(what="web", ask=ask, web=self.pages, **{"api": Lemlist([firm()], []), **k})

    def test_a_person_on_the_companys_own_page(self):
        self.assertTrue(self.web(claude(said()), api=Lemlist([firm()], []))); p = company.the_committee(self.d, "E03", {"person": "found:E03:veraquist"}, DAY)["person"]
        self.assertEqual((p["name"], p["found_words"], p["found_at"], p["reach"], p["sure"]), ("Vera Quist", SAID, LINK, ["No way yet"], "Found on a web page")); self.assertEqual(finder.month(self.d, DAY), .04)

    def test_lemlist_adds_the_profile(self):
        api = Lemlist([firm()], []); self.go(api=api); api.team = TEAM; self.web(claude(said(link="https://paper.example/closed", words="")), api=api, now=NOW + dt.timedelta(hours=1)); self.assertEqual(self.pages.asked, []); self.assertEqual([r[0] for r in self.d.execute("select linkedin from people where account_id = 'E03'")], ["https://www.linkedin.com/in/vera-quist"])

    def test_what_the_page_does_not_prove_is_not_kept(self):
        for p in (said(name="Vera Vale"), said(job="Chief Technology Officer"), said(job="Head of Software Engineering", name="Kurt Maas"), said(link="https://www.linkedin.com/in/vera"), said(link="https://closed.example/a"), said(link="http://10.0.0.1/"), said(link="https://paper.example/old"), said(name="Quist")):
            with self.d: self.d.execute("delete from lookups")
            self.web(claude(p), api=Lemlist([firm()], [])); self.assertEqual((self.names(), self.last()["note"]["new"]), (set(), 0), p)
        self.assertNotIn("https://www.linkedin.com/in/vera", self.pages.asked)

    @mock.patch.dict(finder.AI, month_usd=5)
    def test_only_the_empty_roles_and_only_within_the_budget(self):
        self.go(api=Lemlist([firm()], TEAM[:1])); ask = claude(usd=4.9); self.web(ask, now=NOW + dt.timedelta(hours=1)); self.assertNotIn("Holds the budget", ask.asked[0]); self.assertIn("Chooses suppliers", ask.asked[0])
        self.assertFalse(finder.can(self.d, KEYS, DAY)["web"]); self.assertFalse(self.web(ask, now=NOW + dt.timedelta(hours=2))); self.assertTrue(finder.can(self.d, KEYS, dt.date(2027, 1, 1))["web"])

    def test_the_ai_is_asked_for_every_title_that_fits_the_role(self):
        ask = claude(); self.web(ask); self.assertIn("Holds the budget: Chief Information Officer, Chief Technology Officer, Chief Financial Officer", ask.asked[0])

    def test_an_old_page_does_not_say_who_works_there_now(self):
        for day, new in (("2019-03-01", 0), ("2026-11-01", 1)):
            with self.d: self.d.execute("delete from lookups")
            self.web(claude(said()), page=f'<meta property="article:published_time" content="{day}">' + PAGE); self.assertEqual((self.last()["note"]["new"], self.last()["note"]["named"]), (new, 1), day)

    def test_the_search_of_the_web_does_not_hide_which_company_it_is(self):
        two = [firm("77", site="https://bit.ly/x"), firm("78", site="", many="4", page="other")]; self.go(api=Lemlist(two)); self.web(claude(), api=Lemlist(two), now=NOW + dt.timedelta(minutes=9)); l = self.last()
        self.assertEqual((l["state"], l["note"]["named"], [c["id"] for c in l["note"]["choices"]]), ("done", 0, ["77", "78"]))
        self.go(api=Lemlist(two), chosen="77", now=NOW + dt.timedelta(minutes=19)); self.assertEqual((self.last()["state"], len(self.names())), ("done", 5))

    def test_the_web_is_searched_when_lemlist_is_down(self):
        self.web(claude(said()), api=Lemlist(error=RuntimeError("lemlist answered 500"))); self.assertEqual((self.last()["state"], self.last()["note"]["new"]), ("done", 1))

    def test_the_free_search_goes_first_and_what_it_finds_is_not_paid_for(self):
        ask = claude(said()); self.web(ask, api=Lemlist([firm()])); l = self.last()["note"]; self.assertEqual((ask.asked, l["new"], l["free"], l["paid"], finder.month(self.d, DAY)), ([], 5, 5, False, 0))
        with self.d: self.d.execute("delete from lookups"); self.d.execute("delete from people where account_id = 'E03'")
        self.web(ask, api=Lemlist([firm()], TEAM[:1])); self.assertEqual((len(ask.asked), self.last()["note"]["free"]), (1, 1)); self.assertNotIn("Holds the budget", ask.asked[0])

    def test_the_name_and_the_job_stand_together_and_not_for_somebody_who_left(self):
        for text, title, good in (("Our CFO Vera Quist said so.", "CFO", True), ("Former CFO Vera Quist said so.", "CFO", False), ("Vera Quist was here. " + "And much more. " * 20 + "The CFO spoke.", "CFO", False), ("Vera  Quist – Chief Financial Officer", "Chief Financial Officer", True)):
            self.assertEqual(bool(finder.beside(text, "Vera Quist", title)), good, text)

    def unknown(self, f, website="https://www.brunnwald.example/de", page=PAGE, people=(), team=TEAM, **k):
        """The free search does not know E03 by its name, and we have no website for it."""
        with self.d: self.d.execute("update accounts set website = '' where id = 'E03'"); self.d.execute("delete from lookups"); self.d.execute("delete from people where account_id = 'E03'")
        api = Lemlist([f], team); by_name = api.search
        api.search = lambda what, filters, includes: {"results": [], "total": 0} if "currentCompany" in filters else by_name(what, filters, includes)
        self.web(claude(*people, website=website), page=page, api=api, **k); return self.last()

    def test_the_website_that_the_ai_finds_leads_to_everyone_who_works_there(self):
        l = self.unknown(firm()); self.assertEqual((l["state"], l["company_id"], l["note"]["new"], l["note"]["site"], l["note"]["paid"], len(self.names())), ("done", "77", 5, "brunnwald.example", True, 5)); self.assertEqual(finder.month(self.d, DAY), .04)

    def test_another_name_on_that_website_is_for_pat(self):
        l = self.unknown(firm(name="Brunnwald USA")); self.assertEqual((l["company_id"], [c["id"] for c in l["note"]["choices"]], self.names()), ("", ["77"], set()))
        self.go(api=Lemlist([firm(name="Brunnwald USA")]), chosen="77", now=NOW + dt.timedelta(minutes=9)); self.assertEqual((self.last()["state"], len(self.names())), ("done", 5))

    def test_a_website_that_does_not_name_the_company_is_not_used(self):
        for site, page in (("https://www.brunnwald.example/", "<p>A garden in the woods.</p>"), ("https://www.linkedin.com/company/brunnwald", PAGE), ("", PAGE), ("brunnwald", PAGE), ("https://closed.example/", PAGE)):
            l = self.unknown(firm(), site, page); self.assertEqual((l["company_id"], self.names(), "site" in l["note"]), ("", set(), False), site)

    def test_the_ai_does_not_answer(self):
        def ask(*a, **k): raise requests.ConnectionError()
        self.web(ask); self.assertEqual((self.last()["state"], self.last()["note"]["why"]), ("failed", "The AI did not answer. Try again in a minute."))


class Button(unittest.TestCase):
    ask = test_serve.Door.ask

    def test_the_button_needs_a_key_the_password_and_our_page(self):
        test_serve.Companies.setUp(self); path, form = "/companies/E03/people", {"Content-Type": "application/x-www-form-urlencoded"}
        see = lambda: self.ask("GET", "/companies/E03/committee", Cookie=self.ticket)[2]
        with mock.patch.dict("os.environ", {"LEMLIST_API_KEY": ""}): self.assertNotIn(">Find people<", see()); self.assertIn("LEMLIST_API_KEY", see())
        with mock.patch.dict("os.environ", {**KEYS}), mock.patch.object(finder, "Door", lambda *a, **k: Lemlist([firm()], TEAM[:2])):
            self.assertIn(">Find people<", see()); self.assertNotIn(">Find people with AI<", see())
            self.ask("POST", path, "what=people", **form); self.ask("POST", path, "what=people", Cookie=self.ticket, Origin="https://other.example", **form); self.assertEqual(self.ask("POST", path, "what=people", Cookie=self.ticket, **form, **{"Sec-Fetch-Site": "cross-site"})[0], 403); self.assertNotIn("Quist", see())
            code, headers, _ = self.ask("POST", path, "what=people", Cookie=self.ticket, **form); self.assertEqual((code, headers["Location"]), (303, "/companies/E03/committee#seek"))
            page = see()
            for x in ("2 new people found", "Vera Quist", "Still nobody for: Chooses suppliers", ">Find people with AI<", ">Not this company<", "Found by the people search"): self.assertIn(x, page)
            self.assertNotIn("lemlist", page.lower())
            self.assertIn("What they say about themselves", self.ask("GET", "/companies/E03/committee?person=found:vera-quist", Cookie=self.ticket)[2])

    def test_every_state_can_be_shown(self):
        test_serve.Companies.setUp(self); d = store.connect(self.file)
        for state, note, words in (("busy", {}, "Looking for people now"), ("choose", {"choices": [finder.show(firm())]}, "Which company is it?"), ("no company", {}, "We don’t know who works here yet"), ("failed", {"why": "It is down."}, "It is down."), ("failed", {}, "stopped in the middle"), ("wrong", {"gone": 3}, "3 people from the wrong"), ("done", {"new": 0, "profiles": 0, "left": []}, "Nobody new found"), ("done", {"new": 0, "profiles": 2, "left": []}, "2 LinkedIn profiles added"), ("done", {"new": 0, "left": [], "choices": [finder.show(firm())]}, ">This one<")):
            with d: d.execute("insert into lookups(account_id, what, state, note) values ('E03', 'people', ?, ?)", (state, json.dumps(note)))
            with mock.patch.dict("os.environ", KEYS): page = self.ask("GET", "/companies/E03/committee", Cookie=self.ticket)[2]
            self.assertIn(words, page, state); self.assertNotIn("lemlist", page[page.index('id="seek"'):page.index('id="view-tree"')].lower(), state)      # which service we search is not for the screens
        d.close()


if __name__ == "__main__":
    unittest.main()
