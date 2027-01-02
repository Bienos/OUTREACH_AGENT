"""More career pages that can be read: rented job systems with an open list, adverts that only the words on the link give away, and words in more languages. All companies are invented."""
import datetime as dt
import json
import unittest

from agents import careers, searcher, watcher

from .test_agents import DAY, db
from .test_careers import FakeWeb, advert, near
from . import test_watcher

B = "https://www.northmoor.example"


class Rented(unittest.TestCase):
    def read(self, reader, pages, **s): return searcher.READERS[reader](FakeWeb(pages), {"address": "northmoor", "country": "United Kingdom", **s})

    def test_pinpoint(self):
        job = {"id": "7", "title": "Java Developer", "employment_type": "fixed_term_contract", "description": "<p>We replace our legacy platform.</p>", "key_responsibilities": "<p>You build.</p>", "url": "https://northmoor.pinpointhq.com/en/postings/7", "location": {"name": "Leeds, UK"}}
        i = self.read("pinpoint", {"https://northmoor.pinpointhq.com/postings.json": json.dumps({"data": [job]})})[0]
        self.assertEqual((i["title"], i["place"], i["published"]), ("Java Developer (contract)", "Leeds, UK", "")); self.assertEqual({f["signal"] for f in searcher.jobs([i], DAY)}, {"Replacing an old system", "Looks for contractors"})

    def test_bamboohr_opens_each_advert_that_matters_once(self):
        u = "https://northmoor.bamboohr.com/careers"
        pages = {f"{u}/list": json.dumps({"result": [{"id": "1", "jobOpeningName": "Data Engineer", "employmentStatusLabel": "Full-Time", "location": {"city": "Leeds"}}, {"id": "2", "jobOpeningName": "Cook", "employmentStatusLabel": "", "location": {"city": "Leeds"}}]}),
                 f"{u}/1/detail": json.dumps({"result": {"jobOpening": {"description": "<p>You work with data.</p>", "datePosted": "2026-09-11"}}})}
        web = FakeWeb(pages); first = searcher.READERS["bamboohr"](web, {"address": "northmoor", "country": "", "have": {}})
        self.assertEqual([(i["title"], i["published"]) for i in first], [("Data Engineer", "2026-09-11"), ("Cook", "")]); self.assertEqual(len([x for x in web.asked if "detail" in x]), 1)
        web = FakeWeb(pages); again = searcher.READERS["bamboohr"](web, {"address": "northmoor", "country": "", "have": {i["item"]: i for i in first if i["body"]}})
        self.assertEqual((again, [x for x in web.asked if "detail" in x]), (first, []))

    def test_dvinci(self):
        job = {"id": 5, "position": "Softwareentwickler (m/w/d)", "introduction": "", "tasks": "<p>Du baust.</p>", "profile": None, "jobPublicationURL": "https://northmoor.dvinci-hr.com/de/jobs/5", "jobOpening": {"createdDate": "2026-10-01T10:00:00Z", "locations": [{"name": "Bonn", "address": {"city": "Bonn"}}]}}
        i = self.read("dvinci", {"https://northmoor.dvinci-hr.com/jobPublication/list.json": json.dumps([job])})[0]
        self.assertEqual((i["title"], i["published"], near(i["place"])), ("Softwareentwickler (m/w/d)", "2026-10-01", True))

    def test_a_link_to_them_is_understood(self):
        for u, want in {"https://northmoor.pinpointhq.com/en/postings/1": "pinpoint", "https://northmoor.bamboohr.com/careers": "bamboohr", "https://northmoor-karriere.dvinci-hr.com/de/jobs": "dvinci"}.items(): self.assertEqual(careers.known_system(careers.leads_to(f'<a href="{u}">Jobs</a>', B))[0], want)


class Links(unittest.TestCase):
    def read(self, pages, site=B + "/careers"): return careers.read(FakeWeb(pages), site, searcher.is_tech, near)[0]

    def test_the_words_on_the_link_say_that_it_is_an_advert(self):
        far, own = "https://northmoor.applytojob.com/apply/x1", B + "/de/entwickler-bonn"
        page = f'<a href="{far}">Cloud Architect</a><a href="{own}">Java Developer (m/w/d)</a><a href="{B}/loesungen/supply-chain-software">Supply Chain Software</a><a href="https://www.quillfeather.example/x">Java Developer</a>'
        pages = {B + "/careers": page, far: advert("Cloud Architect"), own: advert("Java Developer (m/w/d)"), B + "/loesungen/supply-chain-software": advert("Software"), "https://www.quillfeather.example/x": advert("Java Developer")}
        self.assertEqual({i["title"] for i in self.read(pages)}, {"Cloud Architect", "Java Developer (m/w/d)"})

    def test_an_old_address_of_a_job_system_does_not_end_the_visit(self):
        u = B + "/careers/jobs/1"
        self.assertEqual([i["title"] for i in self.read({B + "/careers": f'<script src="https://northmoor.jobs.personio.de/?language=en"></script><a href="{u}">Java Developer</a>', u: advert("Java Developer")})], ["Java Developer"])

    def test_one_german_advert_and_a_short_name(self):
        u = "https://jobs.zq.example/stelle/it-berater-gn"
        self.assertTrue(careers.JOB.search("/stelle/it-berater-gn")); self.assertFalse(careers.JOB.search("/herstelle/x"))
        self.assertEqual(careers.deeper('<a href="https://jobs.zq.example/">Alle Jobs</a><a href="https://www.zqother.example/jobs">Jobs</a>', "https://www.zq.example/karriere"), ["https://jobs.zq.example/"]); self.assertEqual(careers.links(f'<a href="{u}">x</a>', "https://jobs.zq.example/"), [u])


class Languages(unittest.TestCase):
    def test_job_pages_in_more_languages(self):
        for words, path in (("Nous rejoindre", "/fr/nous-rejoindre"), ("Recrutement", "/recrutement"), ("Werken bij ons", "/werken-bij"), ("Vacatures", "/vacatures"), ("Trabaja con nosotros", "/trabaja-con-nosotros"), ("Lavora con noi", "/lavora-con-noi"), ("Carrières", "/groupe/carrieres")):
            _, kinds = test_watcher.Looking.kinds(self, {"https://www.eastfield.example/": f'<a href="{path}">{words}</a>'}); self.assertEqual(kinds.get("Job page", [""])[0], "https://www.eastfield.example" + path, words)
        self.assertNotIn("Job page", test_watcher.Looking.kinds(self, {"https://www.eastfield.example/": '<a href="/service/vraag-stellen">Vraag stellen</a>'})[1])

    def test_job_titles_and_reasons(self):
        for t in ("Développeur Java (H/F)", "Ingénieur logiciel senior", "Softwareontwikkelaar", "Desarrollador backend", "Sviluppatore Java", "Chef de projet informatique"): self.assertTrue(searcher.is_tech(t), t)
        for t in ("Ingénieur commercial", "Directeur d'agence", "Chef de projet marketing"): self.assertFalse(searcher.is_tech(t), t)
        for key, t in (("old_system", "Vous participez à la refonte du système d'information historique."), ("old_system", "Je vervangt ons legacy platform."), ("outside", "Vous pilotez les prestataires externes."), ("outside", "Gestión de proveedores externos.")): self.assertTrue(searcher.in_body(searcher.J[key], t), t)

    def test_companies_seen_with_the_old_words_are_looked_at_once_more(self):
        d = db(); self.addCleanup(d.close); today = dt.date.today()
        for i, land in (("A71", "France"), ("A72", "Germany")):
            d.execute("insert into accounts(id, name, country, sector, people, website) values (?,?,?,'Banking',6000,?)", (i, "Tarn " + i, land, i.lower() + ".example")); d.execute("insert into watched(account_id, state, at) values (?, 'read', ?)", (i, str(today - dt.timedelta(days=1))))
        line = lambda: [a["id"] for a in watcher.pick(d, today) if a["id"] in ("A71", "A72")]
        self.assertEqual(line(), ["A71"]); d.execute("update watched set at = ?", (str(today + dt.timedelta(days=1)),)); self.assertEqual(line(), [])


if __name__ == "__main__":
    unittest.main()
