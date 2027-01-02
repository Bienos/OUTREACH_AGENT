import datetime as dt
import json
import unittest

from agents import careers, readers, searcher, trial

DAY = dt.date(2026, 12, 29)
near = lambda text: bool(searcher.J["place"].search(text))


class FakeWeb:
    def __init__(self, pages, no=()): self.pages, self.no, self.asked = pages, no, []
    def allowed(self, url): return not any(x in url for x in self.no)
    def get(self, url, **k):
        self.asked.append(url)
        x = self.pages.get(url)
        if x is None: raise ValueError("404")
        if isinstance(x, Exception): raise x
        return x.encode(), None


def advert(title, day="2026-09-01", body="We build payments.", place="London", land="United Kingdom", **more):
    data = {"@type": "JobPosting", "title": title, "description": body, "datePosted": day, "jobLocation": {"@type": "Place", "address": {"addressLocality": place, "addressCountry": land}}, **more}
    return f'<html><script type="application/ld+json">{json.dumps(data)}</script></html>'


def sitemap(*urls): return "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>"


B = "https://careers.northmoor.example"
SITE = {f"{B}/robots.txt": f"User-agent: *\nSitemap: {B}/all.xml", f"{B}/all.xml": f"<sitemapindex><sitemap><loc>{B}/news.xml</loc></sitemap><sitemap><loc>{B}/jobs.xml</loc></sitemap></sitemapindex>", f"{B}/news.xml": sitemap(f"{B}/news/we-won"),
        f"{B}/jobs.xml": sitemap(f"{B}/en/job/london/senior-java-developer/1", f"{B}/de/job/london/senior-java-developer/1", f"{B}/en/job/leeds/data-engineer/2", f"{B}/en/job/leeds/branch-manager/3"),
        f"{B}/en/job/london/senior-java-developer/1": advert("Senior Java Developer"), f"{B}/en/job/leeds/data-engineer/2": advert("Data Engineer", place="Leeds")}


class Careers(unittest.TestCase):
    def read(self, web, site=B, have=None): return careers.read(web, site, searcher.is_tech, near, have)

    def test_list_date_and_place_come_from_the_site(self):
        got, how = self.read(FakeWeb(SITE))
        self.assertEqual([(i["title"], i["published"], i["place"]) for i in got], [("Senior Java Developer", "2026-09-01", "London United Kingdom"), ("Data Engineer", "2026-09-01", "Leeds United Kingdom")])
        self.assertEqual((how["listed"], how["opened"]), (3, 2))                      # two languages are one advert, the branch manager is not opened

    def test_a_known_advert_is_not_opened_again(self):
        got, _ = self.read(FakeWeb(SITE)); web = FakeWeb(SITE)
        again, how = self.read(web, have={i["item"]: i for i in got})
        self.assertEqual((again, how["opened"]), (got, 0))
        self.assertFalse([u for u in web.asked if "/job/" in u])

    def test_robots_are_followed_for_every_page(self):
        web = FakeWeb(SITE, no=["/job/leeds"])
        self.assertEqual([i["title"] for i in self.read(web)[0]], ["Senior Java Developer"])
        self.assertFalse([u for u in web.asked if "leeds" in u])
        with self.assertRaises(readers.Refused): self.read(FakeWeb({}, no=[B]))

    def test_slow_down_stops_the_visit(self):
        with self.assertRaises(readers.Refused): self.read(FakeWeb({**SITE, f"{B}/en/job/london/senior-java-developer/1": readers.Refused("answered 429")}))

    def test_one_server_with_many_employers_gives_only_ours(self):
        w = "https://nm.wd3.myworkdayjobs.com"
        web = FakeWeb({f"{w}/robots.txt": f"Sitemap: {w}/Other/siteMap.xml\nSitemap: {w}/Northmoor/siteMap.xml", f"{w}/Other/siteMap.xml": sitemap(f"{w}/Other/job/Paris/Java-Developer_R9"), f"{w}/Northmoor/siteMap.xml": sitemap(f"{w}/Northmoor/job/London/Java-Developer_R1"), f"{w}/Northmoor/job/London/Java-Developer_R1": advert("Java Developer")})
        self.assertEqual([i["link"] for i in self.read(web, w + "/en-US/Northmoor")[0]], [f"{w}/Northmoor/job/London/Java-Developer_R1"])
        self.assertEqual(readers.one_line("nm.wd3.myworkdayjobs.com"), readers.one_line("other.wd5.myworkdayjobs.com"))

    def test_an_open_feed_is_used_when_there_is_one(self):
        for url, want in {"https://jobs.ashbyhq.com/northmoor": ("ashby", "northmoor"), "https://jobs.eu.lever.co/northmoor/123": ("lever", "eu:northmoor"), "https://northmoor.teamtailor.com/jobs": ("teamtailor", "https://northmoor.teamtailor.com"), "https://job-boards.eu.greenhouse.io/northmoor": ("greenhouse", "northmoor"), B: None}.items():
            self.assertEqual(careers.known_system(url), want, url)

    def test_a_site_without_a_list_is_read_by_its_links(self):
        web = FakeWeb({f"{B}/jobs": '<a href="/jobs/java-developer-7">x</a><a href="/about">y</a>', f"{B}/jobs/java-developer-7": advert("Java Developer")})
        self.assertEqual([i["title"] for i in self.read(web, B + "/jobs")[0]], ["Java Developer"])

    def test_the_list_stands_one_page_further(self):
        home, jobs = "https://www.northmoor.example/careers", "https://jobs.northmoor.example/search"
        pages = {home: f'<a href="/careers/life">Life here</a><a href="https://jobs.quillfeather.example/jobs">Open positions</a><a href="/careers/students/jobs">Student jobs</a><a href="{jobs}">See our open positions</a>',
                 jobs: '<a href="/jobs/77">Java Developer</a>', "https://jobs.northmoor.example/jobs/77": advert("Java Developer")}
        web = FakeWeb(pages); got, how = self.read(web, home)
        self.assertEqual(([i["title"] for i in got], how["way"]), (["Java Developer"], "one page further, links on the job page"))              # the address holds only a number, so the words on the link count
        self.assertFalse([u for u in web.asked if "quillfeather" in u or "students" in u])                                                     # never the jobs of another company
        web = FakeWeb(pages, no=["jobs.northmoor.example"]); self.assertEqual(self.read(web, home)[0], []); self.assertNotIn(jobs, web.asked)     # the page further says no

    def test_the_name_in_an_address(self):
        for u, want in {"https://www.northmoor.com/careers": "northmoor", "https://jobs.northmoor.co.uk": "northmoor", "https://northmoor.example": "northmoor", "https://northmoor.peoplehr.net/JobBoard": "peoplehr"}.items(): self.assertEqual(careers.company_of(u), want)
        self.assertEqual(careers.deeper('<a href="https://northmoor.peoplehr.net/JobBoard">Vacancies</a>', "https://www.northmoor.com/careers"), ["https://northmoor.peoplehr.net/JobBoard"])

    def test_an_advert_without_data_counts_when_it_surely_is_one(self):
        text, u = "<p>You build the payment platform of our bank together with four other developers.</p>" * 5, B + "/jobs/7"
        page = lambda title, more="<a>Apply now</a>": f"<h1>{title}</h1>{text}{more}"
        got = careers.plain_advert(page("Java Developer (m/f/d)"), u, searcher.is_tech)
        self.assertEqual([(i["title"], i["published"], i["place"]) for i in got], [("Java Developer (m/f/d)", "", "")])                         # what the page does not say stays open
        for p, at in ((page("Java Developer", ""), u), (page("Careers for software developers"), u), (page("Software Engineers"), u), (page("Java Developer"), B + "/blog/java-developer"), (page("Branch Manager"), u), ("<h1>Java Developer</h1>Apply", u)):
            self.assertEqual(careers.plain_advert(p, at, searcher.is_tech), [], (p[:60], at))

    def test_oracle_in_europe_is_known(self): self.assertEqual(careers.known_system("https://nm.fa.ocs.oraclecloud.eu/hcmUI/CandidateExperience/en/sites/CX_1001/jobs"), ("oracle", "https://nm.fa.ocs.oraclecloud.eu/hcmUI/CandidateExperience/en/sites/CX_1001"))

    def test_marks_inside_the_page_are_read_too(self):
        page = '<div itemscope itemtype="http://schema.org/JobPosting"><h1><span itemprop="title">Java Developer</span></h1><meta itemprop="datePosted" content="Wed Sep 23 02:00:00 UTC 2026"><span itemprop="jobLocation">London, GB</span><span itemprop="description"><p>We replace our legacy platform.</p></span></div>'
        i = careers.adverts(page, "https://jobs.northmoor.example/job/x/1/")[0]
        self.assertEqual((i["title"], i["published"], i["place"]), ("Java Developer", "2026-09-23", "London, GB")); self.assertIn("legacy platform", i["body"])

    def test_a_job_page_can_lead_to_the_real_system(self):
        rss = "<rss><channel><item><title>Java Developer</title><link>https://x/1</link><guid>1</guid><pubDate>Tue, 01 Sep 2026 09:00:00 GMT</pubDate></item></channel></rss>"
        got, how = self.read(FakeWeb({B + "/jobs": '<link href="/jobs.rss">', B + "/jobs.rss": rss}), B + "/jobs")
        self.assertEqual((got[0]["title"], got[0]["published"], how["way"]), ("Java Developer", "2026-09-01", "feed"))
        self.assertEqual(careers.leads_to('<a href="https://nm.wd3.myworkdayjobs.com/en-US/Jobs/introduceYourself">', B), "https://nm.wd3.myworkdayjobs.com/en-US/Jobs")
        self.assertEqual(careers.leads_to('<script src="https://assets-aws.teamtailor-cdn.com/x.js"></script><a href="https://app.teamtailor.com/companies/1">', B), "")

    def test_a_shared_server_gives_only_the_adverts_under_our_name(self):
        web = FakeWeb({f"{B}/sitemap.xml": sitemap(f"{B}/Other/job/Berlin-Java-Developer/1", f"{B}/Northmoor/job/London-Java-Developer/2"), f"{B}/Northmoor/job/London-Java-Developer/2": advert("Java Developer")})
        self.assertEqual([i["link"] for i in self.read(web, B + "/Northmoor/")[0]], [f"{B}/Northmoor/job/London-Java-Developer/2"])

    def test_a_site_that_said_no_is_not_asked_again_that_day(self):
        db, rows = trial.connect(":memory:"), [{"name": "Northmoor", "jobs": B}]
        trial.run(db, rows, DAY, FakeWeb({}, no=[B])); web = FakeWeb(SITE)
        self.assertEqual((trial.run(db, rows, DAY, web)["said no earlier today"], web.asked), (1, []))

    def test_a_missing_date_stays_empty_and_broken_data_is_skipped(self):
        self.assertEqual(careers.adverts(advert("Java Developer", day=None), "u")[0]["published"], "")
        self.assertEqual(careers.adverts('<script type="application/ld+json">{broken</script>', "u"), [])

    def test_the_same_advert_under_two_addresses_counts_once(self):
        a, b = f"{B}/de-ch/stellenangebote/7-en/java-developer/", f"{B}/pl/oferty-pracy/7-en/java-developer/"
        got, _ = self.read(FakeWeb({f"{B}/sitemap.xml": sitemap(a, b), a: advert("Java Developer"), b: advert("Java Developer")}))
        self.assertEqual(len(got), 1)

    def test_a_list_of_addresses_is_read_as_places(self):
        page = advert("Java Developer", jobLocation={"@type": "Place", "address": [{"addressLocality": "Zürich", "addressCountry": "Switzerland"}, {"addressLocality": "Paris", "addressCountry": "France"}]})
        self.assertEqual(careers.adverts(page, "u")[0]["place"], "Zürich Switzerland Paris France")

    def test_a_contract_is_seen(self):
        self.assertIn("(contract)", careers.adverts(advert("Java Developer", employmentType=["CONTRACTOR"]), "u")[0]["title"])

    def test_the_trial_counts_each_signal_once(self):
        db, rows = trial.connect(":memory:"), [{"name": "Northmoor", "jobs": B}, {"name": "Quillfeather", "jobs": ""}]
        first, second = trial.run(db, rows, DAY, FakeWeb(SITE)), trial.run(db, rows, DAY + dt.timedelta(days=1), FakeWeb(SITE))
        self.assertEqual((first["new signals"], first["no job site known"]), (1, 1))
        self.assertEqual((second.get("new signals", 0), second["signals seen again"], second["pages opened"]), (0, 1, 0))
        self.assertEqual(tuple(db.execute("select company, signal, first_day, last_day from signals").fetchone()), ("Northmoor", "Jobs open for a long time", "2026-12-29", "2026-12-30"))


if __name__ == "__main__":
    unittest.main()
