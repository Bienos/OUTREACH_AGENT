"""What companies want: the words, who counts, and what may be compared. All companies are invented."""
import datetime as dt
import re
import unittest

from engine import demand, score

DAY = dt.date(2027, 6, 1)


def row(n, title, signal="Replacing an old system", days=5, account="", fits="yes", country="Norway", sector="Banking", company="Northmoor Bank", body=""):
    date = (DAY - dt.timedelta(days=days)).isoformat()
    new = demand.fresh(date, DAY)
    return {"id": n, "account_id": account or f"A{n}", "company": company, "country": country, "sector": sector, "signal": signal, "title": title, "body": body, "date": date, "link": f"https://paper.example/{n}", "points": 30, "fits": fits,
            "kind": score.points({"short": signal, "date": date, "proof": ""}, DAY)["kind"], "tagged": new, **(demand.tag(company, signal, title, body) if new else {k: [] for k in demand.FIELDS})}


class Words(unittest.TestCase):
    def topics(self, title, signal="Replacing an old system", company="Northmoor Bank", body=""): return demand.tag(company, signal, title, body)["topic"]

    def test_needs_are_found_in_plain_headlines(self):
        for title, want in {"Northmoor is replacing its old core banking system": {"old.replace", "bank.core"}, "It moves its data warehouse to the cloud": {"data.platform", "cloud.move"}, "They test an AI agent for customer service": {"ai.agents", "customers.service"}, "The group brings in SAP S/4HANA": {"erp.sap"},
                            "Nytt affärssystem för hela koncernen": {"erp.erp"}, "Neue Datenplattform geplant": {"data.platform"}, "It wants instant payments with Wero": {"pay.instant"}, "The company looks for a test manager": {"tests.people"}, "It opens an office in Oslo": set()}.items():
            self.assertLessEqual(want, set(self.topics(title)), title)
            if not want: self.assertEqual(self.topics(title), [], title)

    def test_a_word_counts_only_from_its_beginning(self):
        self.assertEqual((self.topics("Said to be paid by email"), self.topics("The capital is Oslo")), ([], []))          # 'ai' in said, 'api' in capital

    def test_the_name_of_the_company_is_no_need(self):
        self.assertEqual(self.topics("Trust Payments Ltd opens an office", company="Trust Payments Ltd"), [])
        self.assertIn("pay.other", self.topics("Northmoor changes its payments"))

    def test_the_rest_counts_only_when_nothing_clearer_is_there(self):
        self.assertEqual((self.topics("It works with AI"), self.topics("It builds an AI platform")), (["ai.other"], ["ai.platform"]))

    def test_capital_letters_matter_for_technologies_and_the_text_below_counts_for_them_only(self):
        t = demand.tag("Northmoor", "Several open jobs", "Three jobs open, go and see", "We use Java, TypeScript and Kubernetes. We are a payments company with AI.")
        self.assertEqual((t["tech"], t["topic"]), (["Java", "TypeScript, JavaScript", "Kubernetes"], []))
        self.assertNotIn("Java", demand.tag("N", "Several open jobs", "Two JavaScript developers")["tech"])

    def test_jobs_count_only_in_signals_about_jobs(self):
        self.assertEqual((demand.tag("N", "Several open jobs", "Looks for a data engineer")["role"], demand.tag("N", "Takeover done", "Looks for a data engineer")["role"]), (["Data engineer"], []))

    def test_every_name_in_the_config_is_known(self):
        self.assertEqual({k for h in demand.CFG["how"] for k in h["kinds"]}, set(score.CFG["kinds"]))
        self.assertEqual(demand.HOW[0], demand.OUTSIDE)
        self.assertEqual(len(demand.TOPICS), sum(len(n["topics"]) for n in demand.CFG["needs"]))
        for n in demand.CFG["needs"]:
            self.assertTrue(n["offer"] and any(not t.get("rest") for t in n["topics"]), n["id"])
        for t in demand.TOPICS.values(): re.compile(t["words"])


class Counting(unittest.TestCase):
    def see(self, rows, stages=None, today=DAY, **q): return demand.summary(rows, today.isoformat(), stages or {}, q)

    def test_companies_count_once_and_the_nearest_step_to_us_wins(self):
        s = self.see([row(1, "A new data platform", account="A"), row(2, "Buys a data platform", "Open tender", account="A"), row(3, "Looks for a data engineer", "Several open jobs", account="B")])
        self.assertEqual((s["needs"][0]["id"], s["needs"][0]["n"], s["needs"][0]["how"]), ("data", 2, {"outside": 1, "hires": 1, "plans": 0, "does": 0}))
        self.assertEqual([x["account_id"] for x in s["one"]["examples"]], ["A", "B"])

    def test_old_future_and_wrong_companies_stay_out(self):
        rows = [row(1, "A data platform", days=200), row(2, "A data platform", days=-5), row(3, "A data platform", fits="no"), row(4, "A data platform", fits="unknown")]
        self.assertEqual((self.see(rows)["firms"], self.see(rows)["needs"], "one" in self.see(rows)), (0, [], False)); self.assertEqual(self.see(rows, who="all")["needs"][0]["n"], 2)

    def test_country_and_sector_cut_the_page_and_each_shows_its_own_choices(self):
        s = self.see([row(1, "A data platform"), row(2, "A data platform", country="Germany"), row(3, "A data platform", country="Germany", sector="Insurance")], country="Germany")
        self.assertEqual((s["needs"][0]["n"], dict(s["choices"]["country"]), dict(s["choices"]["sector"])), (2, {"Norway": 1, "Germany": 2}, {"Banking": 1, "Insurance": 1}))
        self.assertEqual(self.see([row(1, "A data platform")], country="Atlantis")["needs"], [])

    def test_a_change_compares_shares_and_not_numbers(self):
        # twice as many signals this month, and the same share of them: nothing grew
        rows = [row(n, "A data platform" if n % 2 else "Opens an office", days=5 if n < 80 else 40) for n in range(120)]
        x = self.see(rows)["needs"][0]; self.assertEqual((x["n_now"], x["n_before"], x["way"]), (40, 20, "same"))
        rows = [row(n, "A data platform" if n % 2 or n < 40 else "Opens an office", days=5 if n < 80 else 40) for n in range(120)]
        self.assertEqual(self.see(rows)["needs"][0]["way"], "up"); self.assertEqual(self.see(rows[:3])["needs"][0]["way"], "few")

    def test_nothing_is_compared_before_both_months_were_collected_in_the_same_way(self):
        early = demand.fair_on() - dt.timedelta(days=1); s = self.see([row(1, "A data platform")], today=early)
        self.assertEqual((s["fair_on"], len(s["needs"])), (demand.fair_on().isoformat(), 1)); self.assertEqual({n["way"] for n in s["needs"]}, {""})
        self.assertEqual(self.see([], today=demand.fair_on())["fair_on"], "")

    def test_the_page_says_where_we_stand_with_these_companies(self):
        one = self.see([row(n, "A data platform") for n in range(5)], {"A0": "ready", "A1": "texts", "A2": "sent", "A3": "talk", "A4": "no"})["one"]
        self.assertEqual((one["open"], one["sent"], one["talk"]), (2, 2, 1))

    def test_jobs_that_are_open_for_a_long_time(self):
        r = self.see([row(1, "Looks for a data engineer with Python", "Several open jobs"), row(2, "A data engineer is wanted since May", "Jobs open for a long time")])["roles"][0]
        self.assertEqual((r["name"], r["n"], r["long"], r["tech"]), ("Data engineer", 2, 1, ["Python"]))

    def test_what_the_website_saved_is_not_looked_up_again(self):
        demand._known.clear(); demand.remember([{**row(1, "A data platform"), "topic": ["from what was saved"]}])
        self.assertEqual(demand.tag("Northmoor Bank", "Replacing an old system", "A data platform")["topic"], ["from what was saved"]); demand._known.clear()


if __name__ == "__main__":
    unittest.main()
