"""Put into lemlist: the draft there has exactly the steps of the page, nothing else is touched, and people go into it only when it can send."""
import json
from unittest import mock

from agents import desk, guard, lemlist, pusher
from engine import dashboard, linkedin, message, plans

from .test_agents import DAY
from .test_messages import Base, Fake

PLAN = plans.STANDARD


class There(Fake):
    """lemlist with campaigns that can be made. It keeps the steps as lemlist gives them back."""
    def __init__(self, status="draft", channels=("email", "linkedin"), breaks=0, spoil=None, **data):
        super().__init__(status, **data)
        self.seq, self.of, self.made, self.senders, self.channels, self.breaks, self.spoil, self.names = {}, {}, [], [], list(channels), breaks, spoil, []

    def make(self, path, body):
        self.made.append((path, body))
        if self.breaks and len(self.made) > self.breaks: raise RuntimeError("lemlist said no (500): sorry")
        if path == "campaigns":
            i = f"cam_new{len(self.of) + 1}"; self.of[i] = f"seq_{len(self.seq) + 1}"; self.seq[self.of[i]] = {"steps": []}; self.names.append(body["name"]); return {"_id": i, "sequenceId": self.of[i]}
        if path.endswith("/senders"): self.senders.append((path.split("/")[1], body)); return {}
        s = {"_id": f"stp_{len(self.made)}", **{k: v for k, v in body.items() if k not in ("conditionKey", "customField", "customOperator", "customValue", "delayType")}}
        if body["type"] == "conditional":
            sides = [f"seq_{len(self.seq) + n}" for n in (1, 2)]; self.seq.update({x: {"steps": []} for x in sides})
            s["conditions"] = [{"sequenceId": sides[0], "key": body["conditionKey"], **({"selector": json.dumps({"variables." + body["customField"]: body["customValue"]})} if "customField" in body else {"delay": body["delay"]})}, {"sequenceId": sides[1], "fallback": True}]
        self.seq[path.split("/")[1]]["steps"].append(s); return s

    def get(self, path, **k):
        p = path.split("/")
        if len(p) == 3 and p[2] == "senders": return {"data": {"senders": [{"userId": "usr_1", "channels": [{"type": t, "id": t, "alias": "a", "label": "x", "diagnostics": [{"type": "info"}]} for t in self.channels]}]}}
        if p[0] == "campaigns" and p[1:] and p[1] in self.of:
            if self.spoil and p[2:] == ["sequences"]: self.spoil(self)
            return self.seq if p[2:] == ["sequences"] else {"status": self.status}
        return super().get(path, **k)


def told(steps, day=1, side=()):
    """[(day, what, which side)] of a tree, as one person sees it when they accept at once."""
    out = []
    for s in steps:
        if s["type"] == "conditional":
            if s["conditionKey"] == "linkedinInviteAccepted": return out + told(s["yes"], day, (*side, "yes")) + told(s["no"], day + s["delay"], (*side, "no"))
            return out + [told(s["yes"], day), *told(s["no"], day)]
        day += s["delay"]; out.append((day, next((w for w in pusher._words(s) if w.startswith(("sigBody", "li"))), s["type"]), *side))
    return out


class Tree(Base):
    def test_every_step_stands_on_its_day_with_and_without_a_yes(self):
        both, rest = pusher.tree(PLAN)[0]["yes"], pusher.tree(PLAN)[0]["no"][0]
        days = {s: [(d, w) for d, w, *x in told(both) if x in ([], [s])] for s in ("yes", "no")}
        mail = [(3, "sigBody1"), (7, "sigBody2"), (13, "sigBody3"), (19, "sigBody4"), (26, "sigBody5")]
        for s in days: self.assertEqual([x for x in days[s] if x[1].startswith("sigBody")] or None, mail, s)
        self.assertEqual([x for x in days["yes"] if x[1].startswith("liM")], [(9, "liMessage"), (16, "liMessage2")]); self.assertFalse([x for x in days["no"] if x[1].startswith("liM")])
        self.assertEqual([x for x in days["no"] if x[1].startswith("linkedin")], [(1, "linkedinFollow"), (1, "linkedinLikeLastPost"), (4, "linkedinInvite"), (28, "linkedinLikeLastPost")])
        self.assertEqual([d for d, *_ in told(rest["no"])], [1, 5, 11, 17, 24]); self.assertEqual([w for _, w, *_ in told(rest["yes"])][:3], ["linkedinFollow", "linkedinLikeLastPost", "linkedinInvite"])
        self.assertFalse(any(s["type"] == "email" for s in rest["yes"])); self.assertNotIn("sigBody", json.dumps(rest["yes"]))

    def test_only_the_first_email_has_a_subject_and_all_can_be_left(self):
        mails = [s for s in pusher.tree(PLAN)[0]["no"][0]["no"]]; self.assertEqual([s["subject"] for s in mails], ["{{sigSubject}}", "", "", "", ""]); self.assertTrue(all("{{unsubscribeUrl}}" in s["message"] and "{{signature}}" in s["message"] for s in mails))

    def test_nothing_follows_a_fork_and_every_wait_is_a_number_of_days(self):
        short = {"both": plans.write([("liInvite", 1), ("liMessage", 0), ("liMessage2", 0), ("sigBody", 2)]), "email": plans.write([("sigBody", 1)]), "linkedin": plans.write([("liInvite", 1), ("liMessage", 0), ("liMessage2", 0)])}
        def look(steps):
            for n, s in enumerate(steps):
                self.assertTrue(isinstance(s["delay"], int) and s["delay"] >= 0)
                if s["type"] == "conditional": self.assertEqual(n, len(steps) - 1); look(s["yes"]); look(s["no"])
                if s.get("conditionKey") == "linkedinInviteAccepted": self.assertGreaterEqual(s["delay"], 1)                       # 0 days would ask in the second of the invitation
        for p in (PLAN, short): look(pusher.tree(p))

    def test_every_step_of_the_editor_has_its_name_in_lemlist(self):
        self.assertEqual(set(pusher.CFG["types"]) | {"sigBody"}, set(plans.KINDS))

    def test_the_door_makes_campaigns_steps_and_senders_and_nothing_else(self):
        for p in ("campaigns/cam_1/start", "campaigns/cam_1/pause", "campaigns/cam_1", "leads/review/lea_1", "campaigns/cam_1/leads/", "sequences/seq_1/steps/stp_1"):
            with self.assertRaises(ValueError): pusher.Door(guard.LEMLIST).make(p, {})
        self.assertFalse([n for n in dir(pusher.Door) if n in ("launch", "add", "delete", "patch")])


class Push(Base):
    ENV = {"LEMLIST_CAMPAIGNS": "modernise=cam_1", "LEMLIST_API_KEY": "k"}
    def setUp(self):
        super().setUp(); on = mock.patch.dict(lemlist.CFG, on=True); on.start(); self.addCleanup(on.stop)
    def press(self, api=None, box="modernise", plan=None):
        self.api = api or There(); return desk.into(self.d, {"box": box, "plan": plan or pusher.mark(pusher.plan_of(self.d, box))}, DAY, self.api)
    def row(self, box="modernise"): return pusher.last(self.d)[box]
    def run_(self, api):
        with mock.patch.object(pusher, "door", lambda key: api): return lemlist.run(self.d, DAY, api, self.ENV)
    def box(self, i="modernise"): return next(c for c in dashboard.view("sequences", dashboard.collect(self.d, DAY, {}), {})["campaigns"] if c["id"] == i)

    def test_one_press_makes_one_draft_with_exactly_the_steps_of_the_page(self):
        self.assertEqual(self.press(), ""); r = self.row(); self.assertEqual((r["state"], r["live"], r["campaign_id"], r["say"]), ("done", "yes", "cam_new1", ""))
        self.assertEqual(pusher.differs(self.api.seq, "seq_1", pusher.tree(PLAN), {}), ""); self.assertEqual(sum(p.endswith("/steps") for p, _ in self.api.made), pusher.count(pusher.tree(PLAN)))
        self.assertIn("Replaces or builds a system", self.api.names[0]); self.assertIs(self.api.made[0][1]["autoReview"], False); self.assertEqual(sorted(set(json.loads(r["steps"]).values())), [1, 2, 3, 4, 5])

    def test_steps_that_were_changed_in_the_editor_go_in_changed(self):
        steps = [["sigBody", 1], ["liInvite", 2], ["liMessage", 0], ["liMessage2", 0], ["sigBody", 8]]; desk.act(self.d, {"do": "plan", "box": "modernise", "way": "both", "steps": json.dumps(steps)}, DAY)
        self.press(); self.assertEqual({w for s in self.api.seq.values() for x in s["steps"] for w in pusher._words(x) if w.startswith("sigBody")}, {"sigBody1", "sigBody2"}); self.assertTrue(self.box()["push"]["same"])
        desk.act(self.d, {"do": "plan", "box": "modernise", "standard": "1"}, DAY); c = self.box(); self.assertFalse(c["push"]["same"]); self.assertIn("changed since", c["todo"][0])

    def test_a_page_that_is_out_of_date_puts_nothing_in(self):
        self.assertIn("changed since you opened", self.press(plan="{}")); self.assertEqual((self.api.made, pusher.last(self.d)), ([], {})); self.assertIn("does not exist", self.press(box="nothing"))
        with mock.patch.dict(pusher.CFG, on=False): self.assertIn("switched off", self.press())

    def test_two_presses_at_once_make_one_draft(self):
        self.assertEqual(pusher.ask(self.d, "modernise", pusher.mark(PLAN)), ""); self.assertIn("on its way", self.press()); self.assertEqual(self.api.made, [])

    def test_a_draft_that_broke_off_is_named_and_takes_nobody(self):
        self.assertIn("Delete it there", self.press(There(breaks=5))); r = self.row(); self.assertEqual((r["state"], r["live"], pusher.live(self.d)), ("failed", "", {})); self.assertIn("sorry", r["say"])
        self.assertIn("Nothing is in lemlist", self.press(There(breaks=-1))); self.assertEqual(self.press(), ""); self.assertEqual(self.row()["state"], "done")

    def test_a_draft_that_is_not_the_same_does_not_count(self):
        def wait(api): next(s for s in api.seq["seq_2"]["steps"] if s["type"] == "email")["delay"] = 9
        def text(api): next(s for s in api.seq["seq_2"]["steps"] if s["type"] == "email")["message"] = "{{firstName}}"
        def less(api): api.seq["seq_2"]["steps"].pop()
        for spoil, word in ((wait, "waits 9 days"), (text, "another one"), (less, "steps where the plan has")):
            self.assertIn(word, self.press(There(spoil=spoil))); self.assertEqual(self.row()["state"], "failed")

    def test_a_push_that_died_can_be_pressed_again(self):
        pusher.ask(self.d, "modernise", pusher.mark(PLAN)); self.d.execute("update pushed set state = 'busy', asked_at = '2026-01-01 00:00:00'"); self.assertEqual(self.press(), ""); self.assertEqual([r[0] for r in self.d.execute("select state from pushed order by id")], ["failed", "done"])

    def test_without_a_key_on_the_website_the_hourly_run_does_it(self):
        with mock.patch.dict("os.environ", {"LEMLIST_API_KEY": ""}): self.assertEqual(desk.act(self.d, {"do": "into", "box": "ai", "plan": pusher.mark(PLAN)}, DAY), ("", "/sequences"))
        self.assertEqual(self.row("ai")["state"], "asked"); r = self.run_(There()); self.assertEqual((r["put into lemlist"], self.row("ai")["state"], r["ids"]["ai"]), ({"ai": ""}, "done", "cam_new1"))

    def test_the_mailboxes_come_from_the_campaign_before(self):
        self.run_(There()); self.press(); (campaign, body), = self.api.senders; self.assertEqual((campaign, body), ("cam_new1", {"senders": [{"userId": "usr_1", "channels": [{"type": "email", "id": "email", "alias": "a"}]}]}))

    def ends(self, api): return {s["message"].split("Best,<br><br>")[1] for x in api.seq.values() for s in x["steps"] if s["type"] == "email"}
    def before(self, *ends, **k): return There(**k, **{"campaigns/cam_2/sequences": {"seq": {"steps": [{"type": "email", "message": "Hi {{firstName}},<br><br>{{sigBody%d}}<br><br>Best,<br><br>%s" % (n, e)} for n, e in enumerate(ends, 1)]}}})
    def follow(self, api, **ids):
        with mock.patch.object(pusher, "numbers", lambda db: {"ids": ids}): return self.press(api)

    def test_the_signature_comes_from_the_campaign_before(self):
        sign = '<div>Anna Reed</div><div>Reply or <a href="{{unsubscribeUrl}}">unsubscribe here</a>.</div>'
        api = self.before(sign, sign, "{{unsubscribeUrl}}"); self.assertEqual(self.follow(api, modernise="cam_2"), ""); self.assertEqual((self.ends(api), self.row()["state"]), ({sign}, "done"))
        api = self.before(sign); self.assertEqual(self.follow(api, modernise="cam_1", ai="cam_2"), ""); self.assertEqual(self.ends(api), {sign})                       # its own has none, so the one of another campaign

    def test_an_ending_that_not_everybody_can_get_is_not_taken(self):
        for end in ("<div>Anna Reed</div>", "{{unsubscribeUrl}} {{nickname}}", "{{unsubscribeUrl}}{% if x %}a{% endif %}"):
            api = self.before(end); self.assertEqual(self.follow(api, modernise="cam_2"), ""); self.assertEqual(self.ends(api), {pusher.CFG["ending"]}, end)

    def test_no_draft_when_the_signature_cannot_be_read(self):
        api = There(**{"campaigns/cam_2/sequences": RuntimeError("answered 500")}); self.assertIn("Nothing is in lemlist", self.follow(api, modernise="cam_2")); self.assertEqual((api.made, self.row()["state"]), ([], "failed")); self.assertIn("signature", self.row()["say"])

    def test_people_stay_in_the_old_campaign_until_linkedin_is_connected(self):
        api = There(channels=["email"]); self.press(api); self.assertIn("LinkedIn account", self.row()["say"]); self.assertEqual(self.run_(api)["ids"]["modernise"], "cam_1")
        c = self.box(); self.assertEqual((c["push"]["state"], c["push"]["ready"], c["push"]["live"]), ("done", False, False))
        api.channels.append("linkedin"); r = self.run_(api); self.assertEqual((r["ids"]["modernise"], r["ids"]["join"], r["runs"]["modernise"], self.row()["say"]), ("cam_new1", "cam_new1", "draft", "")); self.assertTrue(self.box()["push"]["live"])

    def test_the_old_one_takes_people_while_a_newer_one_waits(self):
        self.press(); self.press(There(channels=["email"])); self.assertEqual((self.row()["live"], self.row()["old"]), ("", "cam_new1"))

    def test_a_box_that_shared_a_campaign_gets_its_own_and_keeps_its_steps(self):
        desk.act(self.d, {"do": "plan", "box": "modernise", "way": "email", "steps": json.dumps([["sigBody", 1], ["sigBody", 6]])}, DAY); self.run_(There()); self.assertEqual(self.box("join")["key"], "modernise")
        self.press(box="join"); c = self.box("join"); self.assertEqual((c["key"], c["shares"], len(c["plans"]["email"])), ("join", "", 2)); self.assertEqual(self.box("rules")["key"], "modernise")
        desk.act(self.d, {"do": "plan", "box": "modernise", "standard": "1"}, DAY); self.assertEqual((len(self.box("join")["plans"]["email"]), len(self.box("rules")["plans"]["email"])), (2, 5))

    def test_a_person_goes_in_with_their_way_and_nobody_does_the_linkedin_steps_by_hand(self):
        api = There("running"); self.press(api); self.write(); self.act("approve"); self.send(); r = self.run_(api); self.assertEqual((r["added"], r["launched"]), (1, 1)); p = api.added[0]
        self.assertEqual((p["signalWay"], p["liMessage"], tuple(self.d.execute("select campaign_id, linkedin from placed").fetchone())), (message.way_of(json.loads(self.m()["given"])), json.loads(self.m()["fields"])["liMessage"], ("cam_new1", 1))); self.assertEqual(linkedin.queue(self.d, DAY), [])

    def test_how_far_linkedin_is_stays_right_after_the_website_slept(self):
        api = There("running"); self.press(api); self.write(); self.act("approve"); self.send(); self.run_(api); d = dashboard.collect(self.d, DAY, {}); d["campaign_people"], d["campaigns"] = [{"lead_id": "lea_1", "campaign_id": "cam_new1", "events": [{"what": "invited", "way": "LinkedIn", "step": 0}], **dict.fromkeys(("sent", "opened", "clicked", "bounced", "stopped"), 0), "last_at": ""}], [{"id": "cam_new1", "name": "New", "status": "running"}]
        see = lambda d: next(p for c in dashboard.sequences(d) for p in c["people"])["linkedin"]; self.assertEqual(see(d), "invited"); dashboard.keep(self.d, d); self.assertEqual(see(dashboard.kept(self.d)), "invited")

    def test_in_the_campaign_from_before_linkedin_stays_by_hand(self):
        self.write(); self.act("approve"); self.send(); self.run_(There("running")); self.assertEqual(tuple(self.d.execute("select campaign_id, linkedin from placed").fetchone()), ("cam_1", 0)); self.assertEqual(len(linkedin.queue(self.d, DAY)), 1)

    def test_who_went_into_the_old_campaign_is_still_launched_there(self):
        self.write(); self.act("approve"); self.send(); api = There("draft"); r = self.run_(api); self.assertEqual((r["added"], api.launched), (1, [])); self.press(api); api.status = "running"
        api.data["campaigns"] = [{"_id": "cam_1", "name": "One", "status": "running"}]; self.assertEqual((self.run_(api)["launched"], api.launched), (1, ["lea_1"]))

    def test_an_email_keeps_its_number_between_linkedin_steps(self):
        api = There("running"); self.press(api); step = next(k for k, n in json.loads(self.row()["steps"]).items() if n == 2)
        api.data["campaigns"] = [{"_id": "cam_new1", "name": "New", "status": "running"}]; api.data["emailsSent"] = [{"_id": "act_1", "campaignId": "cam_new1", "leadId": "lea_1", "sequenceStep": 5, "stepId": step, "createdAt": f"{DAY}T09:00:00Z"}]; api.data["v2/campaigns/cam_new1/export/leads"] = [{"_id": "lea_1", "email": "c1@northmoor.example"}]
        get = api.get; api.get = lambda path, **k: api.data["campaigns"] if path == "campaigns" and not k.get("offset") else get(path, **k); self.run_(api)
        self.assertEqual([e["step"] for r in self.d.execute("select events from campaign_people") for e in json.loads(r[0])], [2])

    def test_send_for_all_ready_campaigns_leaves_the_others(self):
        self.write(); self.act("approve"); go = lambda **k: desk.push(self.d, {"until": "9", **k}, DAY)
        self.assertIn("Nobody is waiting", go(boxes="ai,leader")); self.assertIn("does not exist", go(boxes="ai,nothing")); self.assertEqual(self.m()["note"], lemlist.WAITS); self.assertEqual(go(boxes="ai,modernise", n="1"), ""); self.assertEqual(self.m()["note"], "")

    def test_how_far_lemlist_is_on_linkedin(self):
        see = lambda *w: dashboard.by_lemlist({"events": [{"what": x, "way": "LinkedIn"} for x in w] + [{"what": "sent", "way": ""}]})["linkedin"]
        self.assertEqual([see(), see("invited"), see("invited", "accepted"), see("invited", "sent"), see("sent", "sent")], ["", "invited", "invited", "written", "written2"])


del Base
