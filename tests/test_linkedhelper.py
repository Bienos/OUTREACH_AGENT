"""Answers on LinkedIn that Linked Helper brings to the website. All names are invented."""
import copy
import datetime as dt
import hashlib
import http.client
import http.server
import json
import threading
import unittest

import serve
from agents import linkedhelper
from engine import dashboard
from tests.test_agents import db

DAY = dt.date(2026, 12, 30)


def call(number=7, text="Happy to talk, send me some times next week.", at="2026-12-30T09:30:00.000Z", chat=31, company="Northmoor Bank", platform="linkedin", person="bo-lind-vale", **more):
    """One call as Linked Helper makes it, without the hundred fields that nobody reads."""
    said = lambda n, t, when: {"message": {"id": n, "type": "DEFAULT", "subject": None, "text": t}, "sendAt": when, "chat": {"id": chat, "type": "one-to-one", "platform": platform}}
    return {"profileUrl": f"https://www.linkedin.com/in/{person}/", "miniProfile": {"id": 5, "firstName": "Bo", "lastName": "Lind Vale"}, "currentPosition": {"company": company}, "email": {"email": "Bo@private.example", "type": "personal"}, "currentOrganizations": [], "birthday": {"day": 1, "month": 2},
            "messagesInfo": [], "lastSendAndReceivedMessages": {"sent": said(number - 1, "Hey Bo, one question if I may.", "2026-12-29T08:00:00.000Z"), "received": said(number, text, at)}, "campaign_name": "Banks in the north", "my_id": "pat-example",
            "event": {"type": "messageReplied", "message": {"id": number, "text": text, "subject": None, "sendAt": at, "chatId": chat, "sentBy": {"id": 5}}}, **more}


class Taking(unittest.TestCase):
    def setUp(self):
        self.d = db()

    def take(self, *a, **k): return linkedhelper.take(self.d, call(*a, **k), DAY)
    def replies(self, what="*"): return [dict(r) for r in self.d.execute(f"select {what} from replies order by at, id")]

    def test_an_answer_stands_in_conversations_with_both_sides(self):
        self.assertEqual(self.take(), {"new": 1, "company": "known"}); r = self.replies()[0]
        self.assertEqual((r["account_id"], r["first"], r["last"], r["channel"], r["campaign"], r["at"], r["kind"], r["state"]), ("A1", "Bo", "Lind Vale", "LinkedIn", "Banks in the north", "2026-12-30 09:30:00", "meeting", "open"))
        self.assertEqual(self.d.execute("select state from talks where account_id = 'A1'").fetchone()[0], "Talking")
        shown = dashboard.work(self.d, DAY)["replies"][0]
        self.assertEqual([(m["side"], m["way"]) for m in shown["thread"]], [("us", "LinkedIn"), ("them", "LinkedIn")]); self.assertEqual(shown["company"], "Northmoor Bank plc")

    def test_the_same_call_again_changes_nothing(self):
        self.take(); self.assertEqual(self.take(), {"known": 1}); self.assertEqual(len(self.replies()), 1)

    def test_a_private_address_and_the_rest_of_the_profile_are_not_kept(self):
        self.take(); self.assertEqual(self.replies()[0]["email"], "")
        self.take(8, person="ada-example", email={"email": "Ada@northmoor.example", "type": "business"}); self.assertEqual(self.replies()[1]["email"], "ada@northmoor.example")

    def test_sales_navigator_is_named_because_the_inboxes_are_apart(self):
        self.take(platform="salesNavigator"); self.assertEqual(self.replies()[0]["channel"], "Sales Navigator")

    def test_an_unknown_company_is_shown_but_not_guessed(self):
        self.assertEqual(self.take(company="Nobody Knows Ltd"), {"new": 1, "company": "not in the database"}); r = self.replies()[0]
        self.assertEqual((r["account_id"], r["company"], r["state"]), ("", "Nobody Knows Ltd", "open")); self.assertEqual(self.d.execute("select count(*) from talks").fetchone()[0], 0)

    def test_a_stop_blocks_the_person_also_without_a_company(self):
        self.take(text="Please stop writing to me.", company="Nobody Knows Ltd")
        self.assertEqual(tuple(self.d.execute("select kind, value, source from blocks").fetchone()), ("linkedin", "bo-lind-vale", linkedhelper.WHERE))

    def test_only_the_newest_answer_stays_open_also_when_they_come_in_the_wrong_order(self):
        self.take(7); self.take(9, text="Not interested, sorry.", at="2026-12-30T10:00:00.000Z"); self.take(8, text="Tell me more?", at="2026-12-30T09:45:00.000Z")
        self.assertEqual([r["state"] for r in self.replies("state")], ["done", "done", "open"]); self.assertEqual(self.d.execute("select state from talks where account_id = 'A1'").fetchone()[0], "Resting")

    def test_two_accounts_with_the_same_numbers_do_not_mix(self):
        self.take(); self.assertEqual(self.take(my_id="ola-example")["new"], 1); self.assertEqual(len({r["id"] for r in self.replies("id")}), 2)

    def test_other_events_are_left_out_and_half_a_call_is_refused(self):
        other = call(); other["event"]["type"] = "messageSent"; self.assertEqual(linkedhelper.take(self.d, other, DAY), {"left out": "not an answer"})
        for path in (("event", "message", "sendAt"), ("event", "message", "chatId"), ("profileUrl",), ("my_id",)):
            half = copy.deepcopy(call()); at = half
            for k in path[:-1]: at = at[k]
            at[path[-1]] = None
            with self.assertRaises(ValueError, msg=path): linkedhelper.take(self.d, half, DAY)
        self.assertEqual(self.replies(), [])


class Door(unittest.TestCase):
    def setUp(self):
        self.got = []; token = hashlib.sha256(b"a-long-token").hexdigest()
        self.site = serve.Site("a long password", lambda: "secret numbers", lambda *a: "secret numbers", linkedin=lambda x: self.got.append(x) or {"new": 1}, linkedin_token=token)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve.make(self.site)); threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5); c.request(method, path, body); r = c.getresponse(); out = r.status, r.read().decode(); c.close(); return out

    def test_only_the_right_address_brings_something_in_and_it_opens_nothing_else(self):
        for path in ("/linked-helper/wrong", "/linked-helper/", "/linked-helper/a-long-token/more"):
            self.assertEqual(self.ask("POST", path, b"{}")[0], 403)
        self.assertEqual(self.got, [])
        self.assertEqual(self.ask("POST", "/linked-helper/a-long-token", json.dumps({"a": 1}).encode()), (200, '{"new": 1}')); self.assertEqual(self.got, [{"a": 1}])
        self.assertNotIn("secret numbers", self.ask("GET", "/linked-helper/a-long-token")[1])

    def test_without_a_token_in_render_the_door_is_shut(self):
        self.site.linkedin_token = ""; self.assertEqual(self.ask("POST", "/linked-helper/", b"{}")[0], 403)

    def test_nonsense_is_refused(self):
        self.assertEqual(self.ask("POST", "/linked-helper/a-long-token", b"not json")[0], 400)


if __name__ == "__main__":
    unittest.main()
