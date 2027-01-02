"""The review of the search on 2 January 2027: articles about many companies, headlines that named the wrong one, career pages that showed nothing, adverts whose words no rule knew, pages that were read too seldom, and the weekly test. All companies are invented."""
import datetime as dt
import os
import tempfile
import types
import unittest
from unittest import mock

from agents import careers, checker, matcher, readers, recall, roundups, searcher, store

from engine.match import Accounts, match

from .test_agents import DAY, db

HOME, ART = "https://itpaper.example/", "https://itpaper.example/article/1/die-auf-aus-und-umsteiger-2026.html"


class Pages:
    def __init__(self, pages): self.pages, self.asked = pages, []
    def allowed(self, url): return "closed" not in url
    def get(self, url, **k):
        self.asked.append(url)
        if url not in self.pages: raise ValueError("gone")
        return self.pages[url].encode(), types.SimpleNamespace(url=url, encoding="utf8")


def told(*parts, day="2026-12-22"):
    return f'<script type="application/ld+json">{{"datePublished":"{day}T04:30:00+01:00"}}</script>' + "".join(f'<p class="x"><strong>{name}<br></strong>{text} <a href="https://itpaper.example/more">Mehr erfahren</a></p>' for name, text in parts)


NORTH = ("Nordlicht Gruppe", 'Seit dem 1. Dezember 2026 verantwortet Anna Reed als Chief Information Officer (CIO) die IT der <a href="https://www.nordlicht.example/">Nordlicht Gruppe</a>.')
SOON = ("Alder", "Zum 30. Juni 2027 gibt Ben Holm seine Posten ab. Einen Tag später, am 1. Juli 2027, zieht er als neuer CIO in den Vorstand der Alder SE ein, zunächst bis zum 30. Juni 2030.")


class Roundups(unittest.TestCase):
    def see(self, *parts, today=DAY): return roundups.entries(told(*parts), ART, today)

    def test_each_company_is_one_item_with_its_own_words_and_day(self):
        a, b = self.see(NORTH, SOON)
        self.assertEqual((a["company"], a["published"], a["signal"], a["link"]), ("Nordlicht Gruppe", "2026-12-01", "New technology chief", ART))
        self.assertIn("verantwortet Anna Reed als Chief Information Officer", a["proof"]); self.assertNotIn("Mehr erfahren", a["body"]); self.assertIn("Employer website: nordlicht.example", a["body"])
        self.assertEqual((b["company"], b["signal"], b["published"]), ("Alder", "New technology chief, starts soon", "2026-12-22"))          # the day is still to come, so the news is as old as the article

    def test_the_end_of_a_contract_and_an_earlier_job_are_not_the_day(self):
        latest = dt.date(2027, 12, 29)
        self.assertEqual(roundups.starts("Ab dem 1. Januar 2027 rückt sie auf, bestellt bis zum 31. Dezember 2027", latest), "2027-01-01")
        self.assertEqual(roundups.starts("Erst im Mai 2025 trat er an. Ab Januar 2027 zieht er in den Vorstand ein", latest), "2027-01-01")
        self.assertEqual([roundups.starts(x, latest) for x in ("Since March 3, 2026 she leads IT", "on 3 March 2026", "Nach sechs Jahren tritt er ab", "am 31. Februar 2026")], ["2026-03-03", "2026-03-03", "", ""])

    def test_what_is_no_company_or_no_it_job_is_left_out(self):
        text = "Seit dem 1. Dezember 2026 ist Anna Reed die neue CIO und leitet dort die gesamte IT."
        self.assertEqual(self.see(("Rheinland-Pfalz", text), ("NORD e.V.", text), ("Nordlicht", "Seit dem 1. Dezember 2026 ist Anna Reed die neue Chefin des Einkaufs in Hamburg.")), [])

    def test_a_name_that_the_text_does_not_hold_is_not_believed(self):
        x, = self.see(("Genau", "Zum 1. Dezember 2026 trat Anna Reed als Group Chief IT Officer (CIO) beim Unternehmen Fjordkraft Pay an.")); self.assertEqual(x["company"], ""); self.assertFalse(x["title"].startswith("Genau"))

    def test_somebody_who_only_goes(self):
        x, = self.see(("Nordlicht", "CIO Anna Reed verlässt Nordlicht auf eigenen Wunsch, die Stelle ist noch offen.")); self.assertEqual((x["signal"], x["published"]), ("Leader leaves", ""))

    def test_the_article_is_found_on_the_front_page_and_counts_once(self):
        front = f'<a href="{ART}">News Die Auf-, Aus- und Umsteiger der CIO-Community 2026</a><a href="https://itpaper.example/article/2/x.html">Wie eine Bank ihre Systeme erneuert hat und warum</a><a href="https://itpaper.example/article/3/gone.html">Die CIO-Auf- und Aussteiger im Oktober 2026</a>'
        web = Pages({HOME: front, ART: told(NORTH, NORTH)}); self.assertEqual([i["company"] for i in roundups.read(web, HOME, DAY)], ["Nordlicht Gruppe"]); self.assertNotIn("https://itpaper.example/article/2/x.html", web.asked)
        self.assertEqual(roundups.read(Pages({HOME: "<p>Nothing new</p>"}), HOME, DAY), [])
        with self.assertRaises(readers.Refused): roundups.read(Pages({}), "https://closed.example/", DAY)

    def test_from_the_page_to_the_signal(self):
        d = db(); self.addCleanup(d.close); d.execute("update sources set active = 0"); d.execute("insert into sources(id, name, reader, address, country, kind) values ('r', 'IT paper', 'roundup', ?, 'Germany', 'Trade press')", (ART,)); d.commit()
        old = ("Oldfield", "Seit dem 1. März 2026 leitet Anna Reed als neue CIO die IT von Oldfield in Hamburg.")
        fjord = ("Fjordkraft Pay", "Anna Reed ist seit 1. Dezember 2026 CIO der Fjordkraft Pay AS und leitet dort die IT.")
        say = searcher.run(d, web=Pages({ART: told(NORTH, fjord, old)}), today=DAY, workers=1, say=lambda *a, **k: None); self.assertEqual(say["finds"], 2)
        matcher.Matcher(d, DAY).run(); rows = {r["account_id"]: r for r in d.execute("select * from signals")}
        self.assertEqual(rows["A2"]["signal"], "New technology chief"); new = next(d.execute("select * from accounts where id = ?", (i,)).fetchone() for i in rows if i != "A2"); self.assertEqual((new["name"], new["country"]), ("Nordlicht Gruppe", ""))          # the paper does not say where it is from
        self.assertEqual(checker.thin(d, DAY, 50), [])                                         # the text of the whole article is about others


class WhoIsMeant(unittest.TestCase):
    first = staticmethod(lambda t: [n for n, _ in searcher.news(readers.plain(t), "")])

    def test_a_product_chief_is_no_purchasing_chief(self):
        for t in ("Northmoor strengthens its leadership team with a new CTO and CPO", "Northmoor appoints Anna Reed as Chief Product Officer, the new CPO will lead product"): self.assertNotIn("New purchasing leader", self.first(t), t)
        for t in ("Northmoor appoints Anna Reed as CPO to lead procurement", "Neuer Einkaufsleiter bei Northmoor", "Northmoor names new chief procurement officer"): self.assertIn("New purchasing leader", self.first(t), t)

    def test_a_board_member_for_it_and_signs_that_nobody_sees(self):
        for t in ("Anna Reed wird Bereichs\u00advorstand Customer Service &amp; IT der Nordlicht Gruppe", "Anna Reed wird Bereichsvorstand „Customer Service & IT“ bei Nordlicht", "Neuer IT-&shy;Vorstand bei Nordlicht ernannt"): self.assertEqual(self.first(t), ["New technology chief"], t)
        self.assertEqual(self.first("Anna Reed wird Vorstand für das Privatkundengeschäft von Nordlicht"), [])

    def test_running_the_it_of_somebody_is_no_takeover(self):
        self.assertEqual(self.first("Datenhaus übernimmt IT-Betrieb bei Händler Northmoor"), ["Works with outside teams"]); self.assertIn("Takeover planned", self.first("Nordlicht übernimmt Softwarehaus Alder"))

    def who(self, title, signal, sector="Banking"):
        d = db(); self.addCleanup(d.close); d.execute("insert into accounts(id, name, country, sector, people) values ('A8', 'Datenhaus', 'Germany', 'Consulting & IT Services', 3000)"); d.execute("insert into accounts(id, name, country, sector, people) values ('A9', 'Harbourlight', 'United Kingdom', ?, 3000)", (sector,)); d.commit()
        hits, state = matcher.Matcher(d, DAY).companies({"company": "", "company_country": "", "address": "https://paper.example", "source_country": "", "account_id": None, "title": title, "signal": signal, "kind": "Trade press", "reader": "rss", "body": ""})
        return [a["id"] for a, _, _ in hits], state

    def test_the_supplier_is_not_the_buyer(self):
        self.assertEqual(self.who("Datenhaus übernimmt IT-Betrieb bei Unbekannt", "Works with outside teams"), ([], "needs reader"))
        self.assertEqual(self.who("Datenhaus übernimmt IT-Betrieb bei Harbourlight", "Works with outside teams")[0], ["A9"]); self.assertEqual(self.who("Datenhaus names new CTO", "New technology chief")[0], ["A8"])

    def test_the_family_name_of_the_new_chief_is_no_company(self):
        for t in ("Ocular Appoints Ben Harbourlight as Chief AI Officer", "Ben Harbourlight joins Ocular as CTO", "Ocular beruft Dr. Ben Harbourlight zum CIO"): self.assertEqual(self.who(t, "New AI leader"), ([], "needs reader"), t)
        for t in ("Harbourlight appoints Ben Reed as Chief AI Officer", "Lender Harbourlight names Ben Reed CTO", "Ben Reed joins Harbourlight as CTO"): self.assertEqual(self.who(t, "New technology chief")[0], ["A9"], t)


class SameCompany(unittest.TestCase):
    """What the first run found on 2 January 2027: three of 16 companies went to the wrong entry."""
    def find(self, name, country, *known):
        m = match({"company": name, "country": country, "link": ""}, Accounts([dict(id=f"A{n}", name=x, country=c, aliases=[]) for n, (x, c) in enumerate(known)])); return (m["account"] or {}).get("id"), m["sure"]

    def test_the_company_of_the_country_wins_over_the_same_name_abroad(self):
        two = (("Northrisk", "Poland"), ("Northrisk Versicherungen", "Germany")); self.assertEqual(self.find("Northrisk", "Germany", *two), ("A1", "likely")); self.assertEqual(self.find("Northrisk", "Poland", *two), ("A0", "certain"))
        self.assertEqual(self.find("Northrisk", "Germany", two[0])[0], "A0")                              # when we know only one it is that one, as before
        self.assertEqual(self.find("Nordlicht Gruppe", "Germany", ("Nordlicht Gruppe Deutschland", "Germany")), ("A0", "likely"))

    def test_another_word_behind_the_name_is_another_company(self):
        self.assertIsNone(self.find("Nordlicht", "Germany", ("Nordlicht Maschinenbau", "Germany"))[0]); self.assertIsNone(self.find("Nord", "Germany", ("Nord Versicherung", "Germany"))[0])          # too short to be sure
        self.assertIsNone(self.find("Nordlicht", "Germany", ("Nordlicht Insurance", "Germany"), ("Nordlicht Versicherung", "Germany"))[0])          # two of them, so nobody can say which

    def test_two_ways_to_write_one_letter(self):
        self.assertEqual(self.find("Messe Süderhafen", "Germany", ("Messe Suederhafen", "Germany")), ("A0", "certain")); self.assertEqual(self.find("Messe Suederhafen", "Germany", ("Messe Süderhafen", "Germany")), ("A0", "certain"))
        hits = matcher.spans("Neuer CIO bei Messe Süderhafen", Accounts([dict(id="A0", name="Messe Suederhafen", country="Germany", aliases=[])]), set()); self.assertEqual([h[1] for h in hits], ["Messe Süderhafen"])


class Careers(unittest.TestCase):
    TEXT = "<p>" + "We build the payment systems of the company together with five other teams in London. " * 5 + "</p>"
    wanted = staticmethod(searcher.is_tech)

    def test_the_address_names_the_job_when_the_headline_is_the_same_everywhere(self):
        see = lambda url, label="", head="Career opportunities": [i["title"] for i in careers.plain_advert(f"<h1>{head}</h1>{self.TEXT}<a>Apply now</a>", url, self.wanted, label)]
        self.assertEqual(see("https://nm.example/careers/c43d96-software-engineer"), ["Software engineer"]); self.assertEqual(see("https://nm.example/careers/49841", "Java Developer"), ["Java Developer"])
        self.assertEqual(see("https://nm.example/careers/c43d96-risk-manager", "Risk Manager London Technology Software"), []); self.assertEqual(see("https://nm.example/careers/software-engineer", head="Our new office in Leeds"), [])

    def test_a_german_advert_is_known_by_its_title(self):
        self.assertEqual(len(careers.plain_advert(f"<h1>Software Developer (w/m/d)</h1>{self.TEXT}", "https://nm.example/stellenangebote/software-developer-wmd", self.wanted)), 1)
        self.assertEqual(careers.plain_advert(f"<h1>Software Developer</h1>{self.TEXT}", "https://nm.example/x/software-developer", self.wanted), [])
        self.assertTrue(careers.JOB.search("/jobportal/nm/viewAusschreibung/2025-051.html"))

    def test_oracle_under_the_own_name_of_the_company(self):
        page = '<link href="https://fa-nm.fa.ocs.oraclecloud.com:443/hcmUI/CandidateExperience/images/x.png">'; real = "https://fa-nm.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1"
        self.assertEqual(careers.leads_to(page, "https://jobs.nm.example/en/sites/CX_1/jobs"), real); self.assertEqual(careers.known_system(real), ("oracle", real)); self.assertNotEqual(careers.leads_to(page, "https://jobs.nm.example/jobs"), real)


class Adverts(unittest.TestCase):
    def see(self, text, title="Senior Software Engineer"): return [s["signal"] for s in searcher.jobs([dict(item="1", title=title, body=text, link="l", published="2026-12-20", company="", country="", place="London, United Kingdom")], DAY)]

    def test_sentences_that_no_rule_knew(self):
        for t in ("Right now we’re rebuilding much of the platform behind it, country by country.", "The Ledger team is rebuilding all of our ledgers as one platform.", "You support the modernisation of established accountancy applications.", "We are gradually modernising a mature platform into small services."): self.assertEqual(self.see(t), ["Rebuilding the software"], t)
        for t in ("We are evolving the product from a legacy monolithic platform into a modern cloud-native application.", "Drive our cloud migration without slowing delivery.", "The team drives an active architecture migration.", "Northmoor is implementing a new core insurance administration system.", "You migrate on-premises data workloads to the cloud."): self.assertEqual(self.see(t), ["Replacing an old system"], t)

    def test_what_only_sounds_like_it(self):
        for t in ("Whether you are rebuilding a pricing model for a product or testing it, we help.", "You contribute to the modernization of market operations workflows.", "You guide our customers through large-scale migrations.", "Experience with a cloud migration is a plus.", "You lead the modernisation of our offices."): self.assertEqual(self.see(t), [], t)

    def test_the_systems_of_customers_are_not_our_matter(self):
        for t in ("You replace the functionality of legacy systems used by our customers.", "Our offering modernises our customer’s legacy relational applications.", "You help our customers to migrate from their mainframe to the cloud.", "Our platform helps organizations modernize legacy workloads.", "Sie beraten Kunden bei der Einführung von SAP S/4HANA.", "Du übernimmst Migrationen, etwa für große Praxen, Kliniken oder ungewöhnliche Altsysteme.", "Legacy modernisation experience: you know when to wait."): self.assertEqual(self.see(t), [], t)
        for t in ("We are rebuilding the platform that our customers use every day.", "You migrate our customers from the legacy platform to our new product.", "We modernise our legacy core system for 2 million customers."): self.assertTrue(self.see(t), t)

    def test_others_who_work_on_the_system_speak_about_it_too(self):
        t = "Northmoor is implementing a new core insurance administration system."
        for title in ("Business Analyst, Life and Pension", "Programme Manager", "Development Lead"): self.assertEqual(self.see(t, title), ["Replacing an old system"], title)
        for title in ("Nurse", "Sales Programme Manager", "Product Manager Trainee"): self.assertEqual(self.see(t, title), [], title)
        many = [dict(item=str(n), title="Business Analyst", body="We like tea.", link="l", published="2026-12-20", company="", country="", place="London") for n in range(9)]; self.assertEqual(searcher.jobs(many, DAY), [])          # they are no technology jobs to count


class Rhythm(unittest.TestCase):
    def setUp(self):
        self.d = db(); self.addCleanup(self.d.close)
        for a, fits in (("A1", "yes"), ("A2", "low")): self.d.execute("insert into lines(account_id, name, state, fits) values (?, ?, 'x', ?)", (a, a, fits))
        self.d.execute("delete from sources")
        for i, a, state in (("fits", "A1", "read"), ("low", "A2", "read"), ("no", "A1", "said no: answered 403")): self.d.execute("insert into sources(id, name, reader, address, account_id, every_hours, last_at, last_state, next_at) values (?, ?, 'page', ?, ?, 720, '2026-12-29T10:00:00', ?, '2027-01-28T10:00:00')", (i, i, f"https://{i}.example", a, state))
        self.d.commit()

    def test_the_pages_of_companies_that_fit_come_sooner_and_only_once(self):
        self.assertEqual(searcher.sooner(self.d), 1); at = {r[0]: r[1][:10] for r in self.d.execute("select id, next_at from sources")}
        self.assertLessEqual(at["fits"], "2027-01-02"); self.assertEqual((at["low"], at["no"]), ("2027-01-28", "2027-01-28")); self.assertEqual(searcher.sooner(self.d), 0)

    def test_how_long_a_page_waits(self):
        s = {"account_id": "A1", "find_count": 3, "read_count": 9, "address": "https://x.example"}
        self.assertEqual([searcher.pause({**s, "every_hours": h, "fits": f}, False) for h, f in ((720, "yes"), (720, "low"), (24, "yes"))], [72, 720, 24]); self.assertEqual(searcher.pause({**s, "every_hours": 720, "fits": "yes", "find_count": 0}, False), 72)
        self.assertEqual({r["id"]: r["fits"] for r in searcher.due(self.d, "2028-01-01", 10)}, {"fits": "yes", "low": "low", "no": "yes"})


class Recall(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 29, 12)

    def setUp(self):
        self.d = db(); self.addCleanup(self.d.close)
        for a, fits in (("A1", "yes"), ("A2", "low"), ("A3", "no")): self.d.execute("insert into lines(account_id, name, state, fits) values (?, ?, 'x', ?)", (a, a, fits))
    def event(self, a, signal="New technology chief", day="2026-12-15", link="https://paper.example/1", find=None):
        if find: self.d.execute("insert into finds(id, source_id, item, title, signal, link, state) values (?, 'news', ?, 't', ?, ?, 'matched')", (find, str(find), signal, link))
        return self.d.execute("insert into signals(account_id, signal, title, published, link, find_id, source_id) values (?,?,'t',?,?,?,?) returning id", (a, signal, day, link, find, "news" if find else None)).fetchone()[0]
    def n(self): return recall.count(self.d, recall.from_sheet(self.d, self.NOW.date()))

    def test_what_counts_as_found(self):
        self.event("A1"); self.event("A1", day="2026-12-20", link="https://other.example/2", find=7)                      # the same matter, found in another place
        self.event("A2", "Replacing an old system", link="https://www.linkedin.com/in/x"); self.event("A2", "Takeover done", link="https://x.example/3"); r = self.n()
        self.assertEqual((r["events"], r["found"], r["on pages we may open"], r["found there"], r["share"], r["share there"]), (3, 1, 2, 1, 0.333, 0.5)); self.assertEqual([m[1] for m in r["missed"]], ["Takeover done"])
        self.assertEqual(r["missed, nothing of the company is read"], 2); self.assertNotIn("Fjordkraft", recall.say(r))

    def test_a_second_proof_and_the_same_page_count_too(self):
        i = self.event("A1"); self.event("A2", link="https://www.paper.example/7/?utm=x"); self.assertEqual(self.n()["found"], 0)
        self.d.execute("insert into proofs(signal_id, link, source_id) values (?, 'l', 'news')", (i,)); self.d.execute("insert into finds(source_id, item, title, signal, link, state) values ('news', 'z', 't', 'x', 'https://paper.example/7', 'matched')"); self.assertEqual(self.n()["found"], 2)

    def test_what_is_no_event_or_not_ours_is_left_out(self):
        self.event("A1", "Several open jobs"); self.event("A1", "Open tender"); self.event("A3"); self.event("A1", day="2026-10-01"); i = self.event("A1"); self.d.execute("insert into signal_reviews(signal_id, answer) values (?, 'wrong company')", (i,)); self.assertEqual(self.n().get("events", 0), 0)

    def test_only_what_the_engine_looks_for(self):
        for s in ("One open job", "New partnership", "Won a contract", "New product launched"): self.event("A1", s)
        self.assertEqual(self.n().get("events", 0), 0)
        for s in ("New technology chief, starts soon", "Move to a new system", "AI project", "Data project"): self.event("A1", s)
        self.assertEqual(self.n()["events"], 4)

    def test_with_other_rules_it_runs_again_at_once(self):
        now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None); recall.run(self.d, now=now); self.assertFalse(recall.due(self.d, now))
        with mock.patch.object(recall, "RULES", 1): self.assertTrue(recall.due(self.d, now))

    def test_once_a_week_and_it_says_when_there_is_too_little(self):
        self.assertIn("too few", recall.run(self.d, now=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None))); self.assertIsNone(recall.run(self.d, now=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None))); self.assertIsNotNone(recall.run(self.d, force=True))
        self.assertIsNotNone(recall.run(self.d, now=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(days=7))); self.assertEqual(self.d.execute("select count(*) from runs where agent = 'recall' and ended is not null").fetchone()[0], 3)

    def test_a_list_from_outside(self):
        self.event("A1", find=5)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "events.csv")
            with open(path, "w", encoding="utf-8") as f: f.write("Company,Signal,Date,Link\nNorthmoor Bank,New technology chief,2026-12-18,https://x.example\nUnknown Ltd,New technology chief,2026-12-18,https://x.example/2\n,,,\n")
            r = recall.count(self.d, recall.from_file(self.d, path)); self.assertEqual((r["events"], r["found"], r["missed, company not known"]), (2, 1, 1)); self.assertIn("only 2 events", recall.run(self.d, path)); self.assertEqual(self.d.execute("select count(*) from runs where agent = 'recall'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
