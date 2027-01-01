"""The official lists of purchases: what is read in each country, when a purchase is over, and two purchases of one buyer. All buyers are invented."""
import datetime as dt
import io
import json
import types
import unittest
import zipfile

import requests

from agents import matcher, readers, searcher, store
from engine import company, outreach

from .test_agents import DAY, db

SOON = (dt.date.today() + dt.timedelta(days=30)).isoformat()


class Web:
    """answer(url, k) gives the page, or an error to raise."""
    def __init__(self, answer, no=""): self.answer, self.no, self.asked = answer, no, []
    def allowed(self, url): return not (self.no and self.no in url)
    def get(self, url, **k):
        self.asked.append(url); x = self.answer(url, k)
        if isinstance(x, Exception): raise x
        return x if isinstance(x, bytes) else json.dumps(x).encode(), None


def release(i="1", tag="tender", code="72000000", title="New case system", end=SOON, **k):
    return {"ocid": f"ocds-{i}", "id": f"{i}-x", "date": "2026-12-28T10:00:00Z", "tag": [tag], "buyer": {"name": "Eastfield Council"}, "parties": [{"roles": ["buyer"], "contactPoint": {"url": "https://https://eastfield.example"}}],
            "tender": {"title": title, "description": "A system for cases.", "classification": {"id": code}, "value": {"amount": 250000.0, "currency": "GBP"}, **({"tenderPeriod": {"endDate": end}} if end else {}), **k}}


def finds(reader, web, address="x", country="Poland"):
    s = {"id": "t", "reader": reader, "address": address, "country": country, "kind": "Tenders", "account_id": None}
    return [(f["company"], f["signal"], f["title"]) for f in searcher.look(s, readers.READERS[reader](web, s), {}, DAY)[0]]


class Lists(unittest.TestCase):
    def test_eu_tenders_are_read_to_the_last_page(self):
        note = lambda n: {"publication-number": f"{n}-2026", "notice-title": {"eng": f"Poland – IT services: software development – System {n}"}, "buyer-name": {"pol": ["Gmina Testowa"]}, "notice-type": "cn-standard", "deadline-receipt-tender-date-lot": [SOON]}
        web = Web(lambda u, k: {"notices": [note(n) for n in range(130)][(k["json"]["page"] - 1) * 100:k["json"]["page"] * 100]})
        self.assertEqual(len(finds("ted", web, "POL")), 130); self.assertEqual(len(web.asked), 2)

    def test_another_country_asks_only_for_the_work_that_counts(self):
        said = []; web = Web(lambda u, k: said.append(k["json"]["query"]) or {"notices": []}); finds("ted", web, "FRA:72"); finds("ted", web, "POL")
        self.assertIn("IN (72000000) AND buyer-country = FRA", said[0]); self.assertIn("IN (72000000 48000000) AND buyer-country = POL", said[1])

    def test_smaller_purchases_in_england(self):
        pages = {"": {"releases": [release(), release("2", code="45000000"), release("3", "award")], "links": {"next": "https://next.example/2"}}, "2": {"releases": [release("4", "planning", title="Market talk about a portal")]}}
        web = Web(lambda u, k: pages["2" if "next" in u else ""])
        self.assertEqual(finds("contracts_finder", web), [("Eastfield Council", "Open tender", "New case system"), ("Eastfield Council", "Purchase in planning", "Market talk about a portal")])
        body = readers.contracts_finder(web, {})[0]["body"]; self.assertEqual(body, f"Closing date: {SOON}. Value: 250,000 GBP. Buyer website: https://eastfield.example . A system for cases.")

    def test_a_plan_and_the_purchase_that_follows_are_two_items(self):
        a, b = (readers._ocds(release("7", tag), "l", "United Kingdom")["item"] for tag in ("planning", "tender")); self.assertEqual((a, b), ("ocds-7|plan", "ocds-7"))

    def test_the_german_file_of_each_day_gets_its_closing_dates(self):
        def pack(**files):
            f = io.BytesIO()
            with zipfile.ZipFile(f, "w") as z: [z.writestr(n.replace("_", "."), t) for n, t in files.items()]
            return f.getvalue()
        xml = lambda *p: "".join(f"<cac:{t}><cbc:EndDate>{d}+01:00</cbc:EndDate></cac:{t}>" for t, d in p)
        ocds = pack(a_json=json.dumps({"releases": [release("1", end="", title="Neues Fachverfahren")]}), b_json=json.dumps({"releases": [release("2", end="", title="Neues Portal")]}), c_json=json.dumps({"releases": [release("3", end="", title="Neue App")]}))
        dates = pack(a_xml=xml(("TenderSubmissionDeadlinePeriod", "2027-02-01")), b_xml=xml(("TenderSubmissionDeadlinePeriod", "2027-03-01"), ("ParticipationRequestReceptionPeriod", "2027-01-20")), c_xml="<x/>")
        gone = requests.HTTPError(response=types.SimpleNamespace(status_code=404)); today = dt.date.today()
        web = Web(lambda u, k: gone if str(today - dt.timedelta(days=2)) in u else ocds if "ocds" in u else dates)          # a day without a file stops nothing
        self.assertEqual([i["body"][:25] for i in readers.vergabe(web, {})], ["Closing date: 2027-02-01.", "Closing date: 2027-01-20.", "Value: 250,000 GBP. Buyer"]); self.assertFalse([u for u in web.asked if f"pubDay={today}" in u])

    def test_polish_purchases_count_by_what_they_are_mainly_about(self):
        note = lambda n, code, title: {"bzpNumber": n, "objectId": n, "orderObject": title, "cpvCode": code, "publicationDate": "2026-12-28T10:00:00Z", "submittingOffersDate": f"{SOON}T10:00:00Z", "organizationName": "Gmina Testowa",
                                       "htmlBody": "<p>1.5.10.) Adres strony internetowej zamawiającego: www.testowa.example 1.6.) Rodzaj zamawiającego: Zamawiający publiczny - jednostka sektora finansów publicznych</p><p>4.2.2.) Krótki opis przedmiotu zamówienia Budowa portalu dla mieszkańców. 4.2.6.) Główny kod CPV: 72</p>"}
        web = Web(lambda u, k: [note("a", "72000000-5 (Usługi)", "Budowa portalu"), note("b", "60172000-4 (Wynajem autobusów),72000000-5", "Wynajem autobusów"), note("c", "48000000-8", "Dostawa licencji i subskrypcji")])
        self.assertEqual(finds("bzp", web), [("Gmina Testowa", "Open tender", "Budowa portalu")])
        self.assertEqual(readers.bzp(web, {})[0]["body"], f"Closing date: {SOON}. Buyer: public body. Buyer website: https://www.testowa.example . Budowa portalu dla mieszkańców.")

    def test_swiss_purchases_are_opened_for_their_closing_date(self):
        one = lambda i, kind: {"id": i, "publicationId": "p", "pubType": kind, "title": {"de": None, "fr": f"Application {i}"}, "publicationDate": "2026-12-28", "procOfficeName": {"de": "Stadt Testlingen"}}
        def answer(u, k):
            if "project-search" in u: return {"projects": [one("3", "tender")], "pagination": {"itemsPerPage": 2, "lastItem": "z"}} if "lastItem" in u else {"projects": [one("1", "tender"), one("2", "request_for_information")], "pagination": {"itemsPerPage": 2, "lastItem": "y"}}
            return ValueError("broken") if "/project/3/" in u else {"dates": {"offerDeadline": f"{SOON}T00:00:00+01:00"}, "project-info": {"procOfficeAddress": {"url": {"de": "https://www.simap.ch"}}}, "procurement": {"orderDescription": {"fr": "<p>Une application.</p>"}}}
        web = Web(answer); self.assertEqual([x[1:] for x in finds("simap", web)], [("Open tender", "Application 1"), ("Purchase in planning", "Application 2"), ("Open tender", "Application 3")])
        self.assertEqual(readers.simap(web, {})[0]["body"], f"Closing date: {SOON}. Une application.")                   # the website of the service is not the one of the buyer

    def test_every_list_follows_robots_and_stands_on_the_source_list(self):
        for r in ("contracts_finder", "vergabe", "bzp", "simap"):
            web = Web(lambda u, k: {}, no="https"); self.assertRaises(readers.Refused, readers.READERS[r], web, {"address": "x"}); self.assertEqual(web.asked, [])
        rows = json.loads((store.ROOT / "config" / "sources.json").read_text())["sources"]; self.assertEqual({r[2] for r in rows if r[5] == "Tenders"} - {"rss", "page"}, readers.TENDER_READERS)
        self.assertEqual({r[3].split(":")[0] for r in rows if r[2] == "ted"}, set(readers.TED))

    def test_licences_and_hardware_are_no_work_for_us(self):
        for t in ("Zakup licencji bezpieczeństwa", "Odnowienie subskrypcji oprogramowania", "Dostawa serwerów", "Dostawa komputerów"): self.assertTrue(searcher.NOT_TENDER.search(t), t)
        for t in ("Budowa portalu dla mieszkańców", "Wdrożenie platformy e-learningowej", "Softwareentwicklung mit .NET", "Development of a server application"): self.assertFalse(searcher.NOT_TENDER.search(t), t)


class Afterwards(unittest.TestCase):
    def test_a_purchase_is_over_after_its_closing_date(self):
        d = db(); self.addCleanup(d.close); today = dt.date.today(); put = lambda end, kind="Open tender": d.execute("insert into signals(account_id, signal, title, body, published, source_id, how, sure, fits) values ('A1', ?, 'x', ?, ?, 'news', 'Named by the source', 'certain', 'yes')", (kind, f"Closing date: {end}. A system." if end else "A system.", today.isoformat()))
        put(today - dt.timedelta(days=1)); put(today); put(""); put(today - dt.timedelta(days=1), "Looks for contractors")
        self.assertEqual([s["use"] for s in company.load(d, "A1")["signals"]["A1"]], ["Closed", "Yes", "Yes", "Yes"]); self.assertIn("Closed", outreach.DEAD)

    def test_two_purchases_of_one_buyer_are_two_signals_and_one_in_two_lists_is_one(self):
        d = db(); self.addCleanup(d.close)
        for n, t in enumerate(("New system for the library cards", "A portal for building permits", "Eastfield: A portal for building permits (lot 1)")): d.execute("insert into finds(source_id, item, title, link, published, company, company_country, signal) values ('news', ?, ?, ?, '2026-12-28', 'Eastfield Council', 'United Kingdom', 'Open tender')", (str(n), t, f"https://t.example/{n}"))
        n = matcher.Matcher(d, DAY).run(); self.assertEqual((n["signals saved"], n["second proof added"], n["new companies"]), (2, 1, 1))


if __name__ == "__main__":
    unittest.main()
