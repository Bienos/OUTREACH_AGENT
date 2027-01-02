"""News pages without a feed: the day of an article, the right letters, and the list for search engines when the page shows only its menu. All websites are invented."""
import datetime as dt
import types
import unittest

from agents import articles, readers, searcher, watcher

from .test_agents import DAY

B = "https://www.northmoor.example"


class Web:
    def __init__(self, pages, encoding="utf8"): self.pages, self.asked, self.encoding = pages, [], encoding
    def allowed(self, url): return True
    def get(self, url, **k):
        self.asked.append(url)
        if url not in self.pages: raise ValueError("404")
        x = self.pages[url]
        return x if isinstance(x, bytes) else x.encode(), types.SimpleNamespace(encoding=self.encoding, url=url, headers={})


class Days(unittest.TestCase):
    def test_a_day_in_words(self):
        for text, want in {"News 22 December 2026 We grow": ("2026-12-22", "News We grow"), "August 13, 2026 Half Year": ("2026-08-13", "Half Year"), "18.12.2026 – Neue App": ("2026-12-18", "Neue App"), "31. Dezember 2026 | Neue Plattform": ("2026-12-31", "Neue Plattform"), "13/10/2026 We buy": ("2026-10-13", "We buy"),
                           "22 décembre 2026 Nous": ("2026-12-22", "Nous"), "5 maja 2026 Nowy": ("2026-05-05", "Nowy"), "12. joulukuuta 2026 Uusi": ("2026-12-12", "Uusi"), "Den 3. januar 2027 åbner vi": ("2027-01-03", "Den åbner vi"), "3 de diciembre de 2026 Nueva": ("2026-12-03", "Nueva")}.items(): self.assertEqual(readers.day_in_words(text), want, text)

    def test_what_nobody_knows_stays_open(self):
        for text in ("10/12/2026 We grow", "99.12.2026 We grow", "December 2026 We grow", "Version 1.12.2026.4", "We grow 30 percent in 2026"): self.assertEqual(readers.day_in_words(text), ("", text))


class Pages(unittest.TestCase):
    def page(self, html, **k): return readers.page(Web({B + "/news": html}, **k), {"address": B + "/news"})

    def test_the_day_stands_on_the_link_or_in_its_box(self):
        got = self.page('<li><a href="/about/our-history">Our history and the people behind it</a></li><a href="/news/a">22 December 2026 Northmoor appoints a new Chief Technology Officer</a>'
                        '<article><time datetime="2026-12-20T08:00">20 Dec</time><a href="/news/b"><h3>Northmoor moves its core banking system</h3><p>The bank takes two years for it.</p></a></article><li><span>19.12.2026</span><a href="/news/c">Northmoor opens a new office in Leeds</a></li>')
        self.assertEqual([(i["title"], i["published"]) for i in got], [("Our history and the people behind it", ""), ("Northmoor appoints a new Chief Technology Officer", "2026-12-22"), ("Northmoor moves its core banking system", "2026-12-20"), ("Northmoor opens a new office in Leeds", "2026-12-19")])
        self.assertIn("two years", got[2]["body"])

    def test_two_days_in_one_box_say_nothing(self):
        self.assertEqual([i["published"] for i in self.page('<li>19.12.2026 and 20.12.2026 <a href="/news/c">Northmoor opens a new office in Leeds</a></li>')], [""])

    def test_an_article_with_a_day_counts_on_the_first_visit(self):
        items = self.page('<a href="/news/a">22 December 2026 Northmoor appoints new Chief Technology Officer</a><a href="/news/old">3 March 2024 Northmoor appoints new Chief Technology Officer</a>')
        self.assertEqual([(f["signal"], f["published"]) for f in searcher.look({"reader": "page", "account_id": "", "kind": "Company news"}, items, {}, DAY)[0]], [("New technology chief", "2026-12-22")])

    def test_an_article_from_before_counts_when_its_day_is_known_now(self):
        items = self.page('<a href="/news/a">22 December 2026 Northmoor appoints new Chief Technology Officer</a>'); finds, new = searcher.look({"reader": "page", "account_id": "", "kind": "Company news"}, items, {B + "/news/a": "2026-12-23"}, DAY)
        self.assertEqual(([f["signal"] for f in finds], new), (["New technology chief"], [])); items[0]["published"] = ""
        self.assertEqual(searcher.look({"reader": "page", "account_id": "", "kind": "Company news"}, items, {B + "/news/a": "2026-12-23"}, DAY)[0], [])

    def test_letters_are_right_when_the_server_does_not_say_which(self):
        for sent in ("utf8", "latin1"):
            raw = f'<meta charset="{sent}"><a href="/n">Northmoor führt für die Filialen ein neues Kassensystem ein</a>'.encode(sent)
            self.assertEqual(self.page(raw, encoding="ISO-8859-1")[0]["title"], "Northmoor führt für die Filialen ein neues Kassensystem ein")
        self.assertEqual(readers.letters("für".encode("latin1") + b'<meta charset="no-such-name">', types.SimpleNamespace(encoding="ISO-8859-1"))[:3], "für")


class Lists(unittest.TestCase):
    MENU = '<a href="/solutions">All the solutions that we have for you</a>'

    def test_a_page_with_only_a_menu_uses_the_list_for_search_engines(self):
        day = dt.date.today() - dt.timedelta(days=3); u = B + "/news/northmoor-moves-to-a-new-platform"
        pages = {B + "/news": self.MENU, B + "/sitemap.xml": f"<urlset><url><loc>{u}</loc><lastmod>{day}</lastmod></url></urlset>", u: f'<h1>Northmoor moves to a new platform</h1><time datetime="{day}">x</time>'}
        read = lambda kind, **s: searcher.READERS["page"](Web(pages), {"address": B + "/news", "kind": kind, **s})
        self.assertEqual([(i["title"][:14], i["published"]) for i in read("Company news", have={})], [("Northmoor move", str(day)), ("All the soluti", "")])
        self.assertEqual(len(read("Customers of other software houses", have={})), 1); self.assertEqual(len(read("Company news")), 1)            # the websites of other software houses only advertise

    def test_a_news_site_says_title_and_day_in_its_list(self):
        u, day = B + "/story/1", "2026-12-28"
        web = Web({B + "/sitemap.xml": f"<urlset><url><loc>{u}</loc><news:news><news:publication_date>{day}T07:00:00Z</news:publication_date><news:title><![CDATA[Northmoor buys Quillfeather]]></news:title></news:news></url><url><loc>{u}0</loc><news:news><news:publication_date>2026-01-01</news:publication_date><news:title>Old</news:title></news:news></url></urlset>"})
        self.assertEqual([(i["title"], i["published"], i["link"]) for i in articles.read(web, B + "/news", {}, DAY, searcher.CFG["articles"])], [("Northmoor buys Quillfeather", day, u)]); self.assertNotIn(u, web.asked)

    def test_the_list_of_news_wins_over_one_article(self):
        links = ["/blog/2026/we-grow-again", "/en/news", "/about/press/archive"]; page = "".join(f'<a href="{x}">News</a>' for x in links)
        found = watcher.look(Web({"https://www.eastfield.example/": page}), {"id": "N1", "name": "Eastfield Pay", "website": "eastfield.example", "country": "Sweden"})[1]
        self.assertEqual([p["address"] for p in found if p["kind"] == "News page"], ["https://www.eastfield.example/en/news"])


if __name__ == "__main__":
    unittest.main()
