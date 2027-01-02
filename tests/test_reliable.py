"""What the review of 2 January 2027 found: pages that are no list, a line in which new sources kept the good ones away, sites that say slow down, Oracle job lists, and words that prove nothing. All companies are invented."""
import datetime as dt
import json
import unittest
from unittest import mock


from agents import desk, careers, matcher, readers, scout, searcher, watcher
from engine import alarm, dashboard

from .test_agents import DAY, FakeWeb, db, feed
from .test_follow import Follow

ORA = "https://fa-nm.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1"


class Oracle:
    """A career site on Oracle Cloud with two adverts."""
    def __init__(self, closed=False): self.closed, self.asked = closed, []
    def allowed(self, url): return not self.closed
    def get(self, url, **k):
        self.asked.append(url)
        if "Details" in url: return json.dumps({"items": [{"ExternalDescriptionStr": "<p>We replace our legacy billing platform.</p>"}]}).encode(), None
        return json.dumps({"items": [{"TotalJobsCount": 2, "requisitionList": [{"Id": "7", "Title": "Senior Java Developer", "PostedDate": "2026-12-20", "PrimaryLocation": "London, United Kingdom"}, {"Id": "8", "Title": "Postman", "PostedDate": "2026-12-21", "PrimaryLocation": "London, United Kingdom"}]}]}).encode(), None


class OracleList(unittest.TestCase):
    def test_the_list_and_only_the_texts_that_matter(self):
        web = Oracle(); got = searcher.READERS["oracle"](web, {"address": ORA, "country": "United Kingdom", "have": {}})
        self.assertEqual([(i["title"], i["published"], i["link"]) for i in got], [("Senior Java Developer", "2026-12-20", ORA + "/job/7"), ("Postman", "2026-12-21", ORA + "/job/8")])
        self.assertEqual(sum("Details" in u for u in web.asked), 1); self.assertEqual([f["signal"] for f in searcher.jobs(got, DAY)], ["Replacing an old system"])

    def test_a_no_in_robots_counts(self):
        with self.assertRaises(readers.Refused): searcher.READERS["oracle"](Oracle(closed=True), {"address": ORA, "country": "", "have": {}})

    def test_a_link_to_it_is_understood(self):
        self.assertEqual(careers.known_system(ORA + "/jobs?mode=location"), ("oracle", ORA)); self.assertEqual(careers.known_system(careers.leads_to(f'<a href="{ORA}/requisitions">Jobs</a>', "https://www.nm.example/careers")), ("oracle", ORA))


class WrongPages(Follow):
    BAD = {"jobs": ("https://www.nm.example/unterwegs/baustellen-im-netz/", "https://www.nm.example/homepage-erstellen-lassen", "https://www.nm.example/services/schnittstellen", "https://www.nm.example/jours-et-vacances-scolaires", "https://www.nm.example/forestillinger/", "https://www.paper.example/2027/01/01/from-job-losses-to-robots-seven-things-to-expect"), "news": ("https://www.nm.example/media/report.pdf", "https://www.nm.example/route-planner/traffic-news", "https://www.nm.example/de/impressum")}
    GOOD = {"jobs": ("https://www.nm.example/karriere/stellenangebote", "https://www.nm.example/offene-stellen", "https://www.nm.example/ledige-stillinger", "https://www.nm.example/vacancies", "https://nm.wd3.myworkdayjobs.com/External/job/London/A-very-long-name-of-one-job-in-London_R1", ORA), "news": ("https://www.nm.example/newsroom", "https://www.nm.example/presse")}

    def test_what_is_a_list_and_what_is_not(self):
        for what in self.BAD:
            for u in self.BAD[what]: self.assertTrue(watcher.wrong(what, u), u)
            for u in self.GOOD[what]: self.assertFalse(watcher.wrong(what, u), u)
        for u in self.BAD["jobs"][:5]: self.assertFalse(watcher.R["job_words"].search(u), u)
        for u in self.GOOD["jobs"][:4]: self.assertTrue(watcher.R["job_words"].search(u), u)

    def test_wrong_pages_go_and_the_company_is_looked_at_again(self):
        self.d.execute("insert into sources(id, name, reader, address, account_id) values ('jobs:A1', 'x', 'careers', 'https://www.eastfield.example/baustellen', 'A1')"); self.d.execute("insert into places(account_id, kind, address, source_id) values ('A1', 'Job page', 'https://www.eastfield.example/baustellen', 'jobs:A1')"); self.d.execute("insert into watched(account_id, state) values ('A1', 'read')"); self.d.commit()
        self.assertEqual(watcher.tidy(self.d), 1); self.assertEqual(self.sources(), {}); self.assertIsNone(self.d.execute("select 1 from watched").fetchone()); self.assertEqual(dict(watcher.follow(self.d)), {})

    def test_a_page_for_the_press_that_is_read_already_stays(self):
        self.assertTrue(watcher.wrong("news", "https://www.nm.example/kontakt/presse/")); self.assertFalse(watcher.no_list("news", "https://www.nm.example/kontakt/presse/")); self.assertFalse(watcher.R["news_words"].search("/de/impressum"))

    def test_a_page_that_gave_something_stays(self):
        self.d.execute("insert into sources(id, name, reader, address, account_id, find_count) values ('jobs:A1', 'x', 'careers', 'https://www.eastfield.example/baustellen', 'A1', 2)"); self.assertEqual(watcher.tidy(self.d), 0)

    def test_the_real_list_takes_the_place_of_a_page_that_shows_nothing(self):
        self.d.execute("insert into sources(id, name, reader, address, account_id, last_state, last_at) values ('jobs:A1', 'x', 'careers', 'https://www.eastfield.example/careers', 'A1', 'read', '2026-12-28')"); self.place("Job system", ORA + "/jobs")
        watcher.follow(self.d); self.assertEqual(self.sources(), {"jobs:A1": ("oracle", ORA)}); self.assertEqual(self.d.execute("select source_id from places").fetchone()[0], "jobs:A1")
        self.assertEqual(dict(watcher.follow(self.d)), {})


class TheLine(unittest.TestCase):
    def row(self, i, read, address="https://x.example", reader="careers"): return {"id": i, "address": address, "reader": reader, "last_at": "2027-01-01" if read else None}

    def test_new_sources_do_not_keep_the_old_ones_away(self):
        most = searcher.CFG["per_run"]["careers"]; rows = [self.row(f"n{i}", False) for i in range(200)] + [self.row(f"o{i}", True) for i in range(200)]
        got = [r["id"][0] for r in searcher.pick(rows, 400)]; self.assertEqual((got.count("n"), got.count("o")), (most - most // 2, most // 2))
        self.assertEqual(len(searcher.pick(rows[:200], 400)), most); self.assertEqual(len(searcher.pick(rows[200:], 400)), most); self.assertEqual(len(searcher.pick([*rows[:200], *rows[200:203]], 400)), most)          # no place stays empty

    def test_one_server_for_many_employers_has_its_own_few_places(self):
        rows = [self.row(f"w{i}", False, f"https://f{i}.wd3.myworkdayjobs.com/External") for i in range(200)] + [self.row(f"c{i}", False) for i in range(200)]; got = [r["id"][0] for r in searcher.pick(rows, 400)]
        self.assertEqual((got.count("w"), got.count("c")), (searcher.CFG["per_run"]["myworkdayjobs.com"], searcher.CFG["per_run"]["careers"]))


class Answers(unittest.TestCase):
    def setUp(self): self.d = db(); self.addCleanup(self.d.close); self.d.execute("update sources set active = 0 where id = 'own'"); self.d.commit()
    def read(self, answer): self.d.execute("update sources set next_at = '1970-01-01'"); self.d.commit(); return searcher.run(self.d, web=FakeWeb({"https://paper.example/feed": answer}), today=DAY, workers=1, say=lambda *a, **k: None)
    def row(self): return tuple(self.d.execute("select fails, active, last_state from sources where id = 'news'").fetchone())

    def test_slow_down_never_switches_a_source_off(self):
        for _ in range(8): self.read(readers.Refused("answered 429"))
        self.assertEqual(self.row(), (0, 1, "said no: answered 429"))
        for _ in range(8): self.read(readers.Refused("answered 403"))
        self.assertEqual(self.row()[1], 0)

    def test_a_source_that_goes_silent_is_named(self):
        self.read(feed("Northmoor opens an office")); self.d.execute("update sources set find_count = 1 where id = 'news'"); empty = "<rss><channel></channel></rss>"
        for _ in range(2): self.read(empty)
        self.assertEqual(alarm.emptied(self.d), []); self.read(empty); self.assertIn("show nothing any more", alarm.emptied(self.d)[0]["say"]); self.read(feed("Northmoor opens a second office")); self.assertEqual(alarm.emptied(self.d), [])

    def test_a_disk_that_gets_full_is_named(self): self.assertEqual(alarm.disk(self.d), []); self.assertEqual(alarm.disk(self.d, 400 << 20), []); self.assertIn("80%", alarm.disk(self.d, 820 << 20)[0]["say"])

    def test_read_and_empty_is_said_in_words(self): self.assertEqual(dashboard.source_state("read", "2027-01-01", 0), ("empty", "Opens, but nothing was ever found on it")); self.assertEqual(dashboard.source_state("read", "2027-01-01", 5), ("read", ""))


class Buttons(unittest.TestCase):
    """Searches: read a source next, switch it off, and on again."""
    def setUp(self): self.d = db(); self.d.execute("update sources set last_at = '2027-01-01', last_state = 'read', read_count = 3, next_at = '2027-02-01' where id = 'news'"); self.d.commit()
    def press(self, what, i="news"): return desk.act(self.d, {"do": "source", "id": i, "what": what})
    def row(self): return tuple(self.d.execute("select active, last_state, next_at from sources where id = 'news'").fetchone())
    def shown(self): return next(s for s in dashboard.places_now(self.d)["source_rows"] if s["id"] == "news")

    def test_the_way_round(self):
        self.assertEqual(self.shown()["can"], ["again", "off"]); self.assertEqual(self.press("again"), ("", "/searches")); self.assertEqual(self.row()[2], "1970-01-01")
        self.press("off"); self.assertEqual(self.row()[:2], (0, "switched off by hand")); self.assertEqual((self.shown()["state"], self.shown()["can"]), ("off", ["on"]))
        self.press("on"); self.assertEqual(self.row(), (1, "", "1970-01-01")); self.assertEqual(self.shown()["state"], "never")

    def test_a_no_is_not_asked_sooner_and_what_the_rules_took_out_stays_out(self):
        self.d.execute("update sources set last_state = 'said no: answered 403' where id = 'news'"); self.assertIn("not possible", self.press("again")[0]); self.assertEqual(self.row()[2], "2027-02-01")
        self.d.execute("update sources set last_state = 'retired', active = 0 where id = 'news'"); self.assertIn("not possible", self.press("on")[0]); self.assertEqual(self.row()[0], 0)
        self.assertIn("not there", self.press("off", "nobody")[0]); self.assertIn("not possible", self.press("")[0])

    def test_sources_that_are_off_do_not_count(self):
        before = sum(dashboard.places_now(self.d)["sources"].values()); self.press("off"); self.assertEqual(sum(dashboard.places_now(self.d)["sources"].values()), before - 1)


class Arbeitnow(unittest.TestCase):
    """A board that gives its adverts page by page. All companies here are invented."""
    S = {"id": "arbeitnow", "name": "Arbeitnow", "reader": "arbeitnow", "address": "https://board.example/api", "country": "", "kind": "Job adverts", "account_id": None}
    def ad(self, n, boss, text="At East Field Pay you build our platform.", title="Java Developer"): return {"slug": f"{boss}-{n}", "company_name": boss, "title": title, "description": f"<p>{text}</p>", "url": f"https://board.example/{n}", "created_at": 1798200000, "location": "Berlin"}
    def web(self, *pages):
        def get(url):
            p = pages[int(url.split("page=")[1]) - 1]
            if isinstance(p, Exception): raise p
            return json.dumps({"data": p}).encode(), None
        return mock.Mock(get=mock.Mock(side_effect=get))

    def test_the_advert_says_the_name_of_the_company(self):
        for name, text, want in (("Eastfieldpay", "At East Field Pay you build.", "East Field Pay"), ("Skdse", "We build software.", ""), ("Northmoor GmbH", "We build.", "Northmoor GmbH"), ("quillfeather", "Quillfeather is a bank.", "Quillfeather")): self.assertEqual(readers.full_name(name, text), want)

    def test_several_adverts_of_one_employer_become_a_signal(self):
        web = self.web([self.ad(n, "Eastfieldpay") for n in range(3)] + [self.ad(9, "Skdse", "We build software.")], []); items = readers.arbeitnow(web, self.S)
        self.assertEqual({i["company"] for i in items}, {"East Field Pay"}); self.assertEqual(web.get.call_count, 2)
        self.assertEqual([(x["company"], x["signal"]) for x in searcher.look(self.S, items, {}, dt.date(2026, 12, 29))[0]], [("East Field Pay", "Several open jobs")])
        self.assertTrue(searcher.lists(self.S))

    def test_slow_down_ends_the_visit_and_keeps_what_came(self):
        web = self.web([self.ad(1, "Eastfieldpay")], readers.Refused("answered 429"), [self.ad(2, "Eastfieldpay")]); self.assertEqual(len(readers.arbeitnow(web, self.S)), 1); self.assertEqual(web.get.call_count, 2)
        with self.assertRaises(readers.Refused): readers.arbeitnow(self.web(readers.Refused("answered 429")), self.S)


class Words(unittest.TestCase):
    def test_titles_and_german_words_that_were_missed(self):
        for t in ("Staff Engineer", "VP Engineering", "Engineering Team Lead", "Scrum Master (m/w/d)", "Senior MLOps Engineer", "Back-End Engineer", "Penetration Tester"): self.assertTrue(searcher.is_tech(t), t)
        for t in ("Staff Nurse", "Principal Civil Engineer", "Team Lead Sales"): self.assertFalse(searcher.is_tech(t), t)
        for t, want in (("Du treibst die Modernisierung bestehender Anwendungen voran.", True), ("Gewachsene Systeme modernisieren.", True), ("Du betreust bestehende Kunden und Systeme.", False)): self.assertEqual(bool(searcher.in_body(searcher.J["old_system"], t)), want, t)


class Boards(unittest.TestCase):
    """A job board shows hundreds of employers. Adverts of one employer are looked at together."""
    S = {"reader": "rss", "kind": "Job adverts", "address": "https://board.example/rss", "country": "Germany", "account_id": None}
    def ad(self, n, title, body="", day="2026-12-20"): return readers.item(f"{title}{n}", title, body, f"https://board.example/{n}", day)

    def test_several_adverts_of_one_employer_are_a_signal_every_time(self):
        items = [self.ad(n, f"Java Developer {n} @ Tarnhelm Versicherung AG [50.000 - 70.000 €]") for n in range(3)] + [self.ad(9, "Java Developer @ Quillfeather GmbH [50.000 €]")]
        for known in ({}, {i["item"]: DAY for i in items}): finds, _ = searcher.look(self.S, items, known, DAY); self.assertEqual([(f["company"], f["signal"]) for f in finds], [("Tarnhelm Versicherung AG", "Several open jobs")])
        self.assertTrue(searcher.lists(self.S)); self.assertNotIn("@", finds[0]["title"])

    def test_the_employer_can_stand_in_the_text(self): self.assertEqual(searcher.who(self.ad(1, "Java Developer", "Tarnhelm • Flory 9, Warszawa 30k PLN")), "Tarnhelm"); self.assertEqual(searcher.who(self.ad(1, "Java Developer", "We • build " * 20)), "We"); self.assertEqual(searcher.who(self.ad(1, "Java Developer", "A long text about the work.")), "")

    def test_who_rents_out_people_and_public_offices_are_left_out(self):
        for firm in ("Verita HR", "Bechtle GmbH", "Universitätsklinikum Nordstadt", "Landeshauptstadt Nordstadt"): self.assertEqual(searcher.look(self.S, [self.ad(n, f"Java Developer {n} @ {firm}") for n in range(4)], {}, DAY)[0], [], firm)

    def test_it_goes_into_the_database_once(self):
        d = db(); self.addCleanup(d.close); d.execute("update sources set active = 0"); d.execute("insert into sources(id, name, reader, address, country, kind) values ('b', 'Board', 'rss', 'https://board.example/rss', 'Germany', 'Job adverts')"); d.commit()
        for _ in range(2): d.execute("update sources set next_at = '1970-01-01'"); d.commit(); searcher.run(d, web=FakeWeb({"https://board.example/rss": "<rss>" + "".join(f"<item><title>Java Developer {n} @ Tarnhelm AG [50.000 €]</title><link>https://board.example/{n}</link><pubDate>Sun, 20 Dec 2026 08:00:00 GMT</pubDate></item>" for n in range(3)) + "</rss>"}), today=DAY, workers=1, say=lambda *a, **k: None); matcher.Matcher(d, DAY).run()
        self.assertEqual([tuple(r) for r in d.execute("select a.name, a.country, s.signal from signals s join accounts a on a.id = s.account_id")], [("Tarnhelm AG", "Germany", "Several open jobs")]); self.assertEqual(d.execute("select count(*) from still_open").fetchone()[0], 1)


class Money(unittest.TestCase):
    """Pat agreed to five dollars for the look-up of new companies in January 2027."""
    def test_five_dollars_in_all_and_only_in_these_days(self):
        d = db(); self.addCleanup(d.close); left = lambda day, agent="filler": scout.free(d, 10, dt.datetime.fromisoformat(f"{day}T23:00:00+00:00"), agent)
        self.assertGreater(left("2027-01-02"), 2.5); self.assertAlmostEqual(left("2027-01-31"), 5.0, places=2); self.assertLess(left("2027-02-01"), 0.2); self.assertLess(left("2027-01-02", "scout"), 0.8); self.assertEqual(scout.free(d, 0, dt.datetime(2027, 1, 5, tzinfo=dt.timezone.utc), "filler"), 0)


class Proof(unittest.TestCase):
    def hit(self, k, text): return bool(searcher.in_body(searcher.J[k], text))

    def test_old_systems_need_a_change(self):
        for t in ("Du blir en del av ett större Cobol-community med över 35 utvecklare.", "Technologies: COBOL JCL Java Mobile SQL"): self.assertFalse(self.hit("old_system", t), t)
        for t in ("Mitarbeit an der Ablösung eines Legacy-Systems.", "Du begleitest die Migration vom Großrechner in die Cloud.", "We are migrating our legacy platform to AWS.", "Vi ersätter vårt äldre system under året."): self.assertTrue(self.hit("old_system", t), t)

    def test_a_move_to_a_new_sap_is_seen_in_german_word_order(self):
        for t in ("Sie begleiten den globalen Rollout von SAP S/4HANA in unseren Gesellschaften.", "Mitarbeit an der S/4HANA-Transformation in enger Abstimmung.", "Bei Tests und Einführung des neuen ERP-Systems mitwirken.", "Support our SAP S/4HANA Public Cloud transformation."): self.assertTrue(self.hit("old_system", t), t)
        for t in ("Nachweisbare Erfahrung als Architekt oder Technical Lead auf Kundenseite bei SAP-S/4HANA-Einführungen.", "Inhouse Consultant SAP S/4HANA FICO, IT-Projektmanagement", "Betrieb von SAP S/4HANA."): self.assertFalse(self.hit("old_system", t), t)

    def test_software_that_is_built_new_and_a_data_platform(self):
        for k, t in (("rebuild", "Du gestaltest die Modernisierung unserer IT-Landschaft."), ("rebuild", "You will rebuild our payments platform."), ("data", "Aufbau einer neuen Datenplattform in der Cloud."), ("data", "You are building our new data platform.")): self.assertTrue(self.hit(k, t), t)
        for k, t in (("rebuild", "You create documents from scratch."), ("data", "You work with our data warehouse.")): self.assertFalse(self.hit(k, t), t)
        ad = readers.item("1", "Software Engineer", "You will rebuild our payments platform.", "https://x.example/1", "2026-12-20"); self.assertEqual([f["signal"] for f in searcher.jobs([ad], DAY)], ["Rebuilding the software"])

    def test_heads_of_engineering_data_and_ai(self):
        for t, want in (("Tarnhelm names Ida Moe chief product and technology officer", "New technology chief"), ("Tarnhelm holt CIO Ida Moe in den Vorstand", "New technology chief"), ("Tarnhelm appoints Ida Moe as Head of Engineering", "New engineering leader"), ("Tarnhelm appoints new head of data operations", "New data leader"), ("Ida Moe wird Chief AI Officer bei Tarnhelm", "New AI leader")): self.assertEqual(searcher.news(t, "")[0][0], want, t)
        for t in ("Ida Moe ny utvecklingschef i Hammarby", "Tarnhelm Buses appoints Engineering Director"): self.assertEqual(searcher.news(t, ""), [], t)

    def test_working_beside_suppliers_is_not_steering_them(self):
        for t in ("Du arbeitest eng mit Fachbereichen und externen Dienstleistern zusammen.", "Du trivs med att samarbeta med utvecklare och externa leverantörer."): self.assertFalse(self.hit("outside", t), t)
        for t in ("Koordination externer Dienstleister und Planung der Releases.", "Externe Dienstleister und Lieferanten steuern.", "Koordination interner und externer Entwickler.", "You work with external development partners."): self.assertTrue(self.hit("outside", t), t)


class Names(unittest.TestCase):
    def test_the_end_of_a_longer_name(self): t = "Rent the Tarnhelm appoints a CTO"; self.assertTrue(matcher.vague(t, t.index("Tarnhelm"), "Tarnhelm"))

    def test_a_product_in_the_headline_is_not_the_company_that_moves(self):
        d = db(); self.addCleanup(d.close); d.execute("insert into accounts(id, name, country, sector) values ('S1', 'SAP', 'Germany', 'Enterprise Software')"); d.commit(); m = matcher.Matcher(d, DAY)
        f = {"company": "", "company_country": "", "address": "https://paper.example/feed", "source_country": "Germany", "account_id": None, "title": "Tarnhelm zieht SAP in die Cloud", "body": "", "signal": "Move to the cloud", "proof": "", "link": "", "reader": "rss", "kind": "News"}
        self.assertEqual(m.companies(f), ([], "needs reader")); hits, _ = m.companies({**f, "title": "SAP buys a startup", "signal": "Takeover planned"}); self.assertEqual(hits[0][0]["id"], "S1")
