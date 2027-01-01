"""The career page and the blog of a company that we found are read from then on, also when there is no list or feed that we know. All websites here are invented."""
import json
import unittest

from agents import readers, searcher, watcher

from .test_agents import DAY, db

ADVERT = '<script type="application/ld+json">{"@type": "JobPosting", "title": "%s", "datePosted": "%s", "description": "You work on our platform.", "hiringOrganization": {"name": "Eastfield Pay"}, "jobLocation": {"address": {"addressLocality": "London", "addressCountry": "United Kingdom"}}}</script>'


class Web:
    """A career page with a list for search engines and some adverts."""
    def __init__(self, adverts, closed=False): self.adverts, self.closed, self.asked = adverts, closed, []
    def allowed(self, url): return not self.closed
    def get(self, url, **k):
        self.asked.append(url); body = ""
        if self.closed: raise readers.Refused("answered 403")
        if url.endswith("robots.txt"): body = "Sitemap: https://www.eastfield.example/sitemap.xml"
        elif url.endswith("sitemap.xml"): body = "".join(f"<loc>https://www.eastfield.example/jobs/{k}</loc>" for k in self.adverts)
        elif url.split("/")[-1] in self.adverts: body = ADVERT % self.adverts[url.split("/")[-1]]
        return body.encode(), type("R", (), {"headers": {"Content-Type": "text/html"}, "encoding": "utf8", "url": url})()
    def opened(self): return sorted(u.split("/")[-1] for u in self.asked if "/jobs/" in u)


class Follow(unittest.TestCase):
    def setUp(self):
        self.d = db(); self.addCleanup(self.d.close); self.d.execute("delete from sources"); self.d.execute("update accounts set people = 5000, sector = 'Banking', country = 'United Kingdom', website = 'eastfield.example' where id = 'A1'"); self.d.commit()
    def place(self, kind, address, a="A1"): self.d.execute("insert into places(account_id, kind, address, source_id) values (?,?,?,'')", (a, kind, address)); self.d.commit()
    def sources(self): return {r[0]: (r[1], r[2]) for r in self.d.execute("select id, reader, address from sources")}

    def test_a_career_page_and_a_blog_become_sources_once(self):
        self.place("Job page", "https://www.eastfield.example/careers"); self.place("News page", "https://www.eastfield.example/blog/")
        self.assertEqual(dict(watcher.follow(self.d)), {"career pages to follow": 1, "blogs and news pages to follow": 1}); self.assertEqual(self.sources(), {"jobs:A1": ("careers", "https://www.eastfield.example/careers"), "news:A1": ("page", "https://www.eastfield.example/blog/")})
        self.assertEqual(dict(watcher.follow(self.d)), {}); self.assertEqual({r[0] for r in self.d.execute("select source_id from places")}, {"jobs:A1", "news:A1"})

    def test_the_own_job_system_comes_before_the_page(self):
        self.place("Job page", "https://www.eastfield.example/careers"); self.place("Job system", "https://eastfield.wd3.myworkdayjobs.com/External"); watcher.follow(self.d); self.assertEqual(self.sources()["jobs:A1"][1], "https://eastfield.wd3.myworkdayjobs.com/External")

    def test_what_is_never_followed(self):
        for kind, u in (("Job page", "https://www.linkedin.com/company/eastfield/jobs"), ("News page", "https://www.eastfield.example/newsletter"), ("News page", "https://www.eastfield.example/news/eastfield-opens-a-new-office-in-york-today"), ("Job system", "https://performancemanager5.successfactors.eu/x")): self.place(kind, u)
        self.assertEqual(dict(watcher.follow(self.d)), {})

    def test_a_source_that_was_switched_off_stays_off(self):
        self.d.execute("insert into sources(id, name, reader, address, active) values ('jobs:A1', 'x', 'careers', 'https://old.example', 0)"); self.place("Job page", "https://www.eastfield.example/careers"); watcher.follow(self.d); self.assertEqual(self.sources()["jobs:A1"][1], "https://old.example")


class Reading(unittest.TestCase):
    place, setup = Follow.place, Follow.setUp
    def read(self, web): self.d.execute("update sources set next_at = '1970-01-01'"); self.d.commit(); return searcher.run(self.d, web=web, today=DAY, say=lambda *a, **k: None)
    def setUp(self): self.setup(); self.place("Job page", "https://www.eastfield.example/careers"); watcher.follow(self.d)

    def test_open_jobs_become_a_signal_and_each_advert_is_opened_once(self):
        jobs = {f"senior-java-developer-{i}": (f"Senior Java Developer {i}", "2026-08-01") for i in range(3)}; web = Web(jobs); self.assertEqual(self.read(web)["sources read"], 1); self.assertEqual(web.opened(), sorted(jobs))
        self.assertIn("Jobs open for a long time", {r[0] for r in self.d.execute("select signal from finds where source_id = 'jobs:A1'")})
        again = Web({**jobs, "backend-engineer-9": ("Backend Engineer", "2026-12-27")}); self.read(again); self.assertEqual(again.opened(), ["backend-engineer-9"]); self.assertEqual(self.d.execute("select count(*) from adverts").fetchone()[0], 4)

    def test_an_advert_that_is_gone_is_forgotten(self): self.read(Web({"java-developer-1": ("Java Developer", "2026-12-20"), "java-developer-2": ("Java Developer II", "2026-12-20")})); self.read(Web({"java-developer-2": ("Java Developer II", "2026-12-20")})); self.assertEqual([json.loads(r[0])["title"] for r in self.d.execute("select data from adverts")], ["Java Developer II"])

    def test_a_visit_opens_only_some_and_the_next_one_goes_on(self):
        jobs = {f"java-developer-{i}": (f"Java Developer {i}", "2026-12-20") for i in range(30)}; most = searcher.CFG["career_pages"]; a = Web(jobs); self.read(a); self.assertEqual(len(a.opened()), most); b = Web(jobs); self.read(b); self.assertEqual(len(b.opened()), 30 - most); self.assertFalse(set(a.opened()) & set(b.opened()))

    def test_a_site_that_says_no_is_left_alone(self): self.assertEqual(self.read(Web({}, closed=True))["sources that said no"], 1)


if __name__ == "__main__":
    unittest.main()
