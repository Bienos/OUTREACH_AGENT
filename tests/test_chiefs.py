"""New heads of technology from the profiles that we have (agents/chiefs.py). Everybody is invented."""
import datetime as dt
import json
import unittest

from agents import chiefs, matcher
from engine import company, facts, message

from .test_agents import db

DAY = dt.date(2027, 1, 2)
job = lambda title, firm="Northmoor Bank plc", start="October 2026", end="": {"title": title, "company": firm, "from": start, "to": end, "text": "private words"}


class Chiefs(unittest.TestCase):
    def setUp(self): self.d = db(); self.addCleanup(self.d.close); self.home = self.d.execute("select id from accounts where name like 'Northmoor%'").fetchone()[0]
    def person(self, who, *jobs, since="", title="", may="yes", account=None):
        self.d.execute("insert into people(id, account_id, first, last, title, linkedin, since, may_write) values (?, ?, 'Vera', ?, ?, ?, ?, ?)", (who, account or self.home, who.title(), title or (jobs[0]["title"] if jobs else ""), f"https://www.linkedin.com/in/{who}/", since, may))
        if jobs: self.d.execute("insert into profiles(slug, jobs) values (?, ?)", (who, json.dumps(jobs)))
        self.d.commit()
    def found(self): return {r["title"]: r["signal"] for r in self.d.execute("select title, signal from finds where source_id = 'chiefs' order by id")}

    def test_titles(self):
        for t, want in {"Chief Information Officer": "New technology chief", "Group CIO at Farrow": "New technology chief", "Chief Technology and Product Officer": "New technology chief", "Chief Technology Officer (CTO)": "New technology chief", "CTO & Member of the Board": "New technology chief", "Chief AI Officer": "New AI leader", "IT-chef": "New IT leader", "Leiter IT": "New IT leader",
                        "Head of Technology": "New IT leader", "VP of Engineering": "New engineering leader", "Dyrektor IT": "New IT leader", "Head of Engineering": "New engineering leader",
                        "Head of Digital Marketing": "", "CTO Office": "", "Chief Operating Officer": "", "Chief Product Officer": "", "Chief Technology Officer, Small Loans": "", "Interim CIO": "", "Head of Engineering Enablement": "", "Tech Trainee, CTO Office": "", "Chief of Staff to the CIO": "", "Head of IT Operations": ""}.items(): self.assertEqual(chiefs.signal(t, "Farrow"), want, t)
        self.assertEqual([chiefs.signal(t, "Farrow", 40000) for t in ("VP, Software Engineering", "Head of Engineering", "Head of IT")], ["", "", "New IT leader"])                  # in a large bank a vice president is a rank

    def test_a_new_chief_becomes_a_find_once(self):
        self.person("quist", job("Chief Information Officer"), job("Head of IT", "Farrow", "May 2020", "September 2026"))
        self.assertEqual(chiefs.run(self.d, DAY), {"new": 1, "New technology chief": 1}); self.assertEqual(chiefs.run(self.d, DAY), {"known": 1})
        f = dict(self.d.execute("select * from finds where source_id = 'chiefs'").fetchone()); self.assertEqual((f["title"], f["proof"], f["published"]), ("Vera Quist is Chief Information Officer at Northmoor Bank plc since October 2026", "Chief Information Officer, Northmoor Bank plc, October 2026", "2026-10-01"))
        self.assertNotIn("private", json.dumps(f))

    def test_who_is_no_news(self):
        self.person("old", job("CTO", start="March 2026")); self.person("same", job("Group CIO"), job("CIO", start="May 2019", end="September 2026")); self.person("gone", job("CTO", end="December 2026")); self.person("board", job("CTO", "Ostwerk"), job("Software Engineer", start="May 2019"))
        self.person("no", job("CTO"), may="no"); self.person("small", job("Software Engineer")); self.assertEqual(chiefs.run(self.d, DAY), {"chiefs": "nothing new"}); self.assertEqual(self.found(), {})

    def test_the_people_search_says_it_too(self):
        self.person("tarn", since="November 2026", title="Head of IT"); self.person("late", since="November 2025", title="Head of IT"); chiefs.run(self.d, DAY); self.assertEqual(list(self.found().values()), ["New IT leader"])

    def test_who_went_to_another_company_is_news_there_when_we_know_it(self):
        self.person("quist", job("CTO", "Ostwerk AG", "December 2026"), job("Head of IT", start="May 2020", end="November 2026")); self.person("tarn", job("CTO", "Unheard Of Ltd")); self.d.execute("insert into accounts(id, name, country) values ('A77', 'Ostwerk AG', 'Germany')"); self.d.commit()
        self.assertEqual(chiefs.run(self.d, DAY)["new"], 2); matcher.Matcher(self.d, DAY).run()
        self.assertEqual([tuple(r) for r in self.d.execute("select account_id, title from signals where source_id = 'chiefs'")], [("A77", "Vera Quist is CTO at Ostwerk AG since December 2026")]); self.assertEqual(self.d.execute("select count(*) from accounts where name like 'Unheard%'").fetchone()[0], 0)

    def test_it_reaches_the_company_as_a_profile_and_is_not_quoted(self):
        self.person("quist", job("Chief Information Officer")); chiefs.run(self.d, DAY); matcher.Matcher(self.d, DAY).run()
        r = self.d.execute("select account_id, sure, points from signals where source_id = 'chiefs'").fetchone(); self.assertEqual((r["account_id"], r["sure"]), (self.home, "certain"))
        s = next(s for s in company.load(self.d, self.home)["signals"][self.home] if s["short"] == "New technology chief"); self.assertEqual(s["proof"], "LinkedIn profile"); f = message._fact(s); self.assertTrue(f["from_profile"]); self.assertEqual(f["reported_on"], "October 2026")                     # nobody knows the day


class Lemlist:
    """An invented people database. pages: the rows of each page for each question."""
    def __init__(self, rows, free=500, broken=()): self.rows, self.free, self.broken, self.asked = rows, free, broken, []
    def search(self, what, filters, includes, page=1, most=0):
        self.asked.append((filters["country"][0], page, filters["currentPositionTenure"]))
        if len(self.asked) in self.broken: raise RuntimeError("lemlist answered 403")
        mine = [r for r in self.rows if r["country"] in filters["country"]]; return {"results": mine[(page - 1) * most:page * most], "total": len(mine), "limitation": self.free}


def row(who, title="Chief Information Officer", firm="Ostwerk AG", site="https://www.ostwerk.example/de", seat="Germany", many="4000", start="October 2026", land="Germany", kind="Retail", **more):
    return {"full_name": f"Vera {who.title()}", "country": land, "lead_linkedin_url": f"https://www.linkedin.com/in/{who}", "summary": "private words", "experiences": [{"order_in_profile": 1, "title": title, "company_name": firm, "company_website_url": site, "company_headquarters_country": seat, "company_employee_count": many, "company_subindustry": kind, "date_from": start, **more}]}


class Asked(unittest.TestCase):
    def setUp(self): self.d = db(); self.addCleanup(self.d.close)
    def go(self, rows=(), day=DAY, **k): self.api = Lemlist(list(rows), **k); return chiefs.run(self.d, day, self.api)
    def finds(self): return [tuple(r) for r in self.d.execute("select title, note from finds where source_id = 'chiefs' order by id")]

    def test_a_new_company_comes_in_complete_and_a_known_one_is_found_by_its_website(self):
        self.d.execute("insert into accounts(id, name, country, website) values ('A70', 'Farrow Gruppe', 'Germany', 'farrow.example')")
        n = self.go([row("quist"), row("tarn", firm="Dirk Farrow GmbH", site="https://farrow.example")]); self.assertEqual((n["new"], n["people looked at"], n["searches"]), (2, 2, len(chiefs.ASK["questions"]))); matcher.Matcher(self.d, DAY).run()
        self.assertEqual([tuple(r) for r in self.d.execute("select a.name, s.signal from signals s join accounts a on a.id = s.account_id where s.source_id = 'chiefs' order by s.id")], [("Ostwerk AG", "New technology chief"), ("Farrow Gruppe", "New technology chief")])
        facts.run(self.d); self.assertEqual(tuple(self.d.execute("select country, website, people from accounts where name = 'Ostwerk AG'").fetchone()), ("Germany", "ostwerk.example", 4000)); self.assertNotIn("private", json.dumps([tuple(r) for r in self.d.execute("select * from finds")]))

    def test_who_does_not_come_in(self):
        self.d.execute("insert into people(id, account_id, first, last, linkedin, may_write) select 'x', id, 'Vera', 'No', 'https://www.linkedin.com/in/no', 'no' from accounts limit 1")
        self.go([row("no"), row("old", start="July 2026"), row("gone", date_to="December 2026"), row("small", title="Head of IT Operations")]); self.assertEqual(self.finds(), [])
        self.go([row("tiny", many="40"), row("far", seat="Pakistan"), row("rival", kind="IT Services and IT Consulting"), row("bare", site="")], DAY + dt.timedelta(days=8)); self.assertEqual({n for _, n in self.finds()}, {""}); matcher.Matcher(self.d, DAY).run(); self.assertEqual(self.d.execute("select count(*) from accounts where name = 'Ostwerk AG'").fetchone()[0], 0)

    def test_once_a_week_and_it_goes_on_where_it_stopped(self):
        many = [row(f"q{i}") for i in range(150)]; k = len(chiefs.ASK["questions"])
        self.assertEqual(self.go(many, broken=(3,))["lemlist did not answer"], 1); self.assertEqual([a[:2] for a in self.api.asked], [("United Kingdom", 1), ("Germany", 1), ("Germany", 2)])
        self.go(many); self.assertEqual([a[:2] for a in self.api.asked][0], ("Germany", 2)); self.assertEqual(len(self.finds()), 150); self.go(many); self.assertEqual(self.api.asked, []); self.go(many, DAY + dt.timedelta(days=7)); self.assertEqual(len(self.api.asked), k + 1); self.assertEqual(len(self.finds()), 150)

    def test_it_leaves_searches_for_the_others(self):
        n = self.go([row("quist")], free=chiefs.ASK["leave_free"] - 1); self.assertEqual((len(self.api.asked), n["the rest waits for free searches"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
