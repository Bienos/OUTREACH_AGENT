"""Large companies from public registers (agents/registers.py). All companies are invented."""
import datetime as dt
import json
import types
import unittest

from agents import firms, readers, registers

from .test_agents import db

DAY = dt.date(2027, 1, 2)
HEAD = "EmployerName,EmployerId,SicCodes,CompanyLinkToGPGInfo,ResponsiblePerson,EmployerSize,CurrentName\n"


def line(name, size="1,000 to 4,999", codes="47110", site="", i="7"): return f'"{name}",{i},"{codes}",{site},Vera Quist (Head of People),"{size}","{name}"\n'


def unit(name, n=1500, code="47.110", kind="2100", **more): return {"navn": name, "antallAnsatte": n, "naeringskode1": {"kode": code, "beskrivelse": "Handel"}, "institusjonellSektorkode": {"kode": kind}, "organisasjonsnummer": "9", "konkurs": False, "underAvvikling": False, **more}


class Web:
    def __init__(self, uk="", no=()): self.uk, self.no, self.asked = HEAD + uk, list(no), []
    def allowed(self, url): return True
    def heard(self, url): return True
    def get(self, url, **k):
        self.asked.append(url)
        if "gender" in url and isinstance(self.uk, Exception): raise self.uk
        return (self.uk if "gender" in url else json.dumps({"_embedded": {"enheter": self.no}})).encode(), types.SimpleNamespace(url=url)


class Registers(unittest.TestCase):
    def setUp(self): self.d = db(); self.addCleanup(self.d.close)
    def go(self, **k): self.web = Web(**k); return registers.run(self.d, self.web, DAY)
    def new(self): return [tuple(r) for r in self.d.execute("select name, country, sector, people, website from accounts where origin = 'found in a public register' order by id")]

    def test_a_large_company_that_we_miss_comes_in(self):
        n = self.go(uk=line("FARROW & VALE STORES (UK) LIMITED", "5,000 to 19,999", "47110,\n70100", "https://www.farrowvale.example/report"), no=[unit("TARNHELM BUSS AS", 1439, "49.310", hjemmeside="www.tarnhelm.example")])
        self.assertEqual((n["uk added"], n["norway added"]), (1, 1)); self.assertEqual(self.new(), [("Farrow & Vale Stores", "United Kingdom", "Retail & Consumer", 5000, "farrowvale.example"), ("Tarnhelm Buss", "Norway", "Transport & Logistics", 1439, "tarnhelm.example")])
        words = self.d.execute("select words from facts where field = 'people' order by account_id").fetchone()[0]; self.assertIn("5,000 to 19,999", words)
        self.assertNotIn("Quist", json.dumps([tuple(r) for r in self.d.execute("select * from facts")]))                     # the register names a person, and we never keep that
        self.assertIn("/2025", self.web.asked[0]); self.assertEqual(registers.run(self.d, Web(), DAY), {"registers": "nothing due"})

    def test_who_does_not_fit_stays_out(self):
        self.go(uk="".join(line(*x) for x in (("TARN COUNCIL",), ("QUILL RECRUITMENT LIMITED",), ("OSTWERK HOLDINGS LIMITED", "20,000 or more", "64209,70100"), ("SMALL SHOP LIMITED", "250 to 499"), ("LITTLE BANK PLC", "1,000 to 4,999", "64191"), ("TARN FARMS LIMITED", "1,000 to 4,999", "1250"))), no=[unit("TARN KOMMUNE", kind="6500"), unit("KONKURS AS", konkurs=True)]); self.assertEqual(self.new(), [])

    def test_nobody_comes_in_twice(self):
        self.d.execute("insert into accounts(id, name, country, sector, people, website) values ('A9', 'Farrow Group', 'United Kingdom', 'Retail & Consumer', 9000, 'farrow.example')")
        self.go(uk=line("FARROW STORES LIMITED") + line("NORTHMOOR BANK PLC", "5,000 to 19,999", "64191") + line("DIFFERENT NAME LIMITED", site="https://different.farrow.example") + line("TARNHELM FOODS LIMITED", "5,000 to 19,999", "10110") + line("TARNHELM FOODS (SOUTH) LIMITED", codes="10110"))
        self.assertEqual([r[0] for r in self.new()], ["Tarnhelm Foods"])                                      # the report of Different Name stands on the website of Farrow, so it is a part of Farrow

    def test_a_store_of_files_is_nobodys_website(self):
        self.go(uk=line("TARNHELM FOODS LIMITED", "5,000 to 19,999", "10110", "https://tarn.s3.eu-west-2.amazonaws.com/a.pdf") + line("QUILL PAPER LIMITED", codes="17120", site="https://quill.s3.eu-west-2.amazonaws.com/b.pdf") + line("OSTWERK STEEL LIMITED", codes="24100", site="https://media.ostwerk.co.uk/c.pdf"))
        self.assertEqual([(r[0], r[4]) for r in self.new()], [("Tarnhelm Foods", ""), ("Quill Paper", ""), ("Ostwerk Steel", "ostwerk.co.uk")])

    def test_too_many_at_once_is_a_mistake(self):
        n = self.go(uk="".join(line(f"{chr(97 + i // 26)}{chr(97 + i % 26)}rn WORKS{i}".upper() + " LIMITED") for i in range(registers.CFG["most"] + 1))); self.assertNotIn("uk added", n); self.assertEqual(self.new(), [])

    def test_a_register_that_says_no_does_not_stop_the_other(self):
        self.web = Web(no=[unit("TARNHELM BUSS AS")]); self.web.uk = readers.Refused("answered 403"); n = registers.run(self.d, self.web, DAY); self.assertEqual((n["uk did not work"], n["norway added"]), (1, 1))

    def test_an_empty_database_waits(self):
        self.d.execute("delete from people"); self.d.execute("delete from signals"); self.d.execute("delete from accounts"); n = self.go(uk=line("TARNHELM FOODS LIMITED", codes="10110")); self.assertEqual((n, self.web.asked), ({"registers": "wait for the first companies"}, []))

    def test_names_are_written_as_people_write_them(self):
        for raw, want in {"MARSTON AND VALE PUBLIC LIMITED COMPANY": "Marston and Vale", "JCB SALES LIMITED": "JCB Sales", "L.ROWE & COMPANY (RETAIL) LIMITED": "L.Rowe & Company", "FJORD1 AS": "Fjord1", "Tarnhelm plc": "Tarnhelm", "KITCH'N AS": "Kitch'n", "TARN A/S": "Tarn", "GRID UK LIMITED": "Grid UK", "B.F.T. LIMITED": "B.F.T."}.items(): self.assertEqual(registers.tidy(raw), want)

    def test_lemlist_is_asked_for_their_websites(self):
        self.go(uk=line("TARNHELM FOODS LIMITED", "5,000 to 19,999", "10110") + line("FARROW STORES LIMITED", site="https://farrow.example")); self.assertEqual([w["name"] for w in firms.line(self.d, dt.datetime(2027, 1, 2))], ["Tarnhelm Foods"])
        self.d.execute("insert into accounts(id, name, origin) values ('A50', 'Quill', 'found by the Searcher')"); self.d.execute("insert into signals(account_id, signal, title) values ('A50', 'Several open jobs', '3 technology jobs')")
        self.assertEqual([w["name"] for w in firms.line(self.d, dt.datetime(2027, 1, 2))], ["Quill", "Tarnhelm Foods"])                                      # who has a signal comes first


if __name__ == "__main__":
    unittest.main()
