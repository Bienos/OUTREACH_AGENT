"""What held up companies on the evening of 1 January 2027: questions that our own data answers, names with a legal form, tiny wrong pages, short names on a page, and a Writer that held up the whole run. All companies are invented."""
import json
import time
import unittest
from unittest import mock

from agents import checker, finder, writer
from engine import company, example, message, people
from engine.text import spellings

from .test_company import DAY, empty
from .test_finder import KEYS, NOW, Lemlist, firm, man


def page(i, name="Brunnwald Versicherung", site="brunnwald.example", country="Germany", many=2000): return {"id": i, "page": f"p{i}", "name": name, "site": site, "country": country, "many": many}


WHO = {"names": ["Brunnwald Versicherung AG"], "website": "brunnwald.example", "mails": [], "seat": "Germany", "people": 2500}
NO_SITE = {**WHO, "website": ""}


class WhichCompany(unittest.TestCase):
    def test_our_own_data_answers(self):
        for w, rows, want in ((WHO, [page("1"), page("2", many=900)], "1"), (WHO, [page("1", site="careers.brunnwald.example")], "1"), (NO_SITE, [page("1"), page("2", many=900)], "1"), (NO_SITE, [page("1", site="brunnwald.de", country="", many=400)], "1")):
            self.assertEqual(finder.settle(w, rows), want, rows)

    def test_what_is_open_stays_a_question(self):
        for w, rows in (({**NO_SITE, "people": None}, [page("1"), page("2", site="other.example", many=900)]), (WHO, [page("1", country="Austria"), page("2", country="Austria", many=900)]), (WHO, [page("1", name="Brunnwald Romania", country="Romania"), page("2", name="Brunnwald Italy", country="Italy")]),
                        ({**NO_SITE, "people": 90000}, [page("1", many=20), page("2", many=10)]), (NO_SITE, [page("1", site="brunnwald.example", country="", many=400), page("2", country="Brazil", site="brunnwald.com.br", many=300)])):
            self.assertEqual(finder.settle(w, rows), "", rows)

    def test_the_other_pages_of_the_same_company(self):
        rows = [page("1"), page("2", many=900), page("3", country="Austria"), page("4", name="Brunnwald Stiftung"), page("5", site="else.example"), page("6", country="", many=0)]
        self.assertEqual([p["id"] for p in finder.pages(rows[0], rows)], ["2", "6"]); self.assertEqual([p["id"] for p in finder.pages(rows[0], rows, {"2"})], ["6"])


class Search(unittest.TestCase):
    def setUp(self): self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY)
    def go(self, api, **k): finder.run(self.d, "E03", "people", api=api, env=KEYS, now=k.pop("now", NOW), **k); return finder.last(self.d, "E03")

    def test_people_on_both_pages_count(self):
        api = Lemlist([firm(), firm("80", many="1900", page="second")], [man("Vera Quist", "Chief Information Officer"), man("Otto Brand", "Head of Software Engineering", at="80")]); l = self.go(api)
        self.assertEqual((l["state"], l["note"]["new"]), ("done", 2)); self.assertEqual(next(f for w, f in api.asked if w == "people")["currentCompanyByIds"], ["77", "80"])

    def test_the_name_is_asked_without_the_legal_form(self):
        api = Lemlist([]); self.go(api); asked = next(f["currentCompany"] for w, f in api.asked if "currentCompany" in f); self.assertTrue(any(a.endswith("AG") for a in asked) and any(not a.endswith("AG") for a in asked), asked)
        self.assertEqual(spellings("Quillfeather Aktiebolag"), ["Quillfeather Aktiebolag", "Quillfeather"]); self.assertIn("Tarnhelm", spellings("Tarnhelm Deutschland")); self.assertIn("AMBER QUILL", spellings("Quill Group (AMBER QUILL)")); self.assertEqual(spellings("Northmoor Bank"), ["Northmoor Bank"])

    def test_a_tiny_page_does_not_beat_the_real_company(self):
        w = {**WHO, "people": 2500}; tiny, real = firm("9", many="5", page="shop"), firm("77", site="", page="real")
        class Two(Lemlist):
            def search(self, what, filters, includes): self.asked.append((what, filters)); rows = [tiny] if "currentCompanyWebsiteUrl" in filters else [real]; return {"results": rows, "total": len(rows)}
        self.assertEqual(finder.which(w, finder.Counted(Two()))[0]["id"], "77")
        real = tiny; self.assertEqual(finder.which(w, finder.Counted(Two()))[0]["id"], "9")                                     # nothing better there: as before
        tiny = firm("9", name="Brunwalld", many="2", page="typo"); real = tiny; self.assertIsNone(finder.which(w, finder.Counted(Two()))[0])          # another name and hardly anybody: a person says it

    def test_who_found_nobody_by_older_rules_is_searched_once_more(self):
        self.go(Lemlist([])); self.assertNotIn("E03", finder.alone(self.d, NOW)); self.d.execute("update lookups set numbers = '{}'"); self.assertIn("E03", finder.alone(self.d, NOW))
        finder.auto(self.d, Lemlist([]), KEYS, NOW); self.assertNotIn("E03", finder.alone(self.d, NOW))

    def test_an_old_wrong_page_is_looked_up_again_but_the_button_keeps_it(self):
        self.go(Lemlist([firm("9")], [])); self.d.execute("update lookups set numbers = '{}'"); self.assertIsNone(finder._firm(self.d, "E03", "", True)); self.assertEqual(finder._firm(self.d, "E03", "")["id"], "9")


class ThinLists(unittest.TestCase):
    """A company with somebody to write to, but with a poor list of people, gets more of them for free, and the texts that are there stay."""
    def setUp(self):
        self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY); self.d.execute("update outreach set person = 'x' where state = 'One step missing' and person = ''")
        self.i = self.d.execute("select o.account_id from outreach o where o.state = 'Ready' order by o.account_id").fetchone()[0]; self.d.execute("update lines set seats = '11111'"); self.d.execute("update lines set seats = '10000' where account_id = ?", (self.i,)); self.d.commit()
    def auto(self, free=None):
        class Api(Lemlist):
            def search(self, *a): return {**super().search(*a), **({"limitation": free} if free is not None else {})}
        api = Api([]); return finder.auto(self.d, api, KEYS, NOW), api

    def test_it_is_searched_once(self):
        self.assertEqual(finder.thin(self.d), [self.i]); n, api = self.auto(); self.assertEqual((n["companies"], n["of them only to fill the committee"], n["committees to fill"]), (1, 1, 0)); self.assertTrue(api.asked); self.assertEqual(finder.thin(self.d), [])

    def test_who_has_nobody_comes_first_and_the_last_searches_of_the_day_stay(self):
        self.d.execute("update outreach set person = '', state = 'One step missing', line = '{\"steps\": [\"Find the person\"]}' where account_id = 'E03'"); self.d.commit(); n, _ = self.auto(free=10); self.assertEqual(n["companies"], 1); self.assertEqual([r[0] for r in self.d.execute("select account_id from lookups")], ["E03"]); self.assertEqual(finder.thin(self.d), [self.i])

    def test_a_full_committee_or_a_company_that_does_not_fit_is_left_alone(self): self.d.execute("update lines set seats = '11111'"); self.assertEqual(finder.thin(self.d), []); self.d.execute("update lines set seats = '00000', fits = 'no' where account_id = ?", (self.i,)); self.assertEqual(finder.thin(self.d), [])

    def test_only_the_best_few_for_each_role(self):
        w = {"country": "Germany", "sector": "Banking", "kind": "system", "people": 5000, "best": {}}; many = [{"first": f"Ida{i}", "last": "Quist", "title": "Chief Information Officer", "country": "Germany", "linkedin": f"https://x/in/{i}"} for i in range(9)]; self.assertEqual((len(finder.best(many, w, 4)), len(finder.best(many, w))), (4, 9))

    def test_who_we_can_write_to_comes_before_the_rest(self):
        other = self.d.execute("select account_id from lines where account_id <> ? and state <> 'No signal yet' order by account_id", (self.i,)).fetchone()[0]; self.d.execute("update lines set seats = '00000', state = 'Not now', fits = 'yes', score = 99 where account_id = ?", (other,)); self.assertEqual(finder.thin(self.d), [self.i, other])
        self.d.execute("update lines set state = 'No signal yet' where account_id = ?", (other,)); self.assertEqual(finder.thin(self.d), [self.i])


class TheOneWithTexts(unittest.TestCase):
    def test_somebody_better_does_not_take_the_place_of_who_has_texts(self):
        a = lambda i, title, **k: {"id": i, "first": i, "last": "Quist", "title": title, "team": "", "level": "", "country": "Germany", "linkedin": "x", "email": "", "email_state": "", "found": "", "from_signal": "", **k}
        head, chief = a("Ida", "Head of IT", country="Austria"), a("Vera", "Chief Information Officer"); ask = ("system", "Germany", 5000, "7"); best = lambda *who: people.ranked(list(who), *ask)[0]["first"]; self.assertEqual(best(head, chief), "Vera")
        self.assertEqual(best({**head, "kept": {"7"}}, chief), "Ida"); self.assertEqual(best({**head, "kept": {"8"}}, chief), "Vera"); self.assertEqual(best({**head, "kept": {"7"}}, {**chief, "by_pat": True}), "Vera")          # another reason: new texts anyway. What Pat chose comes before all


class TextsStay(unittest.TestCase):
    def test_in_the_database_too(self):
        d = empty(); self.addCleanup(d.close); example.fill(d, DAY); who = lambda: (lambda l: (l["person"]["contact_id"], l["state"]))(company._open(d, i, DAY)["line"])
        for r in d.execute("select o.account_id, o.person, o.line from outreach o where o.state = 'Ready' and o.person <> '' order by o.account_id").fetchall():
            i, land = r["account_id"], json.loads(r["line"])["person"]["country"]; d.execute("insert into people(id, account_id, first, last, title, team, level, country, linkedin, email, email_state) values (?, ?, 'Vera', 'Quistgaard', 'Chief Technology Officer', 'C-Level Technology', 'C-Level', ?, 'https://www.linkedin.com/in/vera-q', 'v@quist.example', 'Verified')", (f"new{i}", i, land)); d.execute("update people set country = 'Austria', email = '', email_state = '' where account_id = ? and id <> ?", (i, f"new{i}")); d.commit()
            if who()[0] == f"new{i}":
                d.execute("insert into messages(account_id, person, signal_id, route, state) values (?, ?, ?, 'email', 'approved')", (i, r["person"], str(json.loads(r["line"])["signal_id"]))); d.commit(); self.assertEqual(who()[0], r["person"])
                d.execute("update messages set state = 'old'"); d.commit(); self.assertEqual(who()[0], f"new{i}"); return
        self.fail("no company in the example where somebody better can come in")


class Sites(unittest.TestCase):
    """A company that we found in lemlist gets the website that stands there, so that its jobs and news are read."""
    class Web:
        def __init__(self, text="<p>Brunnwald Versicherung is an insurer.</p>", fail=False): self.text, self.fail, self.seen = text, fail, []
        def allowed(self, url): return True
        def get(self, url):
            self.seen.append(url)
            if self.fail: raise TimeoutError
            return self.text.encode(), type("R", (), {"headers": {"Content-Type": "text/html"}, "encoding": "utf8", "url": url})()

    def setUp(self):
        self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY); self.d.execute("update accounts set website = '' where id = 'E03'"); self.d.commit()
    def found(self, site): finder.run(self.d, "E03", "people", api=Lemlist([firm(site=site)]), env=KEYS, now=NOW)
    def site(self): return self.d.execute("select website from accounts where id = 'E03'").fetchone()[0]

    def test_it_is_saved_with_its_proof(self):
        self.found("https://careers.brunnwald.example"); self.assertEqual(finder.sites(self.d, self.Web(), NOW), {"websites saved": 1}); self.assertEqual(self.site(), "brunnwald.example")
        self.assertEqual(self.d.execute("select link from facts where account_id = 'E03' and field = 'website'").fetchone()[0], "https://brunnwald.example/"); self.assertEqual(finder.sites(self.d, self.Web(), NOW), {"websites": "nothing new"})

    def test_a_page_that_does_not_name_the_company_is_not_its_website(self):
        self.found("https://brunnwald.example"); web = self.Web("<p>Jobs in the north.</p>"); self.assertEqual(finder.sites(self.d, web, NOW), {"not named": 1}); self.assertEqual(self.site(), ""); web.seen.clear(); finder.sites(self.d, web, NOW); self.assertEqual(web.seen, [])

    def test_a_job_portal_is_never_asked(self): self.found("https://brunnwald-careers.example"); web = self.Web(); finder.sites(self.d, web, NOW); self.assertEqual((web.seen, self.site()), ([], ""))

    def test_no_answer_is_tried_again_after_a_week(self):
        self.found("https://brunnwald.example"); self.assertEqual(finder.sites(self.d, self.Web(fail=True), NOW), {"no answer": 1}); self.d.execute("update settings set at = '2026-12-29 09:00:00' where name = 'site E03'"); self.assertEqual(finder.sites(self.d, self.Web(), NOW), {"websites": "nothing new"})
        self.assertEqual(finder.sites(self.d, self.Web(), NOW.replace(year=2027, month=1, day=9)), {"websites saved": 1})

    def test_a_website_that_we_know_is_never_changed(self): self.found("https://brunnwald.example"); self.d.execute("update accounts set website = 'ours.example' where id = 'E03'"); finder.sites(self.d, self.Web(), NOW); self.assertEqual(self.site(), "ours.example")


class ShortNames(unittest.TestCase):
    def test_the_short_name_of_our_own_words(self):
        for name, fact, want in (("Grupa Tarnhelm", "Tarnhelm is building a new system.", ["Tarnhelm"]), ("QUILL FEATHER Group", "The chief of Quill Feather leaves.", ["Quill Feather"]), ("Directorate of Lanterns (DLX)", "DLX renews its IT.", ["DLX"]), ("Amber Quill Feather", "He moves to Amber Quill.", ["Amber Quill"])):
            self.assertEqual(checker.shorter(name, fact, set()), want, name)

    def test_not_when_it_could_be_somebody_else(self):
        for name, fact, taken in (("Grupa Tarnhelm", "Tarnhelm is building a new system.", {"tarnhelm"}), ("Kanton Tarnhelm", "Tarnhelm is building a new system.", set()), ("Tarnhelm Software", "The Software is new.", set()), ("Grupa Tarnhelm", "A bank builds a new system.", set()), ("Lantern Digital", "a lantern is new", set())):
            self.assertEqual(checker.shorter(name, fact, taken), [], name)

    def test_umlauts_and_legal_forms(self):
        says = lambda name, text: any(p.search(text) for p in checker.spelled(name)); self.assertTrue(says("Messe Muenchen", "Die Messe München baut um.")); self.assertTrue(says("Tarnhelm A/S", "Tarnhelm bygger nyt.")); self.assertFalse(says("Messe Muenchen", "Die Messe Essen baut um."))


class Pace(unittest.TestCase):
    """One slow answer holds up nobody, and after its time the Writer starts nobody new."""
    def many(self, n, work, until=float("inf")):
        with mock.patch.object(writer, "write", work), mock.patch.object(writer, "earlier", lambda *a: ([], [])), mock.patch.dict(message.CFG["answer"], at_once=3): return [c for c, _, answer in writer.at_once(None, [(i, None) for i in range(n)], "k", None, until) if answer() or True]

    def test_the_next_one_starts_when_one_is_ready(self):
        def work(i, *a): time.sleep(0.4 if i == 0 else 0.01); return {}
        got = self.many(12, work); self.assertEqual(sorted(got), list(range(12))); self.assertEqual(got[-1], 0)                 # the slow one comes last, all others went past it

    def test_nobody_new_starts_after_the_time(self):
        self.assertEqual(self.many(5, lambda *a: {}, time.monotonic() - 1), []); got = self.many(50, lambda *a: time.sleep(0.05) or {}, time.monotonic() + 0.1); self.assertTrue(3 <= len(got) < 50, len(got))


if __name__ == "__main__":
    unittest.main()
