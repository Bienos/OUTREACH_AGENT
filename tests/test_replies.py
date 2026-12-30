import datetime as dt
import json
import unittest
from unittest import mock

import requests

from agents import desk, lemlist, replier
from engine import dashboard, letter

from .test_agents import DAY
from .test_messages import Conversation, Fake, mail, said

NOW = dt.datetime.combine(DAY, dt.time(12))
SIGN = '<div style="font-family:Menlo;font-size:13px"><b>Pat Example</b><br><a href="https://example.com">Book a meeting</a></div>'
TEXT = "Hi Anna,\n\nWe take one part & agree the scope first.\n\nBest,"


class Inbox(Fake):
    """lemlist's inbox. It counts what goes out."""
    def __init__(self, thread, error=None):
        super().__init__(**{"inbox/ctc_1": {"data": thread}}); self.out, self.error = [], error
    def reply(self, body):
        self.out.append(body)
        if self.error: raise self.error


class Replies(Conversation):
    def setUp(self):
        super().setUp(); self.first = mail("a1", "emailsReplied", "What exactly do you offer to banks?"); self.go([self.first])

    def send(self, api=None, text=TEXT, now=NOW, **k):
        self.api = api or Inbox([self.first]); return replier.send(self.d, {"id": "a1", "text": text, **k}, self.api, now)

    def out(self): r = self.d.execute("select state from outbox").fetchone(); return r and r[0]

    def test_a_reply_goes_to_the_same_thread_from_the_same_mailbox_and_only_once(self):
        self.assertEqual(self.send(), {"sent": "Anna Reed"})
        self.assertEqual(self.api.out, [{"sendUserId": "usr_1", "sendUserEmail": "pat@mail.example", "sendUserMailboxId": "usm_1", "contactId": "ctc_1", "replyToActivityId": "a1", "message": "Hi Anna,<br><br>We take one part &amp; agree the scope first.<br><br>Best,<br>Pat"}])
        self.assertEqual((self.reply()["state"], self.reply()["note"], self.out()), ("done", "Answered from here", "sent"))
        self.d.execute("update replies set state = 'open'"); self.assertIn("sent already", self.send(now=NOW + dt.timedelta(days=1))["wrong"]); self.assertEqual(self.api.out, [])

    def test_our_copy_makes_room_for_the_one_of_lemlist(self):
        self.send(); see = lambda: [m[0] for m in self.d.execute("select id from mails order by at")]; self.assertEqual(see(), ["a1", "here:a1"])
        self.go([self.first]); self.assertEqual(see(), ["a1", "here:a1"])
        self.go([self.first, mail("u1", "emailsSent", "Hi Anna,", f"{DAY}T11:59:00.000Z")]); self.assertEqual(see(), ["a1", "u1"])

    def test_the_signature_keeps_its_look_and_loses_what_could_run(self):
        desk.act(self.d, {"do": "signature", "html": SIGN + "<script>x()</script>"}, DAY); self.send(signed="1"); self.assertTrue(self.api.out[0]["message"].endswith(f"Best,<br><br>{SIGN}"))
        for bad in ('<a href="javascript:x()" onclick="x()">a</a>', '<p style="background:url(https://x)">a</p>', '<svg onload="x()"></svg><b>a</b>', '<img src="http://x/a.png">a', "<iframe src='https://x'>z</iframe>a"):
            clean = letter.signature(bad); self.assertIn("a", clean)
            for w in ("script", "onclick", "url(", "onload", "svg", "<img", "iframe"): self.assertNotIn(w, clean)
        self.assertEqual(letter.signature('<img src="https://ci3.googleusercontent.com/m/x#https://codest.example/l.png" alt="L">'), '<img src="https://codest.example/l.png" alt="L">'); self.assertEqual(letter.signature("<div><br></div>"), "")

    def test_nothing_goes_out_when_something_is_open(self):
        for text, why in (("", "empty"), ("Hi, [day] at [time] works?", "Fill in [day], [time]"), ("We work for MUFG.", "never be named"), ("Hi {first}", "Curly")): self.assertIn(why, self.send(text=text)["wrong"]); self.assertEqual(self.api.out, [])
        self.assertIn("signature", self.send(signed="1")["wrong"])
        self.assertIn("off", replier.send(self.d, {"id": "a1", "text": TEXT}, None, NOW, {})["wrong"])
        with mock.patch.dict(letter.CFG, sends_per_day=0): self.assertIn("limit", self.send()["wrong"])
        self.assertIsNone(self.out()); self.assertEqual(self.reply()["state"], "open")

    def test_someone_who_said_stop_gets_nothing(self):
        self.d.execute("insert into blocks(kind, value) values ('email', 'c1@northmoor.example')"); self.assertIn("asked us to stop", self.send()["wrong"]); self.assertEqual(self.api.out, [])

    def test_a_newer_message_stops_it(self):
        late = "2026-12-28T10:00:00.000Z"
        self.assertIn("wrote again", self.send(Inbox([self.first, mail("a2", "emailsReplied", "One more thing", late)]))["wrong"])
        self.assertIn("after this answer", self.send(Inbox([self.first, mail("u1", "emailsSent", "Hi", late)]))["wrong"])
        self.assertIn("which mailbox", self.send(Inbox([{**self.first, "sendUserMailboxId": ""}]))["wrong"]); self.assertIsNone(self.out())

    def test_a_no_can_be_tried_again_and_silence_only_later(self):
        self.assertIn("Alias not found", self.send(Inbox([self.first], ValueError("lemlist said no (400): Alias not found")))["wrong"]); self.assertEqual((self.out(), self.reply()["state"]), ("failed", "open"))
        self.assertIn("No clear answer", self.send(Inbox([self.first], lemlist.Unsure("ReadTimeout")))["wrong"]); self.assertEqual(self.out(), "unsure")
        self.assertIn("on its way", self.send(now=NOW + dt.timedelta(minutes=2))["wrong"]); self.assertEqual(self.api.out, [])
        self.assertIn("sent", self.send(now=NOW + dt.timedelta(minutes=11))); self.assertEqual(len(self.api.out), 1)

    def test_the_door_sends_one_email_and_never_tries_twice(self):
        door, seen = replier.Door("https://x.example/"), []
        door.s.request = lambda how, url, **k: seen.append((how, url, k["allow_redirects"])) or mock.Mock(status_code=200); door.reply({}); self.assertEqual(seen, [("POST", "https://x.example/inbox/email", False)])
        for answer, wrong in ((mock.Mock(status_code=502), lemlist.Unsure), (mock.Mock(status_code=400, text="no"), ValueError)):
            door.s.request = lambda *a, **k: answer
            with self.assertRaises(wrong): door.reply({})
        door.s.request = mock.Mock(side_effect=requests.Timeout())
        with self.assertRaises(lemlist.Unsure): door.reply({})
        self.assertEqual(door.s.request.call_count, 1)

    def test_the_ai_gets_the_wish_the_tone_and_the_conversation_and_sends_nothing(self):
        got = []
        def ask(content, key): got.append(content); return "Hi Anna,\n\nWe did this for 40 banks.\n\nBest,", {"input_tokens": 1000, "output_tokens": 100}
        a = replier.draft(self.d, {"id": "a1", "wish": "Offer two times", "tone": "short"}, DAY, ask, "key")
        for w in ("Offer two times", "Two or three sentences", "What exactly do you offer to banks?", "core banking"): self.assertIn(w, got[0])
        self.assertNotIn("northmoor.example", got[0]); self.assertEqual(a["look"], ["Not in the conversation: 40"]); self.assertIsNone(self.out())
        self.d.execute("update drafts set at = ?", (f"{DAY} 10:00:00",)); u = next(x for x in dashboard.ai_use(self.d, DAY)["agents"] if x["id"] == "replier"); self.assertEqual((u["done"], u["in"]), (1, 1000))
        with mock.patch.dict(letter.CFG, drafts_per_day=1): self.assertIn("limit", replier.draft(self.d, {"id": "a1"}, DAY, ask, "key")["wrong"])
        self.assertIn("did not answer", replier.draft(self.d, {"id": "a1"}, DAY, mock.Mock(side_effect=requests.Timeout()), "key")["wrong"])
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}): self.assertIn("not connected", replier.draft(self.d, {"id": "a1"}, DAY, ask)["wrong"])

    def test_a_missing_name_comes_from_the_contact(self):
        self.d.execute("delete from replies"); api = Fake(emailsReplied=[said("a1", "Hi,", leadFirstName="", leadLastName="", contactId="ctc_1")], **{"inbox/ctc_1": {"data": [self.first]}, "contacts/ctc_1": {"fullName": "Bo Lind Vale", "fields": {}}}); lemlist.run(self.d, DAY, api, {})
        self.assertEqual((self.reply()["first"], self.reply()["last"]), ("Bo", "Lind Vale"))

    def test_only_who_is_inside_may_send(self):
        import serve
        got = []; site = serve.Site("a long password", lambda: {}, reply=lambda f: got.append(f) or ({"sent": "Bo"}, None)); import http.client, http.server, threading
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve.make(site)); threading.Thread(target=s.serve_forever, daemon=True).start(); self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        def ask(**h): c = http.client.HTTPConnection("127.0.0.1", s.server_port, timeout=5); c.request("POST", "/reply", "do=send&id=a1", h); r = c.getresponse(); out = r.status, r.read().decode(); c.close(); return out
        self.assertEqual(ask()[0], 401); self.assertEqual(ask(Cookie=f"ticket={site.ticket()}", Origin="https://other.example")[0], 400); self.assertEqual(got, [])
        self.assertEqual(ask(Cookie=f"ticket={site.ticket()}"), (200, '{"sent": "Bo"}')); self.assertEqual(got[0]["id"], "a1")


for name in [n for n in dir(Conversation) if n.startswith("test_")]:      # these run in test_messages
    setattr(Replies, name, None)
del Conversation

if __name__ == "__main__":
    unittest.main()
