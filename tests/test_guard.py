import datetime as dt
import json
import pathlib
import re
import types
import unittest
from unittest import mock

from agents import closer, guard
from engine import company

from .test_agents import DAY, db

KEYS = {"PIPEDRIVE_API_TOKEN": "a", "LEMLIST_API_KEY": "b"}


class Fake:
    """Answers like the real services, in pages."""
    def __init__(self, **data): self.data, self.asked = data, []
    def get(self, path, **k):
        self.asked.append((path, k))
        x = self.data.get(path, [])
        if isinstance(x, Exception): raise x
        if path in ("organizations", "deals", "persons"):
            n = int(k.get("cursor") or 0)
            return {"success": True, "data": x[n:n + 1], "additional_data": {"next_cursor": str(n + 1) if n + 1 < len(x) else None}}
        return x[k["offset"]:k["offset"] + k["limit"]] if "offset" in k else x


def org(i, name, **k): return {"id": i, "name": name, "website": None, "won_deals_count": 0, "label_ids": [], "custom_fields": {}, **k}
def deal(**k): return {"org_id": None, "person_id": None, "pipeline_id": 2, "title": "", **k}


class Guarding(unittest.TestCase):
    def setUp(self):
        self.d = db()
        for i, a in (("C1", "A1"), ("C2", "A2")):
            self.d.execute("insert into people(id, account_id, first, last, title, email, linkedin) values (?,?,?,?,?,?,?)", (i, a, "Anna", "Reed", "CTO", f"{i}@people.example".lower(), f"https://www.linkedin.com/in/{i}"))

    def go(self, pipe=None, lem=None, **k):
        p = Fake(**{"organizations": [org(99, "Some other firm")], **(pipe or {})})
        l = Fake(**{"campaigns": [{"_id": "c0", "name": "Old", "status": "ended", "createdAt": "2026-01-01"}], **(lem or {})})
        out = guard.run(self.d, True, DAY, p, l, KEYS, **k)
        return out, {a: {r["kind"]: r["what"] or r["date"] for r in self.d.execute("select * from contacts where account_id = ? order by date", (a,))} for a in ("A1", "A2", "A3")}

    def test_every_company_is_checked_and_most_are_free(self):
        out, b = self.go()
        self.assertEqual((out["companies checked"], b, self.d.execute("select count(*) from company_checks where checked_at = ?", (DAY.isoformat(),)).fetchone()[0]), (3, {"A1": {}, "A2": {}, "A3": {}}, 3))

    def test_pipedrive_says_client_deal_and_worked_before(self):
        _, b = self.go({"organizations": [org(1, "Northmoor Bank"), org(2, "Fjordkraft Pay", custom_fields={guard.CFG["client_field"]: 132}), org(3, "Tide", won_deals_count=2)], "deals": [deal(org_id=1, title="Core")]})
        self.assertEqual((b["A1"], b["A2"]), ({"open deal": "Core"}, {"client": "Fjordkraft Pay"})); self.assertIn("before", b["A3"]["ask first"])

    def test_a_deal_without_a_company_is_found_through_its_person(self):
        _, b = self.go({"deals": [deal(person_id=7)], "persons": [{"id": 7, "org_id": None, "emails": [{"value": "C1@people.example"}]}]})
        self.assertEqual((list(b["A1"]), b["A2"]), (["open deal"], {}))

    def test_lemlist_says_in_a_campaign_answered_or_written_to(self):
        camp = lambda i, s, day="2026-12-01": {"_id": i, "name": i, "status": s, "createdAt": day}
        lead = lambda **k: {"email": "", "state": "emailsSent", **k}
        _, b = self.go(lem={"campaigns": [camp("run", "running"), camp("new", "draft", "2026-12-28"), camp("old", "draft"), camp("end", "ended")],
                            "v2/campaigns/run/export/leads": [lead(email="c1@people.example", state="emailsReplied")], "v2/campaigns/new/export/leads": [lead(linkedinUrl="https://no.linkedin.com/in/c2/")],
                            "v2/campaigns/old/export/leads": [lead(companyName="Tide")], "v2/campaigns/end/export/leads": [lead(companyName="Tide")]})
        self.assertEqual((b["A1"]["campaign"], b["A2"], b["A3"]), ("run", {"campaign": "new"}, {})); self.assertIn("answered", b["A1"]["ask first"])

    def test_the_last_message_counts_for_90_days_over_many_pages(self):
        sent = [{"_id": f"x{n}", "leadCompanyName": "Tide", "createdAt": f"2026-{10 + n % 3}-0{1 + n % 9}T08:00:00Z"} for n in range(250)]
        out, b = self.go(lem={"activities": sent})
        self.assertEqual(b["A3"], {"written": "2026-12-09"}); self.assertGreaterEqual(out["messages sent"], 250)

    def test_who_asked_us_to_stop_is_never_picked_again(self):
        self.go(lem={"v2/unsubscribes/exports/variables": [{"value": "C1@people.example", "source": "lead"}, {"value": "c2@people.example", "source": "bounced"}, {"value": "@tide.example", "source": "api"}]})
        self.assertEqual([(r["kind"], r["value"]) for r in self.d.execute("select * from blocks")], [("email", "c1@people.example")])
        self.assertEqual([r["email"] for r in self.d.execute("select email from people order by id")], ["c1@people.example", ""])
        self.assertFalse(company.everyone([], [dict(r) for r in self.d.execute("select * from people where id = 'C2'")], {"c1@people.example"})[0]["stop"])

    def test_one_service_down_changes_nothing(self):
        self.d.execute("insert into contacts(account_id, kind, what, source) values ('A1', 'client', 'old', ?)", (guard.SOURCE,))
        for k in (dict(pipe={"deals": RuntimeError("deals answered 401")}), dict(lem={"activities": RuntimeError("x")}), dict(pipe={"organizations": []}), dict(lem={"campaigns": []}), dict(lem={"activities": ValueError("secret")})):
            out, b = self.go(**k)
            self.assertIn("failed", out["guard"]); self.assertNotIn("secret", out["guard"]); self.assertEqual(b["A1"], {"client": "old"})
        self.assertTrue(guard.due(self.d, dt.datetime.now(dt.timezone.utc)))

    def test_once_a_day_and_off_without_keys(self):
        self.assertIn("LEMLIST_API_KEY", guard.run(self.d, env={"PIPEDRIVE_API_TOKEN": "a"})["guard"])
        now = dt.datetime.now(dt.timezone.utc)
        self.assertTrue(guard.due(self.d, now)); self.go(); self.assertFalse(guard.due(self.d, now)); self.assertTrue(guard.due(self.d, now + dt.timedelta(hours=21)))

    def test_lemlist_alone_adds_reasons_but_is_not_a_check(self):
        self.d.executemany("insert into contacts(account_id, kind, what, source) values (?, ?, 'x', ?)", [("A1", "client", guard.SOURCE), ("A2", "open deal", guard.FIRST_CHECK), ("A3", "campaign", guard.FIRST_CHECK)])
        self.d.execute("insert into company_checks values ('A1', '2026-12-25')")
        half = lambda leads: guard.run(self.d, True, DAY, None, Fake(campaigns=[{"_id": "run", "name": "Wave 3", "status": "running", "createdAt": "2026-12-01"}], **{"v2/campaigns/run/export/leads": leads, "v2/unsubscribes/exports/variables": [{"value": "c1@people.example", "source": "lead"}]}), {"LEMLIST_API_KEY": "b"})
        see = lambda: {(r[0], r[1], r[2]) for r in self.d.execute("select account_id, kind, what from contacts")}
        old = {("A1", "client", "x"), ("A2", "open deal", "x"), ("A3", "campaign", "x")}
        out = half([{"email": "c2@people.example", "state": "emailsSent"}])
        self.assertEqual((out["lemlist only"], "companies checked" in out, see()), (1, False, old | {("A2", "campaign", "Wave 3")}))
        self.assertEqual([tuple(r) for r in self.d.execute("select * from company_checks")], [("A1", "2026-12-25")])
        self.assertEqual(self.d.execute("select value from blocks").fetchone()[0], "c1@people.example")
        half([]); self.assertEqual(see(), old)                                                       # its own rows follow lemlist
        half([{"email": "c2@people.example", "state": "emailsSent"}]); self.go(); self.assertEqual(see(), set())        # a full check replaces them all

    def test_a_new_pipedrive_key_starts_a_full_check_at_once(self):
        now = dt.datetime.now(dt.timezone.utc)
        guard.run(self.d, True, DAY, None, Fake(campaigns=[{"_id": "c0", "name": "Old", "status": "ended", "createdAt": "2026-01-01"}]), {"LEMLIST_API_KEY": "b"})
        self.assertEqual((guard.due(self.d, now, both=False), guard.due(self.d, now, both=True)), (False, True))
        self.go(); self.assertFalse(guard.due(self.d, now, both=True))

    def test_only_its_own_rows_are_replaced(self):
        self.d.executemany("insert into contacts(account_id, kind, what, source) values ('A1', ?, 'x', ?)", [("client", guard.SOURCE), ("open deal", guard.FIRST_CHECK), ("colleague", "contact_history.csv")])
        self.assertEqual(self.go()[1]["A1"], {"colleague": "x"})

    def test_the_closer_uses_it(self):
        self.d.execute("insert into signals(account_id, signal, title, link, published) values ('A1', 'Replacing an old system', 'x', 'https://a.example/1', '2026-12-20')"); self.d.execute("insert into checks(signal_id, state) select id, 'named' from signals")
        state = lambda: (closer.run(self.d, DAY), self.d.execute("select state from outreach").fetchone()[0])[1]
        self.assertEqual(state(), "One step missing"); self.go(); self.assertEqual(state(), "Ready")

    def test_it_can_only_read(self):
        code = pathlib.Path(guard.__file__).read_text()
        self.assertEqual(re.findall(r'\.request\("(\w+)"', code), ["GET"])
        self.assertNotRegex(code, r"\.(post|put|patch|delete)\(|urlopen|allow_redirects=True")
        api, said = guard.Api("https://x.example/", auth=("", "key")), []
        api.s.request = lambda method, url, **k: said.append((method, k["allow_redirects"])) or types.SimpleNamespace(status_code=302, headers={}, json=dict)
        with mock.patch.object(guard.time, "sleep"), self.assertRaises(RuntimeError): api.get("campaigns")
        self.assertEqual(said, [("GET", False)])

    def test_a_busy_service_is_asked_again(self):
        api, codes = guard.Api("https://x.example/"), [429, 503, 200]
        api.s.request = lambda *a, **k: types.SimpleNamespace(status_code=codes.pop(0), headers={"Retry-After": "1"}, json=lambda: json.loads("[1]"))
        with mock.patch.object(guard.time, "sleep"): self.assertEqual(api.get("campaigns"), [1])


if __name__ == "__main__":
    unittest.main()
