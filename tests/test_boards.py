"""Job boards with adverts of many employers: EURES, SmartRecruiters and Workable. All employers are invented."""
import json
import types
import unittest

from agents import matcher, readers, searcher, store

from .test_agents import DAY, db

E = {"id": "eures:de", "name": "EURES", "reader": "eures", "address": "https://europa.eu/eures/portal/jv-se/search?loc=de#words", "country": "Germany", "kind": "Job adverts", "account_id": None}


class Web:
    def __init__(self, answer, no=False): self.answer, self.no, self.asked = answer, no, []
    def allowed(self, url): return not self.no
    def heard(self, url): return True
    def get(self, url, **k):
        self.asked.append((url, k)); a = self.answer(url, k)
        if isinstance(a, Exception): raise a
        return (a if isinstance(a, str) else json.dumps(a)).encode(), types.SimpleNamespace(encoding="utf8", url=url)


def eu(i, name="Nordwerk GmbH Standort Bonn", title="Mitarbeiter Systemablösung", text="Ablösung eines Altsystems.", land="DE"): return {"id": str(i), "title": title, "description": text, "creationDate": 1797549644567, "locationMap": {land: ["DEA"]}, "employer": {"name": name, "website": "https://www.nordwerk.example"}}


class Eures(unittest.TestCase):
    def test_every_word_is_asked_for_and_the_employer_is_clean(self):
        web = Web(lambda u, k: {"numberRecords": 1, "jvs": [eu(len(k["json"]["keywords"][0]["keyword"]))]}); got = readers.eures(web, E)
        words = searcher.CFG["boards"]["eures"]["words"]["de"]; self.assertEqual([k["json"]["keywords"][0]["keyword"] for _, k in web.asked], words); self.assertTrue(all(k["json"]["locationCodes"] == ["de"] for _, k in web.asked))
        i = got[0]; self.assertEqual((i["company"], i["country"], i["published"], i["place"]), ("Nordwerk GmbH", "Germany", "2026-12-17", "Germany")); self.assertEqual(readers.PER_SECOND["europa.eu"], 0.1)          # robots.txt: Crawl-delay 10

    def test_a_country_without_words_is_read_page_by_page(self):
        web = Web(lambda u, k: {"numberRecords": 120, "jvs": [eu(k["json"]["page"], land="NO")]}); got = readers.eures(web, {**E, "address": E["address"].replace("loc=de#words", "loc=no")})
        self.assertEqual((len(web.asked), len(got), got[0]["country"]), (3, 3, "Norway"))

    def test_the_board_says_that_it_is_an_it_job(self):
        ads = [eu(n, title=t) for n, t in enumerate(("Vil du bygge fremtidens løsninger?", "Bli med på laget vårt", "Vi søker deg som liker data", "Kundeservice, IT field service technician"))]
        finds = searcher.look(E, readers.eures(Web(lambda u, k: {"numberRecords": 4, "jvs": ads}), E), {}, DAY)[0]
        self.assertEqual({f["signal"] for f in finds}, {"Several open jobs", "Replacing an old system"}); self.assertIn("3 technology jobs", next(f["title"] for f in finds if f["signal"] == "Several open jobs")); self.assertIn("Employer website: nordwerk.example", finds[0]["body"])

    def test_staffing_firms_are_left_out(self):
        for name in ("Brunel GmbH", "Griepenstroh Personalvermittlung GmbH", "Hays Professional Solutions GmbH"): self.assertEqual(searcher.look(E, [{**readers.item("1", "Java Entwickler", "Ablösung eines Altsystems.", "x", "2026-12-20", name, "Germany", "Germany")}], {}, DAY)[0], [], name)

    def test_a_no_counts_and_slow_down_keeps_what_came_before(self):
        with self.assertRaises(readers.Refused): readers.eures(Web(None, no=True), E)
        n = iter([{"numberRecords": 1, "jvs": [eu(1)]}, readers.Refused("answered 429")]); self.assertEqual(len(readers.eures(Web(lambda u, k: next(n)), E)), 1)


class Others(unittest.TestCase):
    def test_smartrecruiters_names_the_employer_and_the_country(self):
        row = lambda i, land, name="Nordwerk": {"id": i, "name": "Software Engineer", "company": {"identifier": "NW", "name": name}, "releasedDate": "2026-12-20T10:00:00Z", "location": {"city": "Leeds", "country": land}, "applyUrl": f"https://jobs.smartrecruiters.com/NW/{i}"}
        s = {"reader": "smartsearch", "address": "https://jobs.smartrecruiters.com/sr-jobs/search", "kind": "Job adverts", "country": "", "account_id": None}
        items = readers.smartsearch(Web(lambda u, k: {"content": [row("1", "gb"), row("2", "us"), row("3", "gb"), row("4", "de")]}), s); self.assertEqual([(i["item"], i["country"]) for i in items], [("1", "United Kingdom"), ("3", "United Kingdom"), ("4", "Germany")])
        finds = searcher.look(s, items, {}, DAY)[0]; self.assertEqual([(f["signal"], f["company"], f["country"]) for f in finds], [("Several open jobs", "Nordwerk", "United Kingdom")])          # one company, also with jobs in two countries

    def test_workable_reads_the_data_inside_the_page(self):
        job = {"id": "a", "title": "Java Developer", "description": "<p>We migrate from our legacy platform to the cloud.</p>", "employmentType": "Full-time", "url": "https://jobs.workable.com/view/a", "created": "2026-12-15T09:00:00Z", "company": {"title": "Nordwerk", "website": "https://nordwerk.example"}, "location": {"city": "Leeds", "countryName": "United Kingdom"}}
        s = {"reader": "workable_jobs", "address": "https://jobs.workable.com/search", "kind": "Job adverts", "country": "", "account_id": None}; web = Web(lambda u, k: '<script>{"x":1,"jobs":[' + json.dumps(job) + '],"y":2}</script>')
        items = readers.workable_jobs(web, s); self.assertEqual([(i["company"], i["site"], i["place"]) for i in items], [("Nordwerk", "https://nordwerk.example", "Leeds, United Kingdom")]); self.assertFalse([u for u, _ in web.asked if "?" in u])          # robots.txt says no to a question mark
        self.assertEqual([f["signal"] for f in searcher.look(s, items, {}, DAY)[0]], ["Replacing an old system"])
        with self.assertRaises(ValueError): readers.workable_jobs(Web(lambda u, k: "<html>"), s)          # a page that changed is a source that failed, and not one without adverts

    def test_workable_brings_no_strangers(self):
        d = db(); self.addCleanup(d.close)
        for i, r in (("w", "workable_jobs"), ("s", "smartsearch")): d.execute("insert into sources(id, name, reader, address, kind) values (?, 'Board', ?, 'https://board.example', 'Job adverts')", (i, r))
        for n, (s, c) in enumerate((("w", "Northmoor Bank plc"), ("w", "Farrow"), ("s", "Farrow"))): d.execute("insert into finds(source_id, item, title, company, company_country, signal, published) values (?, ?, '3 technology jobs', ?, 'United Kingdom', 'Several open jobs', '2026-12-28')", (s, str(n), c))
        d.commit(); matcher.Matcher(d, DAY).run(); self.assertEqual([r[0] for r in d.execute("select state from finds order by id")], ["matched", "dropped", "new company"])

    def test_the_search_of_workable_said_no(self):
        file_ = json.loads((store.ROOT / "config" / "sources.json").read_text()); self.assertNotIn("workable-jobs", [r[0] for r in file_["sources"]]); self.assertIn("workable-jobs", file_["retired"])

    def test_all_of_them_are_boards(self):
        for r in readers.BOARD_READERS: self.assertTrue(searcher.lists({"reader": r, "kind": "Job adverts", "address": ""}), r)


if __name__ == "__main__":
    unittest.main()
