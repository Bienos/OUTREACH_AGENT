"""Size, sector and country from lemlist, for free (agents/firms.py). All companies are invented."""
import datetime as dt
import json
import unittest

from agents import finder, firms

from .test_agents import db
from .test_finder import firm

NOW = dt.datetime(2027, 1, 2, 9)


class Ask:
    def __init__(self, rows, free=2000): self.rows, self.asked, self.free = rows, [], free
    def search(self, what, filters, includes):
        self.asked.append(filters); sites, lands = filters.get("currentCompanyWebsiteUrl"), filters.get("currentCompanyCountry")
        rows = [r for r in self.rows if (any(s in r["company_website_url"] for s in sites) if sites else r["company_name"] in filters["currentCompany"] and (not lands or r["company_headquarters_country"] in lands))]
        return {"results": rows, "total": len(rows), "limitation": self.free}


def row(i, name, site, many, sector="Manufacturing", land="Germany"): return {**firm(i, name, f"https://www.{site}", land, str(many), name.lower()), "company_industry": sector}


class Firms(unittest.TestCase):
    def setUp(self): self.d = db(); self.addCleanup(self.d.close)
    def add(self, i, name, country="Germany", site="", people=None, sector="", signal=True):
        self.d.execute("insert into accounts(id, name, country, sector, people, website, origin) values (?,?,?,?,?,?,'found by the Searcher')", (i, name, country, sector, people, site))
        if signal: self.d.execute("insert into signals(account_id, signal, title) values (?, 'Several open jobs', 'x')", (i,))
    def got(self, i): return tuple(self.d.execute("select people, sector, country from accounts where id = ?", (i,)).fetchone())
    def said(self, i, **f): self.d.execute("insert into lookups(account_id, what, state, company_id, note) values (?, 'people', 'done', '7', ?)", (i, json.dumps({"firm": {"id": "7", "name": "Tarnhelm", "site": "", "country": "Austria", "sector": "Utilities", "many": 1838, "link": "https://l.example/t", **f}})))

    def test_what_an_answer_said_is_kept_now(self):
        self.add("N71", "Tarnhelm", country=""); self.said("N71"); self.assertEqual(firms.run(self.d, env={}, now=NOW)["companies"], 1)
        self.assertEqual(self.got("N71"), (1838, "Energy & Utilities", "Austria")); words, link = self.d.execute("select words, link from facts where field = 'people'").fetchone()
        self.assertTrue(words.startswith("At least 1,838 people")); self.assertEqual(link, "https://l.example/t")

    def test_what_we_know_is_never_touched_and_a_small_number_says_nothing(self):
        self.add("N71", "Tarnhelm", people=300, sector="Banking"); self.said("N71"); self.add("N72", "Forge"); self.said("N72", many=12, sector="Professional Services")
        firms.run(self.d, env={}, now=NOW); self.assertEqual((self.got("N71"), self.got("N72")), ((300, "Banking", "Germany"), (None, "", "Germany")))

    def test_the_name_says_more_than_lemlist(self):
        self.add("N71", "Volksbank Tarn"); self.said("N71", sector="Financial Services"); firms.run(self.d, env={}, now=NOW); self.assertEqual(self.got("N71")[1], "Banking")          # a bank has to be bigger than another lender

    def test_many_companies_are_asked_for_at_once(self):
        self.add("N71", "Brunnwald", site="brunnwald.example"); self.add("N72", "Tarnhelm", site="tarnhelm.example"); self.add("N73", "Ostwerk GmbH"); self.add("N74", "Quiet", site="quiet.example", signal=False)
        api = Ask([row("1", "Brunnwald", "brunnwald.example", 2600), row("2", "Tarnhelm", "tarnhelm.example", 900, "Retail"), row("3", "Ostwerk GmbH", "ostwerk.example", 400)])
        n = firms.run(self.d, api, now=NOW); self.assertEqual((n["asked for"], n["found in lemlist"], n["searches"], n["still in the line"]), (3, 3, 2, 0))
        self.assertEqual([self.got(i) for i in ("N71", "N72", "N73", "N74")], [(2600, "Industrial & Manufacturing", "Germany"), (900, "Retail & Consumer", "Germany"), (400, "Industrial & Manufacturing", "Germany"), (None, "", "Germany")])
        api.asked.clear(); firms.run(self.d, api, now=NOW); self.assertEqual(api.asked, [])                       # nobody is asked for twice

    def test_two_that_could_be_meant_stay_open_and_the_search_for_people_goes_on(self):
        self.add("N73", "Ostwerk"); api = Ask([row("3", "Ostwerk", "ostwerk.example", 400), row("4", "Ostwerk", "other.example", 90)])
        firms.run(self.d, api, now=NOW); self.assertEqual(self.got("N73"), (None, "", "Germany")); self.assertIsNone(finder.last(self.d, "N73"))

    def test_a_name_alone_is_enough_only_to_rule_a_company_out(self):
        self.add("N75", "Farrow", country=""); self.add("N76", "Nearby", country=""); self.add("N77", "Twice", country="")
        firms.run(self.d, Ask([row("1", "Farrow", "farrow.example", 2055, land="United States"), row("2", "Farrow", "other.example", 6, land=""), row("3", "Nearby", "nearby.example", 900), row("4", "Twice", "a.example", 900, land="United States"), row("5", "Twice", "b.example", 700, land="Brazil")]), now=NOW)
        self.assertEqual([self.got(i)[2] for i in ("N75", "N76", "N77")], ["United States", "", ""])

    def test_it_leaves_searches_for_the_button_and_stops_when_lemlist_fails(self):
        for k in range(12): self.add(f"N8{k}", f"Firm {k}", site=f"firm{k}.example")
        api = Ask([], free=10); firms.run(self.d, api, now=NOW); self.assertEqual(len(api.asked), 1)
        class Broken:
            def search(self, *a): raise RuntimeError("lemlist answered 429")
        self.assertEqual(firms.run(self.d, Broken(), now=NOW)["did not work"], 1)

    def test_public_institutions_and_companies_far_away_are_not_asked_for(self):
        self.add("N71", "Landkreis Tarn", site="tarn.example"); self.add("N72", "Far Away", country="Japan", site="far.example"); self.assertEqual(firms.line(self.d, NOW), [])


if __name__ == "__main__":
    unittest.main()
