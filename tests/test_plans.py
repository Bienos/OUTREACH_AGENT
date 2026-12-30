"""The editor on Campaign boxes: what it accepts, what it keeps the same, and what it says about lemlist."""
import datetime as dt
import json
from unittest import mock

from agents import desk, lemlist
from engine import dashboard, message, plans

from . import test_messages
from .test_agents import DAY
from .test_messages import Base, Fake

BOTH = plans.read(plans.STANDARD["both"])
REAL = {"seq_1": {"_id": "seq_1", "steps": [{"type": "email", "delay": d, "message": "Hi {{firstName}},<br>{{sigBody%d}}{{unsubscribeUrl}}" % n} for n, d in enumerate((3, 4, 7), 1)]}}


class Rules(Base):
    def save(self, steps, way="both", box="modernise", **k): return desk.act(self.d, {"do": "plan", "box": box, "way": way, "steps": json.dumps(steps), "from": "/sequences", **k}, DAY)
    def plan(self, box="modernise"): return plans.of(plans.saved(self.d), box)
    def days(self, way, box="modernise"): return [plans.day(w) for w, f, _ in self.plan(box)[way] if plans.kind(f) == "sigBody"]

    def test_the_standard_steps_pass_their_own_rules_and_are_what_lemlist_has(self):
        for way, steps in plans.STANDARD.items():
            self.assertEqual(plans.check(way, [list(x) for x in plans.read(steps)]), (plans.read(steps), "")); self.assertEqual(plans.write(plans.read(steps)), steps)
        self.assertEqual((plans.waits(plans.STANDARD), plans.in_lemlist(REAL), plans.against(plans.STANDARD, plans.in_lemlist(REAL))), ([3, 4, 7], [3, 4, 7], []))
        self.assertEqual({k for k in plans.KINDS if k != "sigBody"} - set(message.CFG["names"]), set())

    def test_a_like_between_two_emails(self):
        steps = [list(x) for x in BOTH]; steps.insert(7, ["liLike", 10]); self.assertEqual(self.save(steps), ("", "/sequences"))
        self.assertEqual([f for _, f, _ in self.plan()["both"]][5:9], ["sigBody2", "liMessage2", "liLike", "sigBody3"]); self.assertEqual(self.plan("capacity"), plans.STANDARD)       # only this campaign

    def test_emails_get_the_same_waits_in_both_ways(self):
        self.save([["sigBody", 1], ["sigBody", 4], ["sigBody", 9]], "email")
        self.assertEqual((self.days("email"), self.days("both"), plans.waits(self.plan())), ([1, 4, 9], [4, 7, 12], [3, 3, 5]))
        self.assertEqual([f for _, f, _ in self.plan()["both"]], ["liFollow", "liLike", "liInvite", "sigBody1", "liMessage", "sigBody2", "liMessage2", "sigBody3"]); self.assertEqual(self.plan()["linkedin"], plans.STANDARD["linkedin"])
        self.save([["sigBody", 1], ["liInvite", 2], ["liMessage", 0], ["liMessage2", 0], ["sigBody", 8]]); self.assertEqual((self.days("email"), plans.waits(self.plan())), ([1, 8], [0, 7]))

    def test_what_is_refused(self):
        no = lambda steps, way="both": self.save(steps, way)[0]; ok = [["liInvite", 1], ["liMessage", 0], ["liMessage2", 0], ["sigBody", 2]]
        for steps, way, word in ((ok[:3], "both", "email has to stay"), (ok[3:], "both", "invitation"), ([ok[1], ok[0], *ok[2:]], "both", "after the invitation"), (ok, "email", "no LinkedIn"), (ok, "linkedin", "no emails"), (ok, "fax", "could not be read"), ([*ok, ["sigBody", 2]], "both", "same day"),
                                 ([*ok, ["liLike", 1]], "both", "above it"), ([*ok, ["sigBody", 200]], "both", "too long"), ([*ok, *(["sigBody", n] for n in range(3, 8))], "both", "Too often: Email"), ([["liFollow", 1], ["liFollow", 1], *ok], "both", "Too often: Follow"), ([["x", 1]], "both", "could not be read"), ([["liInvite", "1"]], "both", "could not be read"), ({}, "both", "could not be read"), ([["liInvite", True]], "both", "could not be read")):
            self.assertIn(word, no(steps, way), steps)
        self.assertEqual(desk.act(self.d, {"do": "plan", "box": "nothing", "steps": "[]"}, DAY)[0], "This box does not exist."); self.assertIn("could not", desk.act(self.d, {"do": "plan", "box": "ai", "way": "both", "steps": "{"}, DAY)[0])
        self.assertEqual(plans.saved(self.d), {})

    def test_all_campaigns_and_back_to_the_standard(self):
        short = [["liInvite", 1], ["liMessage", 0], ["liMessage2", 0], ["sigBody", 2]]; self.save([["sigBody", 1]], "email", "ai"); self.save(short, all="1")
        self.assertEqual({len(self.plan(b)["both"]) for b in lemlist.CFG["campaigns"]}, {4}); desk.act(self.d, {"do": "plan", "box": "ai", "standard": "1"}, DAY)
        self.assertEqual((self.plan("ai"), len(self.plan("leader")["both"])), (plans.STANDARD, 4)); desk.act(self.d, {"do": "plan", "box": "ai", "standard": "1", "all": "1"}, DAY); self.assertEqual(self.plan("leader"), plans.STANDARD)

    def test_something_broken_in_the_database_does_not_break_a_page(self):
        for x in ("{", "[]", '{"all": {"both": []}}', '{"all": 3}'):
            self.d.execute("insert into settings(name, value) values ('plans', ?) on conflict (name) do update set value = excluded.value", (x,)); self.assertEqual(self.plan(), plans.STANDARD, x)

    def test_what_has_to_change_in_lemlist(self):
        self.save([["liInvite", 1], ["liMessage", 0], ["liMessage2", 0], ["sigBody", 3], ["sigBody", 9]]); self.assertEqual(plans.against(self.plan(), [2, 4, 6]), ["Email 2: set the wait to 6 days after Email 1. There it is 4 days", "Take out Email 3"])
        self.assertEqual(plans.against(plans.STANDARD, [3, 4]), ["Add Email 3, 7 days after Email 2"])
        for x in (None, [], {"steps": []}, {"a": {"steps": [{"type": "email", "message": "{{other}}"}]}}, {"a": REAL["seq_1"], "b": REAL["seq_1"]}, {"steps": [{"type": "conditional"}]}): self.assertIsNone(plans.in_lemlist(x), x)

    def test_the_page_shows_the_steps_of_the_box_and_what_lemlist_still_has(self):
        see = lambda name="sequences": dashboard.view(name, dashboard.collect(self.d, DAY, {}), {})
        self.assertEqual({c["todo"] for c in see()["campaigns"]}, {None}); self.write(); self.act("approve"); api = Fake()
        real = {"campaigns/cam_1/sequences": {"steps": [{**s, "subject": "{{sigSubject}}"} for s in REAL["seq_1"]["steps"]]}}; get = api.get
        with mock.patch.dict(lemlist.CFG, on=True), mock.patch.object(api, "get", lambda path, **k: real[path] if path in real else get(path, **k)): lemlist.run(self.d, DAY, api, test_messages.Adding.ENV)
        self.save([["sigBody", 1], ["sigBody", 6]], "email"); C = {c["id"]: c for c in see()["campaigns"]}
        self.assertEqual((C["join"]["key"], C["join"]["todo"], C["join"]["plans"]), ("modernise", C["modernise"]["todo"], C["modernise"]["plans"])); self.assertEqual(C["join"]["todo"][0], "Email 2: set the wait to 5 days after Email 1. There it is 4 days")
        self.assertEqual([len(see(p)["plans"]["join"]["email"]) for p in ("messages", "outreach")], [2, 2])

    def test_fewer_planned_emails_are_no_reason_to_refuse_a_campaign(self):
        less = {"steps": [{"message": " ".join("{{" + f + "}}" for f in ("sigSubject", "sigBody1", "sigBody2")) + "{{unsubscribeUrl}}"}]}; self.d.execute("insert into sending(kind, value, at) values ('mailbox', '-', ?)", (DAY.isoformat(),)); api = Fake(); get = api.get
        with mock.patch.object(api, "get", lambda path, **k: less if path.endswith("/sequences") else get(path, **k)):
            self.assertIn("sigBody3", lemlist.not_now(self.d, api, "cam_1", DAY)); self.assertEqual(lemlist.not_now(self.d, api, "cam_1", DAY, 2), "")

    def test_a_campaign_that_sends_more_emails_than_we_write_gets_nobody(self):
        five = {"steps": [{"message": " ".join("{{" + f + "}}" for f in ("sigSubject", *(f"sigBody{n}" for n in range(1, 6)))) + "{{unsubscribeUrl}}"}]}; api = Fake(); get = api.get
        with mock.patch.object(api, "get", lambda path, **k: five if path.endswith("/sequences") else get(path, **k)): self.assertIn("still sends Email 4 and 5, and the plan has 3", lemlist.not_now(self.d, api, "cam_1", DAY))

    def test_steps_saved_before_that_are_not_allowed_any_more_count_as_nothing(self):
        old = [["Day 1", f"sigBody{n}", "lemlist"] for n in range(1, 6)] + [["Any day", "callLine", "call"]]; self.d.execute("insert into settings(name, value) values ('plans', ?)", (json.dumps({"all": {**plans.STANDARD, "email": old}}),)); self.assertEqual(plans.saved(self.d), {})

    def test_companies_that_come_next_are_counted_for_their_box(self):
        C = {c["id"]: c["coming"] for c in dashboard.view("sequences", dashboard.collect(self.d, DAY, {}), {})["campaigns"]}; self.assertEqual((C["modernise"], sum(C.values())), (1, 1))
        self.write(); self.assertEqual(sum(c["coming"] for c in dashboard.view("sequences", dashboard.collect(self.d, DAY, {}), {})["campaigns"]), 0)


del Base
