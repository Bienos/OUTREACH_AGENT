"""Job boards write the legal name of an employer, and we know the company under a shorter one. All companies are invented."""
import unittest

from agents import matcher
from engine import join
from engine.match import Accounts, by_site, legal

from .test_agents import DAY, db

OURS = [("B1", "Farrow Gruppe", "Germany", "farrow.example"), ("B2", "Quill", "Germany", ""), ("B3", "Ostwerk", "Germany", "ostwerk.example"), ("B4", "Ostwerk Energie", "Germany", ""), ("B5", "Tarnhelm", "Norway", ""), ("B6", "Salztal", "Austria", ""), ("B7", "Kai", "Germany", ""), ("B8", "Vale One", "Germany", "vale.example"), ("B9", "Vale Two", "Germany", "vale.example")]
ROWS = [{"id": i, "name": n, "country": c, "website": w} for i, n, c, w in OURS]


class LegalNames(unittest.TestCase):
    def test_our_name_at_the_start_of_the_legal_name(self):
        a = Accounts(ROWS); got = lambda n, c="Germany": (legal(n, c, a) or {}).get("id", "")
        for name, want in {"Farrow Maschinenbau und Service GmbH & Co. KG": "B1", "FARROW VVaG": "B1", "Hans Farrow Polstermöbelfabrik GmbH": "B1", "Ostwerk Energie Handel GmbH": "B4", "Ostwerk Netz GmbH": "B3",
                           "Ostwerk Betriebskrankenkasse": "", "Ostwerk Sportverein": "", "Lam Forschung Farrow": "", "Kai Meyer GmbH": "", "Farrowing Ltd": "", "Neue Farrow AG": ""}.items(): self.assertEqual(got(name), want, name)
        self.assertEqual((got("TARNHELM OSLO HOVEDKONTOR", "Norway"), got("TARNHELM OSLO HOVEDKONTOR", "Sweden"), got("TARNHELM OSLO", "")), ("B5", "", ""))

    def test_the_website_of_the_employer(self):
        a = Accounts(ROWS); got = lambda n, s: (by_site(n, s, a) or {}).get("id", "")
        self.assertEqual([got("Dirk Farrow GmbH", "karriere.farrow.example"), got("Something Else GmbH", "farrow.example"), got("Vale Three GmbH", "vale.example"), got("Farrow GmbH", "other.example")], ["B1", "", "", ""])          # another name, or an address that two share, proves nothing

    def test_an_ending_that_many_share_is_no_website(self):
        a = Accounts([{"id": "H1", "name": "Farrow University NHS Foundation Trust", "country": "United Kingdom", "website": "nhs.uk"}, {"id": "H2", "name": "Quill Hospital NHS Trust", "country": "United Kingdom", "website": "quill.nhs.uk"}, {"id": "H3", "name": "Tarn Bank", "country": "United Kingdom", "website": "tarn.example"}])
        got = lambda n, s: (by_site(n, s, a) or {}).get("id", ""); self.assertEqual([got("Ostwerk Hospital NHS Foundation Trust", "ostwerk.nhs.uk"), got("Quill Hospital", "careers.quill.nhs.uk"), got("Vale Bank", "tarn.example")], ["", "H2", ""])

    def test_a_find_goes_to_the_company_that_we_know(self):
        d = db(); self.addCleanup(d.close); d.executemany("insert into accounts(id, name, country, website) values (?,?,?,?)", OURS); d.execute("insert into sources(id, name, reader, address, kind) values ('e', 'Board', 'eures', 'https://board.example', 'Job adverts')"); d.execute("insert into sources(id, name, reader, address, kind) values ('p', 'Paper', 'rss', 'https://paper.example', 'Trade press')")
        for n, (s, c, b) in enumerate((("e", "Dirk Farrow GmbH", "Employer website: farrow.example . Words"), ("e", "Quill Maschinenbau GmbH", ""), ("p", "Quill Maschinenbau GmbH", ""), ("e", "Unheard GmbH", ""))): d.execute("insert into finds(source_id, item, title, body, company, company_country, signal, published) values (?, ?, '3 technology jobs', ?, ?, 'Germany', 'Several open jobs', '2026-12-28')", (s, str(n), b, c))
        d.commit(); matcher.Matcher(d, DAY).run(); rows = [tuple(r) for r in d.execute("select a.name, s.sure from signals s join accounts a on a.id = s.account_id where s.source_id in ('e', 'p') order by s.find_id")]
        self.assertEqual(rows, [("Farrow Gruppe", "certain"), ("Quill", "likely"), ("Quill Maschinenbau GmbH", "certain"), ("Unheard GmbH", "certain")])

    def test_two_entries_with_one_website_become_one(self):
        d = db(); self.addCleanup(d.close); d.execute("insert into accounts(id, name, country, website) values ('B1', 'Farrow', 'Germany', 'farrow.example')"); add = lambda i, n, w: d.execute("insert into accounts(id, name, country, website, origin) values (?, ?, 'Germany', ?, 'found by the Searcher')", (i, n, w))
        add("N90", "Dirk Farrow GmbH", "farrow.example"); add("N91", "Farrow Netz GmbH", "farrownetz.example"); d.commit(); self.assertEqual(join.auto(d), {"companies joined": 1}); self.assertEqual([r[0] for r in d.execute("select id from accounts where id like 'N9%'")], ["N91"])


if __name__ == "__main__":
    unittest.main()
