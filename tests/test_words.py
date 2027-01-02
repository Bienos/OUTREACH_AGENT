"""Headlines in French, Dutch, Spanish and Italian, and a CIO who looks after money. All names are invented."""
import json
import unittest

from agents import matcher, searcher, store

from .test_agents import DAY, db

LOOK = lambda t: [s for s, _ in searcher.news(t, "")]


class Words(unittest.TestCase):
    def says(self, want, *titles):
        for t in titles: self.assertIn(want, LOOK(t), t)
    def never(self, signal, *titles):
        for t in titles: self.assertNotIn(signal, LOOK(t), t)

    def test_a_cio_can_be_about_money(self):
        self.never("New technology chief", "Tarnhelm International Funds names Vera Quist CIO", "Otto Brand, new CIO of Quillfeather Asset Management", "Northmoor appoints Lena Falk as Chief Investment Officer and CIO")
        self.says("New technology chief", "Northmoor Bank appoints Vera Quist as CIO", "Tarnhelm names new CTO")

    def test_merger_in_the_present(self): self.says("Takeover done", "Northmoor and Tarnhelm complete merger")

    def test_french_dutch_spanish_and_italian(self):
        self.says("New technology chief", "Vera Quist nommée DSI de Tarnhelm", "Tarnhelm nomme son directeur des systèmes d’information", "Vera Quist, nueva directora de Tecnología de Tarnhelm", "Otto Brand wordt CTO bij Tarnhelm", "Tarnhelm nomina Vera Quist nuovo CIO")
        self.says("Replacing an old system", "Banca Tarnhelm: nuovo core banking dal 2027", "Tarnhelm start overstap naar SAP S/4HANA", "Tarnhelm lance la refonte du système d’information", "Tarnhelm acelera la transición a SAP S/4HANA")
        self.says("Takeover planned", "Banco Tarnhelm compra Quillfeather por 124 millones", "La banque Tarnhelm rachète Quillfeather", "Verzekeraar Tarnhelm neemt Quillfeather over")
        self.never("New technology chief", "Otto Brand nommé directeur technique de l’équipe de football", "L’ex-patronne de la DSI prend la tête d’un musée")


class Known(unittest.TestCase):
    """Wide rules that count only for companies that we know."""
    def test_a_takeover_without_a_word_for_the_sector(self):
        for t in ("Northmoor acquires Quillfeather", "UK government approves Northmoor’s takeover of Quillfeather", "Northmoor förvärvar Quillfeather", "Northmoor’s £5.7bn Quillfeather takeover set for EU antitrust clearance"): self.assertIn("Takeover planned", LOOK(t), t); self.assertTrue(searcher.only_known(t, "", "Takeover planned"), t)
        for t in ("Northmoor acquires 50% stake in offshore wind project", "Vera Quist übernimmt ab Januar den Vertrieb", "Northmoor kauft eigene Aktien zurück"): self.assertNotIn("Takeover planned", LOOK(t), t)
        self.assertFalse(searcher.only_known("Northmoor Bank acquires Quillfeather", "", "Takeover planned"))

    def test_nobody_asks_the_ai_who_a_stranger_is(self):
        d = db(); self.addCleanup(d.close)
        for i, t in enumerate(("Northmoor Bank plc snaps up Quillfeather", "Farrow snaps up Quillfeather")): d.execute("insert into finds(source_id, item, title, link, published, signal) values ('news', ?, ?, ?, '2026-12-28', 'Takeover planned')", (str(i), t, f"https://paper.example/{i}"))
        d.commit(); matcher.Matcher(d, DAY).run(); self.assertEqual([r[0] for r in d.execute("select state from finds order by id")], ["matched", "dropped"])


class Money(unittest.TestCase):
    def test_the_value_beside_the_sum_is_no_reason_to_drop_it(self):
        for t in ("Northmoor bags $500M in new round", "Quill leads £378m Northmoor funding round at $9.4bn valuation", "Northmoor pozyskuje blisko 500 mln dolarów"): self.assertIn("New money from investors", LOOK(t), t)


class Searches(unittest.TestCase):
    def test_each_new_language_has_its_searches(self):
        rows = json.loads((store.ROOT / "config" / "sources.json").read_text())["sources"]; lands = {r[4] for r in rows if r[0].startswith("gw:chief:")}
        self.assertTrue({"France", "Spain", "Netherlands", "Belgium", "Ireland"} <= lands)


if __name__ == "__main__":
    unittest.main()
