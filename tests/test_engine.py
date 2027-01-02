"""Real faults seen on real data, retold with invented names. Run: python3 -m unittest -v"""
import datetime as dt
import unittest

from engine import devsites, enrich, import_sheets, lookup, outreach, people, score
from engine.match import Accounts, match

TODAY = dt.date(2026, 12, 29)
BLOCK = lambda **k: {**dict(open_deal=set(), client=set(), in_talks=set(), colleague={}, suppressed=set(), contacted={}, queued={}, groups={}), **k}


def acc(i, name, country="United Kingdom", **k):
    return {"id": i, "name": name, "country": country, "aliases": [], **k}


def sig(**k):
    return {**dict(id="S1", company="Northmoor Bank", country="United Kingdom", short="Replacing an old system", category="Technology", text="Northmoor replaces its old payment system.", means="", date="2026-12-20", person="", title="", sure="", why="", linkedin="",
                   email="", ask="", offer="", watch="", fits="Yes", proof="Page opened", link="", account_id="", use="Yes", sector="Banking", people=8000, what=""), **k}


def man(title, first="Anna", last="Reed", **k):
    return {**dict(id="1", first=first, last=last, title=title, team="", level="", country="United Kingdom", linkedin="https://www.linkedin.com/in/anna-reed", email="", email_state=""), **k}


def ready(signals=None, persons=None, account=None, b=None):
    a = account or acc("A1", "Northmoor Bank", sector="Banking", people=8000, website="northmoor.com")
    return outreach.build(a, signals or [sig()], persons if persons is not None else [man("Chief Technology Officer")], b or BLOCK(), TODAY)


class Match(unittest.TestCase):
    def go(self, signal, *accounts):
        return match(signal, Accounts(list(accounts)))

    def test_wrong_id_is_not_trusted(self):
        m = self.go(sig(account_id="A2"), acc("A1", "Northmoor Bank"), acc("A2", "Elmtree Wine"))
        self.assertEqual(m["account"]["id"], "A1")
        self.assertIn("The sheet says A2", m["note"])

    def test_short_letters_do_not_match_another_company(self):
        self.assertIsNone(self.go(sig(company="QXN"), acc("A1", "Quality Xenon Network (QXN)", "United States"))["account"])

    def test_same_short_name_in_another_country_is_new(self):
        self.assertIsNone(self.go(sig(company="TIDE GmbH", country="Germany"), acc("A1", "TIDE", "United States"))["account"])

    def test_one_shared_ordinary_word_is_not_enough(self):
        self.assertIsNone(self.go(sig(company="Polska Grupa Kolejowa", country="Poland"), acc("A1", "Grupa Kwiaty", "Poland"))["account"])

    def test_long_name_abroad_matches_as_likely(self):
        self.assertEqual(self.go(sig(company="Brightwater Analytics"), acc("A1", "Brightwater Analytics", "United States"))["sure"], "likely")


class Enrich(unittest.TestCase):
    def test_certain_beats_likely_and_keeps_source(self):
        a = {}
        enrich.put(a, "people", 500, "Signal S1")
        enrich.put(a, "people", 8000, "Lead database", "certain")
        enrich.put(a, "people", 90, "Old tool")
        self.assertEqual((a["people"], a["facts"]["people"]["source"]), (8000, "Lead database"))
        self.assertEqual(a["facts"]["conflicts"][0]["value"], 90)

    def test_unknown_stays_unknown(self):
        self.assertEqual(enrich.target({"country": "Poland", "people": 5000})[0], "unknown")

    def test_a_company_in_europe_outside_the_main_group_is_a_lead_with_fewer_points(self):
        t = lambda **k: enrich.target({"country": "Germany", "sector": "Banking", "people": 9000, **k})
        self.assertEqual([t()[0], t(country="France")[0], t(people=700)[0], t(sector="Retail", people=200)[0], t(people=None)[0]], ["yes", "low", "low", "low", "low"])
        self.assertEqual([t(country="Japan")[0], t(country="France", people=20)[0], t(people=20)[0], t(country="France", sector="Consulting & IT Services")[0], t(country="", sector="Banking")[0]], ["no", "no", "no", "no", "unknown"])
        self.assertIn("France", t(country="France")[1]); points = lambda v, n: score.fit(v, "", n)["points"]
        self.assertGreater(points("check", 900), points("low", 9000)); self.assertGreater(points("yes", 9000), points("check", 9000))

    def test_foreign_company_with_work_in_our_market(self):
        self.assertEqual(enrich.target({"country": "United States", "sector": "Software", "people": 4000}, market="Poland")[0] == "no", False)


class LookUp(unittest.TestCase):
    row = lambda self, name, site, order="1", **k: {"results": [{"lead_id": 7, "full_name": "Anna Reed, MBA", "country": "United Kingdom", "lead_linkedin_url": "https://www.linkedin.com/in/anna-reed",
                                                  "experiences": [{"order_in_profile": order, "title": "CTO", "company_name": name, "company_website_url": site, "company_size": "1001-5000", **k}]}]}

    def test_only_the_current_first_job_counts(self):
        a = [acc("A1", "Northmoor Bank", website="northmoor.com")]
        self.assertEqual(lookup.collect([self.row("Northmoor Bank", "https://northmoor.com", "2")], a, {}, "today"), {})
        self.assertEqual(lookup.collect([self.row("Northmoor Bank", "https://northmoor.com", date_to="May 2025")], a, {}, "today"), {})
        p = lookup.collect([self.row("Northmoor Bank", "https://careers.northmoor.com")], a, {}, "today")["A1"]["people"][0]
        self.assertEqual((p["first"], p["last"]), ("Anna", "Reed"))

    def test_similar_name_needs_a_person_to_confirm(self):
        a = [acc("A1", "Northmoor Bank")]
        self.assertEqual(lookup.collect([self.row("Northmoor Racing", "")], a, {}, "today"), {})
        self.assertIn("A1", lookup.collect([self.row("Northmoor Holding UK", "")], a, {"Northmoor Holding UK": "Northmoor Bank"}, "today"))


class People(unittest.TestCase):
    def first(self, titles, kind="system", sector="Banking", text="Replaces an old system"):
        return (people.choose([man(t, last=f"Reed{chr(97 + i)}") for i, t in enumerate(titles)], kind, "United Kingdom", 8000, "S1", sector, text)[0] or {}).get("title")

    def test_corporate_development_is_not_software(self):
        self.assertIsNone(self.first(["Head of Corporate Development", "Commercial Development Director"]))

    def test_factory_engineering_is_not_software(self):
        self.assertEqual(self.first(["Head of Electrical Engineering", "Head of IT Development"], sector="Energy & Utilities"), "Head of IT Development")

    def test_buyer_of_steel_does_not_buy_software(self):
        self.assertEqual(self.first(["Head of Direct Material Procurement", "Head of Indirect Procurement"], "outside", "Industrial & Manufacturing"), "Head of Indirect Procurement")

    def test_security_and_ai_only_on_their_topic(self):
        self.assertEqual(self.first(["Chief Information Security Officer", "Head of Software Engineering"]), "Head of Software Engineering")
        self.assertEqual(self.first(["Head of AI", "Head of Software Engineering"]), "Head of Software Engineering")
        self.assertEqual(self.first(["Head of AI", "Head of IT Operations"], "ai", text="Starts an AI programme"), "Head of AI")

    def test_person_without_a_real_last_name(self):
        self.assertIsNone(people.rate(man("CTO", last="R."), "system", "United Kingdom", 8000))


class Score(unittest.TestCase):
    def test_old_news_fades_and_unopened_links_count_less(self):
        p = lambda **k: score.points(sig(**k), TODAY)["points"]
        self.assertGreater(p(), p(date="2026-08-20"))
        self.assertGreater(p(), p(proof="Not opened yet"))

    def test_total_is_the_sum_of_the_three_parts(self):
        x = ready()
        self.assertEqual(x["score"], sum(v[0] for v in x["parts"].values()))

    def test_a_new_chief_is_a_good_reason_for_a_hundred_days(self):
        pts = lambda short, day, proof="LinkedIn profile": score.points({"short": short, "date": day, "proof": proof}, dt.date(2027, 1, 2))
        self.assertEqual(pts("New technology chief", "2026-10-01")["fresh"], 1.0); self.assertGreaterEqual(pts("New engineering leader", "2026-10-01")["points"], score.CFG["min_reason_points"])
        self.assertLess(pts("New technology chief", "2026-07-01")["points"], score.CFG["min_reason_points"]); self.assertLess(pts("Several open jobs", "2026-10-01")["fresh"], 0.3)                      # other reasons get old as before


class Outreach(unittest.TestCase):
    def test_ready_line_has_a_full_explanation(self):
        x = ready()
        self.assertEqual(x["state"], "Ready")
        for f in ("happened", "offer", "ask", "start", "link" if x["link"] else "happened"):
            self.assertTrue(x[f], f)
        self.assertTrue(x["person"]["why"])

    def test_nobody_found(self):
        self.assertIn("Find the person", ready(persons=[])["steps"])

    def test_link_not_opened(self):
        self.assertEqual(ready([sig(proof="Not opened yet")])["state"], "One step missing")

    def test_old_advert_is_checked_again(self):
        self.assertIn("Check that the advert is still open", ready([sig(short="Looks for contractors", category="Hiring", date="2026-12-01")])["steps"])

    def test_tender_is_never_a_cold_message(self):
        self.assertEqual(ready([sig(short="Open tender")])["state"], "Tender")

    def test_blocks(self):
        self.assertEqual(ready(b=BLOCK(client={"northmoor.com"}))["state"], "Not now")
        self.assertEqual(ready(b=BLOCK(open_deal={"A1"}))["state"], "Ask first")
        self.assertEqual(ready(b=BLOCK(groups={"northmoor": "Northmoor Leasing"}))["state"], "Ask first")
        self.assertEqual(ready(b=BLOCK(contacted={"northmoor.com": dt.date(2026, 12, 10)}))["state"], "Wait")
        self.assertEqual(ready(b=BLOCK(queued={"northmoor.com": "Wave 1"}))["state"], "In lemlist")
        self.assertEqual(ready(b=BLOCK(suppressed={"anna-reed"}))["state"], "One step missing")

    def test_email_first_only_where_allowed(self):
        p = [man("Chief Technology Officer", email="a@b.com", email_state="Verified")]
        self.assertEqual(ready(persons=p)["start"], "Email and LinkedIn")
        a = acc("A1", "Northmoor Bank", "Germany", sector="Banking", people=8000, website="northmoor.com")
        self.assertEqual(ready([sig(country="Germany")], [{**p[0], "country": "Germany"}], a)["start"], "LinkedIn")

    def test_same_slug_from_any_linkedin_address(self):
        self.assertEqual(import_sheets.slug("https://de.linkedin.com/in/Anna-Reed/?x=1"), "anna-reed")


class DevSites(unittest.TestCase):
    def found(self, mail="", home="", repo=""):
        return {"total": 1, "objects": [{"package": {"name": "@northmoor/ui", "version": "1.0.0", "date": "2026-12-01T00:00:00Z", "links": {"homepage": home, "repository": repo}, "maintainers": [{"email": mail}]}}]}

    def test_same_name_is_not_enough(self):
        self.assertIsNone(devsites.npm(self.found("anna@gmail.com", "https://github.com/northmoor/ui"), "northmoor.com", "northmoor"))

    def test_a_package_that_only_mentions_the_name_is_dropped(self):
        f = self.found("dev@northmoor.com"); f["objects"].append({"package": {"name": "medusa-payment-northmoor", "maintainers": [{"email": "x@northmoor.com"}]}})
        self.assertEqual(devsites.npm(f, "northmoor.com", "northmoor")["count"], 1)
        self.assertIsNone(devsites.npm(f, "northmoor.com", "north-moor"))

    def test_own_email_or_website_is_proof(self):
        self.assertEqual(devsites.npm(self.found("dev@northmoor.com"), "northmoor.com", "northmoor")["count"], 1)
        self.assertEqual(devsites.npm(self.found("", "https://ui.northmoor.com"), "www.northmoor.com", "northmoor")["count"], 1)

    def test_no_personal_data_is_kept(self):
        self.assertNotIn("anna@northmoor.com", str(devsites.npm(self.found("anna@northmoor.com"), "northmoor.com", "northmoor")))

    def test_core_of_a_british_address(self):
        self.assertEqual(devsites.core("https://www.northmoor.co.uk"), "northmoor")

    def test_old_technology(self):
        use, old = devsites.technologies([{"dependencies": {"vue": "^2.6.0", "jquery": "^3.0.0"}, "peerDependencies": {"react": "^16.8.0 || ^18.0.0"}}])
        self.assertEqual(old, ["Vue 2", "jQuery"])
        self.assertIn("React", use)


if __name__ == "__main__":
    unittest.main()
