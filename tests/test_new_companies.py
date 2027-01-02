"""The way of a company that nobody knew to Ready: its adverts stay fresh while they are open, its website is found, and nothing waits for ever."""
import datetime as dt
import json
import unittest
from unittest import mock

import requests

from agents import checker, closer, matcher, reader_ai, readers, scout, searcher
from engine import clean_up, company, facts, score
from engine.text import like

from .test_agents import db
from .test_scout import NOW, Web, claude

TODAY = dt.date.today()
ago = lambda n: (TODAY - dt.timedelta(days=n)).isoformat()
advert = lambda n, title="Java Developer", days=60, place="London", **k: {"item": f"j{n}", "title": title, "body": "", "link": f"https://jobs.northmoor.example/{n}", "published": ago(days), "company": "", "country": "", "place": place, **k}


class StillOpen(unittest.TestCase):
    """A job list shows every open advert each time."""
    def setUp(self):
        self.d = d = db(); d.execute("insert into sources(id, name, reader, address, account_id, country) values ('jobs', 'Jobs', 'ashby', 'northmoor', 'A1', 'United Kingdom')")
        d.execute("insert into people(id, account_id, first, last, title, country, linkedin) values ('C1', 'A1', 'Anna', 'Reed', 'Chief Technology Officer', 'United Kingdom', 'https://www.linkedin.com/in/c1')"); d.execute("insert into company_checks values ('A1', ?)", (TODAY.isoformat(),)); d.commit()

    def visit(self, *adverts, day=TODAY):
        self.d.execute("update sources set next_at = '1970-01-01' where id = 'jobs'")
        with mock.patch.dict(searcher.READERS, ashby=lambda web, s: list(adverts)): r = searcher.run(self.d, readers=["ashby"], web=object(), today=day, workers=1, say=lambda *a, **k: None)
        matcher.Matcher(self.d, day).run(); closer.run(self.d, day); return r

    def signals(self, kind="Jobs open for a long time"): return [dict(r) for r in self.d.execute("select * from signals where signal = ?", (kind,))]
    def line(self): r = self.d.execute("select state, line from outreach").fetchone(); return r["state"], json.loads(r["line"])

    def test_jobs_that_stay_open_make_a_company_ready(self):
        self.visit(advert(1, days=200), advert(2, "Data Engineer", 60)); state, line = self.line()
        self.assertEqual(state, "Ready"); self.assertIn("still open today", json.dumps(line))
        self.assertEqual(company.load(self.d)["signals"]["A1"][0]["date"], ago(60))                                        # the day of the advert itself stays what it is

    def test_a_list_that_changes_keeps_one_signal_and_brings_it_up_to_date(self):
        self.visit(advert(1), advert(2)); self.visit(advert(1), advert(2), advert(3, "Data Engineer")); self.visit(advert(2), advert(3, "Data Engineer"))
        s = self.signals(); self.assertEqual(len(s), 1); self.assertIn("2 technology jobs", s[0]["title"]); self.assertIn("Data Engineer", s[0]["title"])

    def test_texts_keep_the_words_they_were_written_about(self):
        self.visit(advert(1), advert(2)); was = self.signals()[0]; self.d.execute("insert into messages(account_id, person, signal_id, state) values ('A1', 'C1', ?, 'approved')", (str(was["id"]),)); self.d.execute("update still_open set at = ?", (ago(9),)); self.d.commit()
        self.visit(advert(1), advert(2), advert(3)); self.assertEqual([x["title"] for x in self.signals()], [was["title"]]); self.assertEqual(self.d.execute("select at from still_open").fetchone()[0], TODAY.isoformat())

    def test_adverts_that_are_gone_get_old(self):
        self.visit(advert(1), advert(2)); self.d.execute("update still_open set at = ?", (ago(40),)); self.d.commit(); self.visit(advert(9, "Chef"))
        self.assertEqual(self.d.execute("select at from still_open").fetchone()[0], ago(40)); company.refresh(self.d, today=TODAY); self.assertNotEqual(self.line()[0], "Ready")

    def test_points(self):
        s = {"short": "Jobs open for a long time", "date": ago(100), "proof": "Page opened"}
        self.assertLess(score.points(s, TODAY)["points"], score.CFG["min_reason_points"]); self.assertEqual(score.points({**s, "open": TODAY.isoformat()}, TODAY)["points"], 36)


class Website(unittest.TestCase):
    U = "https://paper.example/1"; GOOD = '<p>Eastfield Pay replaces its core</p><a href="https://social.example/x">x</a><a href="https://www.eastfield-pay.example/about">y</a>'
    def setUp(self):
        self.d = d = db(); d.execute("insert into accounts(id, name, country, origin, state) values ('N1', 'Eastfield Pay', 'United Kingdom', 'found by the Searcher', 'new: fill in details')")
        d.execute("insert into signals(id, account_id, signal, title, link, published, source_id, sure, how, fits) values (1, 'N1', 'Replacing an old system', 'x', ?, ?, 'news', 'likely', 'Named by the AI Reader', 'unknown')", (self.U, ago(3))); d.execute("insert into company_checks values ('N1', ?)", (TODAY.isoformat(),)); d.commit(); closer.run(d, TODAY)
    def see(self, page): checker.run(self.d, web=Web({self.U: page}), today=TODAY); closer.run(self.d, TODAY); return tuple(self.d.execute("select c.state, a.website from checks c, accounts a where a.id = 'N1'").fetchone())

    def test_the_page_that_names_a_new_company_tells_its_website(self):
        self.assertEqual(self.see(self.GOOD), ("named", "eastfield-pay.example")); self.assertIn("leads there", self.d.execute("select words from facts where field = 'website'").fetchone()[0])

    def test_without_such_a_link_it_waits_and_is_asked_again_when_the_website_is_there(self):
        page = '<p>Eastfield Pay replaces its core</p><a href="https://ep-group.example">x</a>'; self.assertEqual(self.see(page), ("not named", ""))
        self.assertEqual(checker.todo(self.d, TODAY, 9), [])                                                               # not every hour the same page
        self.d.execute("update accounts set website = 'ep-group.example' where id = 'N1'"); self.d.commit(); self.assertEqual(self.see(page)[0], "named")

    def test_rows_from_before_are_asked_once_more(self):
        self.d.execute("insert into checks(signal_id, state, note) values (1, 'not named', ?)", (company.NO_SITE[0],)); self.d.commit(); self.assertEqual(self.see(self.GOOD)[0], "named")

    def test_waiting_for_a_website_does_not_use_up_the_reason(self):
        self.see("<p>Eastfield Pay</p>"); self.d.execute("update checks set at = ?", (ago(20) + " 10:00:00",)); self.d.commit(); self.assertFalse(company.load(self.d)["signals"]["N1"][0]["no_proof"])
        self.d.execute("update checks set note = 'Not in the text'"); self.d.commit(); self.assertTrue(company.load(self.d)["signals"]["N1"][0]["no_proof"])

    def test_whose_address_it_can_be(self):
        for name, site, yes in (("Trelborg Group", "https://www.trelborg.example", 1), ("Calk AB", "calkrobotics.example", 1), ("Jämtkraft Aktiebolag", "jamtkraft.example", 1), ("Eastfield Pay", "eastfield.co.uk", 1), ("Eastfield Pay", "paper.example", 0), ("EP", "ep.example", 0), ("Northmoor Financial Services Holding", "north.example", 0)): self.assertEqual(like(name, site), bool(yes), name)


@mock.patch.dict(scout.CFG, companies=1)                                                    # one at a time shows the order
class LookUp(unittest.TestCase):
    def setUp(self):
        self.d = d = db()
        for i, name, country, kind, day in (("N1", "Oldfield", "Sweden", "Jobs open for a long time", "2026-03-01"), ("N2", "Westfield Pay", "Sweden", "New technology chief", "2026-12-28"), ("N3", "Farfield", "", "Replacing an old system", "2026-12-29")):
            d.execute("insert into accounts(id, name, country, origin, state) values (?,?,?,'found by the Searcher','new: fill in details')", (i, name, country)); d.execute("insert into signals(account_id, signal, title, source_id, published, saved_at, sure, fits, points) values (?,?,'x','news',?,?,'certain','unknown',38)", (i, kind, day, day))
        d.commit()
    def asked(self, ask, **k):
        seen = []
        def spy(system, content, *a): seen.append(content.split(".")[0]) if system == scout.FIND_FIRM else None; return ask(system, content, *a)
        scout.fill(self.d, 30, NOW, spy, Web({}), "k", **k); return seen

    def test_a_dead_reason_is_not_looked_up_and_an_unknown_country_gets_every_third_turn(self):
        empty = claude(where={"website": "", "pages": []}); rows = lambda n: self.d.executemany("insert into runs(agent, started, numbers) values ('filler', '2026-01-01', '{}')", [()] * n)
        self.assertEqual(self.asked(empty), ["The company: Westfield Pay"]); self.d.execute("delete from facts"); self.d.execute("delete from runs"); rows(2); self.d.commit()
        self.assertEqual(self.asked(empty), ["The company: Farfield"]); self.assertEqual(self.asked(empty), ["The company: Westfield Pay"]); self.assertEqual(self.asked(empty), [])

    def test_one_answer_that_is_always_cut_off_does_not_stop_the_others(self):
        def cut(*a): raise ValueError("stopped: max_tokens")
        def down(*a): raise requests.ConnectionError()
        self.assertEqual((self.asked(down), self.asked(down)), (["The company: Westfield Pay"],) * 2)                     # nobody was there, so the same again
        self.d.execute("delete from runs"); self.d.commit(); self.assertEqual((self.asked(cut), self.asked(cut)), (["The company: Westfield Pay"], ["The company: Farfield"]))
        self.assertEqual(self.d.execute("select value from facts where account_id = 'N2'").fetchone()[0], (NOW.date() - dt.timedelta(days=scout.CFG["again_days"] - 1)).isoformat())       # tomorrow again


class Words(unittest.TestCase):
    def test_titles(self):
        for t in ("Salesforce Developer", "Java Developer, Sales Platform", "Software Engineer (Customer Platform)", "Backend Developer - Legal Tech", "Programmerare", "Mjukvaruingenjör", "Inżynier oprogramowania", "iOS Engineer", "Data Scientist", "Ohjelmistosuunnittelija", "QA Tester", "IT Manager", "It-säkerhetsspecialist"): self.assertTrue(searcher.is_tech(t), t)
        for t in ("Make it happen! Store Manager", "Software Sales Executive", "Legal Counsel IT", "Customer Support IT", "Sommerjobb for IT-studenter", "Sommarjobb utvecklare", "Werkstudent Softwareentwicklung", "Staż w dziale IT"): self.assertFalse(searcher.is_tech(t), t)

    def test_places(self):
        for p in ("", "Münster", "Lund, Sweden", "Rzeszów", "Swindon", "Berlin, DE", "London, UK; New York, NY, United States", "London, New York", "Remote / Hybrid"): self.assertTrue(searcher.in_reach(p, "Germany"), p)
        for p in ("Rio de Janeiro", "Ciudad de México", "Wilmington, DE", "Cambridge, MA", "London, Ontario", "New York", "Remote - US"): self.assertFalse(searcher.in_reach(p, "Germany"), p)
        self.assertFalse(searcher.in_reach("Remote", ""))

    def test_headlines_that_were_missed(self):
        for t, s in {"Nordlicht migriert zu SAP S/4HANA": "Replacing an old system", "Northmoor upgrades core banking system": "Replacing an old system", "Fjordbanken har bytt affärssystem": "Replacing an old system", "Northmoor herds 100 SAP systems into the cloud": "Move to the cloud", "Neue IT-Chefin bei Nordlicht": "New technology chief", "Anna Berg tillträder som CIO på Fjordbanken": "New technology chief",
                     "Anna Nowak dyrektorem ds. IT w Banku Morskim": "New technology chief", "Northmoor Bank buys payments firm Harbourlight": "Takeover planned", "Northmoor announces £50m IT investment programme": "Large change programme"}.items(): self.assertIn(s, [x for x, _ in searcher.news(t, "")], t)
        for t in ("Director buys shares in Northmoor Bank", "Northmoor Bank buys back bonds"): self.assertEqual(searcher.news(t, ""), [], t)

    def test_the_reader_has_a_list_of_countries(self):
        allowed = reader_ai.FORM["properties"]["country"]["enum"]; self.assertTrue({"United Kingdom", "Germany", "Other", ""} <= set(allowed)); self.assertNotIn("UK", allowed)
        a = {"useful": True, "company": "Eastfield Pay", "signal": "Replacing an old system", "exact_words": "Eastfield Pay replaces its core", "country": "Other"}; self.assertEqual(reader_ai.check(a, "Eastfield Pay replaces its core"), "It is outside Europe"); self.assertEqual(reader_ai.check({**a, "country": ""}, "Eastfield Pay replaces its core"), "")


class Texts(unittest.TestCase):
    BANNER = "We use cookies to make this website work in the best way for you, and for statistics."
    def test_a_notice_about_cookies_is_no_text(self):
        u = "https://jobs.example/1"; see = lambda page: checker.story(Web({u: page}), u, "")
        self.assertEqual(see(f"<p>{self.BANNER}</p>")[0], "no answer"); long = "You build the payments platform of Eastfield Pay together with five other developers."
        self.assertEqual(see(f"<p>{self.BANNER}</p><p>{long}</p>")[2], long)

    def test_lost_texts_come_back_once_with_the_website(self):
        d = db(); d.execute("insert into accounts(id, name, country, origin) values ('N1', 'Calk AB', 'Sweden', 'found by the Searcher')"); d.execute("insert into finds(id, source_id, item, title, body, signal) values (5, 'news', 'x', 't', 'Employer website: calk.example . Developer', 'Hiring')")
        d.execute("insert into signals(id, account_id, signal, title, body, source_id, find_id, saved_at) values (1, 'N1', 'Hiring', 't', ?, 'news', 5, '2026-12-31 10:00:00')", (self.BANNER,)); d.execute("insert into texts(signal_id, state) values (1, 'read')"); d.commit()
        with mock.patch.dict(clean_up.CFG, {"steps": [s for s in clean_up.CFG["steps"] if "banner" in s]}): self.assertEqual(clean_up.run(d), {"texts put back": 1}); self.assertEqual(clean_up.run(d), {})
        self.assertEqual(d.execute("select count(*) from texts").fetchone()[0], 0); facts.run(d); self.assertEqual(d.execute("select website from accounts where id = 'N1'").fetchone()[0], "calk.example")

    def test_the_swedish_feed_tells_the_website_in_more_than_one_place(self):
        job = {"id": "1", "headline": "Developer", "employer": {"name": "Calk AB", "url": None}, "application_details": {"url": "https://calk.varbi.com/1", "email": "jobs@calkrobotics.example"}, "application_contacts": [{"email": "bo@agency.example"}], "publication_date": ago(2), "description": {"text": "x"}}
        class One:
            def get(self, url): return json.dumps({"hits": [{**job, "id": str(n)} for n in range(3)]}).encode(), None
        items = readers.jobtech(One(), {"address": "field:x"}); found = searcher.employers(items, TODAY); self.assertTrue(found[0]["body"].startswith("Employer website: calkrobotics.example"), found[0]["body"])


if __name__ == "__main__":
    unittest.main()
