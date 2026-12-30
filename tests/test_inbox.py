import datetime as dt
import hashlib
import http.client
import http.server
import json
import threading
import unittest

import serve
from agents import checker, closer, inbox, matcher
from tests.test_agents import FakeWeb, db
from tools import send_finds

DAY = dt.date(2026, 12, 29)
FIND = {"company": "Northmoor Bank", "country": "United Kingdom", "signal": "Old core system goes", "topic": "1", "happened": "Northmoor replaces its core banking system by 2028.", "words": "We will replace our core banking system by 2028.", "link": "https://paper.example/northmoor", "published": "2026-12-20", "fits": "Yes", "more": "Note: x"}


class Taking(unittest.TestCase):
    def signals(self, d): return [tuple(r) for r in d.execute("select account_id, signal, sure, how from signals")]

    def test_a_find_goes_to_the_right_company_and_is_never_certain(self):
        d = db(); self.assertEqual(inbox.take(d, [FIND], DAY)["new"], 1); matcher.Matcher(d, DAY).run()
        self.assertEqual(self.signals(d), [("A1", "Replacing an old system", "likely", "Found by the AI search")])

    def test_the_same_row_again_is_saved_once(self):
        d = db(); inbox.take(d, [FIND], DAY); matcher.Matcher(d, DAY).run()
        self.assertEqual({k: v for k, v in inbox.take(d, [FIND, FIND], DAY).items() if k != "why"}, {"new": 0, "known": 2, "refused": 0})
        matcher.Matcher(d, DAY).run(); self.assertEqual(len(self.signals(d)), 1)

    def test_a_doubtful_find_and_an_incident_are_not_ready_before_the_proof(self):
        for change in ({"fits": "Check"}, {"fits": ""}, {"topic": "7", "signal": "Online bank is down"}, {"signal": "Cyber incident through a supplier: online bank and app switched off"}, {"topic": "7", "signal": "New platform is late"}):
            d = db(); inbox.take(d, [{**FIND, **change}], DAY); matcher.Matcher(d, DAY).run()
            self.assertEqual(self.signals(d)[0][2:], ("check", inbox.WAIT), change)
            d.execute("insert into people(id, account_id, first, last, title, level, country, email, email_state) values ('P1','A1','Edda','Vale','Chief Technology Officer','C-Level','United Kingdom','edda@northmoor.example','Verified')")
            d.execute("insert into company_checks values ('A1', ?)", (DAY.isoformat(),)); d.commit(); closer.run(d, DAY)
            self.assertNotEqual(d.execute("select state from outreach").fetchone()[0], "Ready", change)
            self.assertEqual(checker.todo(d, DAY, 10), [], change)                    # opening the link clears nothing here

    def test_a_yes_find_is_not_ready_before_it_is_confirmed_and_right_confirms_it(self):
        d = db(); inbox.take(d, [FIND], DAY); matcher.Matcher(d, DAY).run()
        d.execute("insert into people(id, account_id, first, last, title, level, country, email, email_state) values ('P1','A1','Edda','Vale','Chief Technology Officer','C-Level','United Kingdom','edda@northmoor.example','Verified')")
        d.execute("insert into company_checks values ('A1', ?)", (DAY.isoformat(),)); d.commit(); closer.run(d, DAY)
        self.assertEqual(d.execute("select state from outreach").fetchone()[0], "One step missing")
        d.execute("insert into signal_reviews(signal_id, answer) select id, 'right' from signals"); d.commit(); closer.run(d, DAY)
        self.assertEqual(d.execute("select state from outreach").fetchone()[0], "Ready")

    def test_a_row_without_proof_is_refused_and_says_why(self):
        for bad in ({"link": "javascript:alert(1)"}, {"words": ""}, {"happened": ""}, {"published": "2027-05-01"}, {"published": "May"}, {"company": ""}):
            got = inbox.take(db(), [{**FIND, **bad}], DAY); self.assertEqual((got["new"], got["refused"], len(got["why"])), (0, 1, 1), bad)
        with self.assertRaises(ValueError): inbox.take(db(), {"company": "x"}, DAY)
        with self.assertRaises(ValueError): inbox.take(db(), [FIND] * 51, DAY)

    def test_free_words_become_a_name_with_points(self):
        for (signal, topic), want in {("New country: building a new cloud platform", "6"): "New platform planned", ("New country: a bank in Sweden", "6"): "New country or market", ("Fine and order to test IT security", "5"): "Rule with a date", ("Move to the cloud", "0"): "Move to the cloud", ("Cyber incident through a supplier: online bank and app switched off", "7"): "Problems with a system", ("Outage of the app", ""): "Problems with a system"}.items():
            self.assertEqual(inbox.name_of(signal, topic), want)


class Sending(unittest.TestCase):
    def test_columns_are_found_by_their_names(self):
        head = ["Found at", "Company", "Country", "Sector", "People", "Signal", "What happened", "Exact words", "Link", "Published", "Deadline", "Second signal and link", "Why they may buy now", "Person", "Job title", "Fits", "Slot", "Note"]
        row = ["2026-12-29", "Northmoor Bank", "United Kingdom", "Banking", "9,000", "Old system", "It moves.", "We will move.", "https://x.example/1", "2026-12-20", "", "", "Tests", "", "", "Yes", "Region 0 UK, signal 1 old system, sector 0", "N"]
        text = "Some words first " + json.dumps({"range": "A1", "values": [head, row, ["", ""]]})
        got = send_finds.finds(send_finds.rows_of(text))
        self.assertEqual((len(got), got[0]["company"], got[0]["topic"], got[0]["more"]), (1, "Northmoor Bank", "1", "Why they may buy now: Tests | Note: N"))
        grid = {"content": {"sheets": [{"data": [{"rowData": [{"values": [{"formattedValue": x} if x else {} for x in r]} for r in (head, row)] + [{}]}]}]}}
        self.assertEqual(send_finds.finds(send_finds.rows_of(json.dumps(grid))), got)
        with self.assertRaises(SystemExit): send_finds.finds([["Company"], ["x"]])


class Door(unittest.TestCase):
    TOKEN = "a long secret for the tests"

    def open(self, token_hash):
        self.got = []
        site = serve.Site("a long password", lambda: "", lambda *a: "<p></p>", finds=lambda rows: self.got.append(rows) or {"new": len(rows), "known": 0, "refused": 0, "why": []}, finds_token=token_hash)
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve.make(site)); threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        return s.server_port

    def post(self, port, token, body):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5); c.request("POST", "/finds", body, {"x-finds-token": token}); r = c.getresponse(); out = r.status, r.read().decode(); c.close(); return out

    def test_only_the_right_token_opens_it(self):
        port = self.open(hashlib.sha256(self.TOKEN.encode()).hexdigest())
        self.assertEqual([self.post(port, t, "[]")[0] for t in ("", "wrong", self.TOKEN)], [403, 403, 200])
        self.assertEqual(self.post(port, self.TOKEN, "not json")[0], 400); self.assertEqual(self.got, [[]])

    def test_without_a_token_in_the_settings_it_stays_shut(self):
        port = self.open("")
        self.assertEqual([self.post(port, t, "[]")[0] for t in ("", self.TOKEN)], [403, 403]); self.assertEqual(self.got, [])


if __name__ == "__main__":
    unittest.main()
