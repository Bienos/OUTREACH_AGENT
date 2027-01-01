"""Email, LinkedIn or both for one person, the page Sequences, the file for Linked Helper, and numbers that stay fresh."""
import csv
import datetime as dt
import io
import json
import threading
import time
from unittest import mock

import serve
from agents import closer, desk, lemlist, store
from engine import dashboard, linkedin, message, who

from .test_agents import DAY
from . import test_messages
from .test_messages import GOOD, Base, Fake, said

EMAILS = message.CFG["email_fields"]


class Ways(Base):
    def choose(self, way): return closer.decide(self.d, "A1", "C1", "approve", "", way)
    def lemlist(self, api=None):
        self.api = api or Fake()
        with mock.patch.dict(lemlist.CFG, on=True): return lemlist.run(self.d, DAY, self.api, test_messages.Adding.ENV)
    def rows(self): return list(csv.DictReader(io.StringIO(linkedin.file(self.d))))
    def tab(self): return dashboard.view("messages", dashboard.collect(self.d, DAY, {}), {})["tabs"]

    def test_what_is_possible(self):
        p = {"email": "a@b.example", "email_state": "Verified", "country": "Sweden", "linkedin": "x"}
        self.assertEqual(message.ways(p, "Sweden"), ["both", "email", "linkedin"]); self.assertEqual(message.ways({**p, "linkedin": ""}, "Sweden"), ["email"])
        self.assertEqual(message.ways({**p, "country": "Germany"}, "Germany"), ["linkedin"]); self.assertEqual(message.ways({**p, "country": "Germany", "linkedin": ""}, "Germany"), [])

    def test_email_only(self):
        self.assertTrue(self.choose("email")); self.write({**GOOD, "liMessage": "", "liMessage2": ""}); m = self.m()
        self.assertEqual((m["route"], m["linkedin"], m["state"]), ("email", "left", "draft")); self.assertIn('"way": "email"', self.asked[0][1])
        self.assertEqual(self.act("approve"), ""); self.send(); self.assertEqual(self.lemlist()["added"], 1); self.assertEqual(self.tab()["LinkedIn"], 0)

    def test_linkedin_only_never_goes_to_lemlist(self):
        self.assertTrue(self.choose("linkedin")); self.write({**GOOD, **{f: "" for f in EMAILS}}); self.assertEqual((self.m()["route"], self.m()["state"]), ("linkedin", "draft"))
        self.assertEqual(self.act("approve"), ""); self.lemlist(); self.assertEqual(self.api.added, []); self.assertEqual(self.tab()["LinkedIn"], 1)

    def test_an_email_that_is_not_allowed_cannot_be_chosen(self):
        self.d.execute("update people set country = 'Germany'"); closer.run(self.d, DAY)
        self.assertFalse(self.choose("both")); self.assertFalse(self.choose("email")); self.assertFalse(self.choose("fax")); self.assertTrue(self.choose("linkedin"))

    def test_another_way_takes_the_approval_back(self):
        self.write(); self.act("approve"); self.send(); self.assertEqual(self.act("way", way="linkedin"), ""); m = self.m()
        self.assertEqual((m["state"], m["approved_at"], m["route"]), ("draft", "", "linkedin")); self.lemlist(); self.assertEqual(self.api.added, [])
        self.assertEqual(self.act("way", way="both"), ""); self.assertEqual((self.m()["state"], self.m()["route"]), ("draft", "email"))       # the emails were kept, so nothing is paid for twice

    def test_a_missing_text_is_written_again(self):
        self.choose("email"); self.write({**GOOD, "liMessage": "", "liMessage2": ""}); self.assertEqual(self.act("way", way="both"), ""); self.assertEqual(self.m()["state"], "again")
        self.assertEqual(self.write()["written"], 1); self.assertEqual((self.m()["state"], self.m()["linkedin"]), ("draft", "")); self.assertTrue(self.m()["fields"].count("Thanks for connecting"))

    def test_too_late_when_lemlist_has_the_person(self):
        self.write(); self.act("approve"); self.send(); self.lemlist(); self.assertIn("Too late", self.act("way", way="linkedin")); self.assertFalse(self.choose("linkedin")); self.assertEqual(self.m()["route"], "email")

    def test_linked_helper_gets_a_file_with_the_approved_texts(self):
        self.write(); self.assertEqual(desk.act(self.d, {"do": "helper", "all": "1"}, DAY)[0][:6], "Nobody")                                    # not approved yet
        self.act("approve"); self.send(); self.lemlist(); self.assertEqual(self.rows(), []); self.assertEqual(desk.act(self.d, {"do": "helper", "all": "1"}, DAY)[0], "")
        self.assertEqual([(r["profile_url"], r["cs_message"], r["cs_message2"], r["name"]) for r in self.rows()], [("https://www.linkedin.com/in/c1", GOOD["liMessage"], GOOD["liMessage2"], "Anna Reed")])
        self.assertEqual(self.m()["linkedin"], "helper"); self.assertEqual(desk.act(self.d, {"do": "helper", "all": "1"}, DAY)[0][:6], "Nobody")       # never given twice
        self.lemlist(Fake(emailsReplied=[said("a1", "Hi,")])); self.assertEqual((self.rows(), self.tab()["LinkedIn"]), ([], 0))                # an answer stops LinkedIn too

    def test_someone_who_asked_to_stop_is_not_in_the_file(self):
        self.write(); self.act("approve"); self.send(); self.lemlist(); desk.act(self.d, {"do": "helper", "all": "1"}, DAY)
        self.d.execute("insert into blocks(kind, value) values ('linkedin', 'c1')"); self.assertEqual(self.rows(), [])

    STOPS = {"client": "insert into contacts(account_id, kind) values ('A1', 'client')", "deal": "insert into contacts(account_id, kind) values ('A1', 'open deal')", "ask first": "insert into contacts(account_id, kind) values ('A1', 'ask first')",
             "skip": "update decisions set decision = 'skip'", "later": "update decisions set decision = 'later'", "no": "update people set may_write = 'no'", "unsubscribed from the emails": "insert into blocks(kind, value) values ('email', 'C1@northmoor.example')",
             **{s: f"insert into talks(account_id, state, by_who, next_at) values ('A1', '{s}', 'Pat', '2099-01-01') on conflict (account_id) do update set state = excluded.state, by_who = excluded.by_who, next_at = excluded.next_at" for s in ("Never again", "Meeting set", "Talking", "Resting")}}

    def test_linkedin_asks_the_same_as_an_email_before_anybody_gets_a_step(self):
        for given in (False, True):                                                     # before somebody went to Linked Helper, and while they still stand in the file
            for name, sql in self.STOPS.items():
                with self.subTest(name, given=given):
                    self.setUp(); self.choose("linkedin"); self.write({**GOOD, **{f: "" for f in EMAILS}}); self.act("approve"); self.assertEqual(len(linkedin.queue(self.d, DAY)), 1)
                    if given: self.assertEqual(desk.act(self.d, {"do": "helper", "all": "1"}, DAY)[0], ""); self.assertEqual(len(self.rows()), 1)
                    self.d.execute(sql); self.assertEqual((linkedin.queue(self.d, DAY), self.rows()), ([], [])); self.assertEqual(desk.act(self.d, {"do": "helper", "all": "1"}, DAY)[0][:6], "Nobody")

    def test_nobody_new_gets_a_step_when_the_company_is_not_ready_or_the_reason_was_wrong(self):
        for sql in ("update outreach set state = 'One step missing'", "update outreach set person = 'C9'", "delete from decisions", "insert into signal_reviews(signal_id, answer) select id, 'not a real reason' from signals"):
            self.setUp(); self.choose("linkedin"); self.write({**GOOD, **{f: "" for f in EMAILS}}); self.act("approve"); self.d.execute(sql); self.assertEqual(linkedin.queue(self.d, DAY), [], sql)

    def test_a_rest_after_no_answer_does_not_take_the_last_step_away(self):
        self.choose("linkedin"); self.write({**GOOD, **{f: "" for f in EMAILS}}); self.act("approve"); self.act("linkedin", step="written")
        self.d.execute("update talks set state = 'Resting', by_who = 'rules', next_at = '2099-01-01'"); late = DAY + dt.timedelta(days=40)
        self.assertEqual(len(linkedin.queue(self.d, late)), 1); self.d.execute("update talks set by_who = 'Pat'"); self.assertEqual(linkedin.queue(self.d, late), [])

    def test_the_file_never_shows_the_profile_of_somebody_else(self):
        self.write(); self.act("approve"); self.send(); self.lemlist(); desk.act(self.d, {"do": "helper", "all": "1"}, DAY)
        line = json.loads(self.d.execute("select line from outreach").fetchone()[0]); line["person"].update(contact_id="C9", linkedin="https://www.linkedin.com/in/c9")
        self.d.execute("update outreach set line = ?", (json.dumps(line),)); self.assertEqual(self.rows()[0]["profile_url"], "https://www.linkedin.com/in/c1")

    def test_the_sequences_show_how_far_everyone_is(self):
        see = lambda: next(c for c in dashboard.view("sequences", dashboard.collect(self.d, DAY, {}), {})["campaigns"] if c["people"])
        self.write(); self.assertEqual((see()["count"]["read"], see()["people"][0]["way"], see()["state"]), (1, "both", ""))
        self.act("approve"); self.send(); self.lemlist(); self.assertEqual((see()["count"]["read"], see()["count"]["launch"], see()["state"]), (0, 1, "ready"))
        self.lemlist(Fake(emailsReplied=[said("a1", "Hi,", createdAt=f"{DAY + dt.timedelta(days=1)}T09:00:00.000Z")])); self.assertEqual(see()["count"]["answered"], 1)

    def boxes(self, **q): return dashboard.view("sequences", dashboard.collect(self.d, DAY, {}), q)
    def one(self): return next(p for c in self.boxes()["campaigns"] for p in c["people"])

    def test_a_person_has_their_photo_when_we_have_one_and_only_then(self):
        self.write(); p = self.one(); self.assertEqual((p["who"], p["title"], p["company"], p["slug"], p["face"]), ("Anna Reed", "Chief Technology Officer", "Northmoor Bank plc", "c1", ""))
        self.d.execute("insert into faces(slug, state, at) values ('c1', 'none', '2026-12-31 10:00:00')"); self.assertEqual(self.one()["face"], ""); self.d.execute("update faces set state = 'found'"); self.assertEqual(self.one()["face"], "20261231100000")

    def test_a_person_comes_with_what_they_do_and_nothing_is_guessed(self):
        self.write(); p = self.one(); self.assertEqual((p["told"], p["person"], p["does"], p["fits"]), ({}, "C1", "Decides on technology for the company.", "A system change like this usually runs through this role."))
        job = lambda **k: {"title": "CTO", "company": "Northmoor Bank", "from": "May 2026", "to": "", "text": "", **k}
        for headline, about, jobs, want in (("Chief Technology Officer at Northmoor", "", [job()], ("May 2026", "", "")), ("I move banks", "", [], ("", "I move banks", "headline")), ("x", "I like small teams.", [job(text="I run the platform.")], ("May 2026", "I run the platform.", "job")),
                                            ("x", "I like small teams.", [job(company="Another Firm", text="I sell shoes.")], ("", "I like small teams.", "about")), ("", "", [job(to="June 2026", text="I ran it.")], ("", "", ""))):
            self.d.execute("insert into profiles(slug, headline, about, jobs) values ('c1',?,?,?) on conflict (slug) do update set headline = excluded.headline, about = excluded.about, jobs = excluded.jobs", (headline, about, json.dumps(jobs)))
            self.assertEqual(tuple(self.one()["told"][k] for k in ("since", "words", "from")), want)
        long = who.short("I lead the teams that run our shops in nine countries and their apps. " * 6); self.assertTrue(long.endswith("apps.") and len(long) <= who.MOST); self.assertTrue(who.short("word " * 90).endswith("word…"))

    def test_everyone_in_a_box_has_one_step_and_the_counts_say_the_same(self):
        self.write(); self.assertEqual((self.one()["step"], self.one()["until"]), ("read", dashboard.last_day({"approved_at": "", "made_at": self.m()["made_at"]})))
        self.act("approve"); self.d.execute("update messages set note = ?, approved_at = '2026-12-28 10:00:00'", (lemlist.WAITS,))
        self.assertEqual((self.one()["step"], self.one()["until"], self.one()["texts"]["sigBody1"]), ("wait", "2027-01-04", GOOD["sigBody1"]))
        self.assertEqual(desk.act(self.d, {"do": "push", "box": "modernise", "until": self.one()["seen"], "n": "1", "from": "/sequences"}, DAY), ("", "/sequences")); self.assertEqual(self.one()["step"], "going")
        self.lemlist(); self.assertEqual((self.one()["step"], self.one()["lead"], self.boxes()["week"]), ("launch", None, 1))                    # nobody read it back yet, so nobody claims an email
        self.d.execute("update messages set lead_id = 'lea_1'"); self.d.execute("insert into campaigns(id, name, status) values ('cam_9', 'One', 'running')")
        self.d.execute("insert into campaign_people(campaign_id, lead_id) values ('cam_9', 'lea_1')"); self.assertEqual((self.one()["step"], self.one()["lead"]["campaign"]), ("launch", "One"))
        self.d.execute("update campaign_people set events = ?", (json.dumps([{"_id": "e", "what": "sent", "way": "", "at": "2026-12-30 09:00:00", "step": 1, "subject": "", "words": ""}]),))
        self.assertEqual((self.one()["step"], self.one()["lead"]["sent"], self.one()["texts"]), ("out", 1, {}))
        for c in self.boxes()["campaigns"]: self.assertEqual(sum(c["count"][s] for s in dashboard.STEPS), c["count"]["all"])

    def test_the_tree_says_where_everyone_stands(self):
        at = lambda: {k: v for c in self.boxes()["campaigns"] for k, v in c["at"].items() if v}
        self.write(); self.assertEqual(at(), {"start": 1}); self.act("approve"); self.send(); self.lemlist(); self.assertEqual(at(), {"sigBody1": 1, "liInvite": 1})
        self.assertEqual(desk.act(self.d, self.form("linkedin", step="invited"), DAY)[0], ""); self.assertEqual(at(), {"sigBody1": 1, "accept": 1})
        self.d.execute("update messages set lead_id = 'lea_1'"); self.d.execute("insert into campaigns(id, name, status) values ('cam_9', 'One', 'running')"); self.d.execute("insert into campaign_people(campaign_id, lead_id) values ('cam_9', 'lea_1')")
        sent = lambda n, way="": self.d.execute("update campaign_people set events = ?", (json.dumps([{"_id": f"e{i}", "what": "sent", "way": way, "at": "2026-12-30 09:00:00", "step": i + 1, "subject": "", "words": ""} for i in range(n)]),))
        sent(2); self.assertEqual(at(), {"sigBody3": 1, "accept": 1}); c = next(c for c in self.boxes()["campaigns"] if c["people"]); self.assertEqual((c["got"]["sigBody1"], c["got"]["sigBody2"], c["got"]["liInvite"]), (1, 1, 1))
        sent(5); self.assertEqual(at(), {"end": 1, "accept": 1})
        self.lemlist(Fake(emailsReplied=[said("a1", "Hi,", createdAt=f"{DAY + dt.timedelta(days=1)}T09:00:00.000Z")])); self.assertEqual(at(), {"answered": 1})

    def test_every_box_says_which_campaign_it_feeds_and_what_its_emails_are_about(self):
        self.write(); self.assertEqual({c["to"] for c in self.boxes()["campaigns"]}, {""}); self.act("approve"); self.send(); self.lemlist(); C = {c["id"]: c for c in self.boxes()["campaigns"]}
        self.assertEqual({C["join"]["to"], C["rules"]["to"], C["modernise"]["to"]}, {"modernise"})
        for g, c in C.items(): self.assertEqual(len(c["mails"]), 5 if g else 0)

    def test_the_last_day_of_texts_is_the_one_the_writer_uses(self):
        last = dt.date.fromisoformat(dashboard.last_day({"approved_at": "2026-12-28 10:00:00", "made_at": ""}))
        self.assertEqual([message.too_old("2026-12-28", last + dt.timedelta(days=n)) for n in (0, 1)], [False, True])

    def test_texts_for_linkedin_may_wait_longer(self):
        self.assertEqual([message.too_old("2026-12-01", DAY, r) for r in ("linkedin", "email", "")], [(DAY - dt.date(2026, 12, 1)).days > 21, True, True])
        self.assertGreater(dashboard.last_day({"approved_at": "2026-12-28", "made_at": "", "route": "linkedin"}), dashboard.last_day({"approved_at": "2026-12-28", "made_at": "", "route": "email"}))

    def test_a_button_leads_back_only_to_a_page_that_has_it(self):
        self.assertEqual([desk.act(self.d, {"do": do, "from": page}, DAY)[1] for do, page in (("push", "/sequences"), ("push", "https://bad.example"), ("push", ""), ("tick", "/sequences"))], ["/sequences", "/messages", "/messages", "/conversations"])

    def test_the_second_message_comes_a_week_after_the_first_and_only_without_an_answer(self):
        self.write(); self.act("approve"); self.send(); self.lemlist(); press = lambda step, n=0: desk.act(self.d, self.form("linkedin", step=step), DAY + dt.timedelta(days=n))[0]; due = lambda n: [m["linkedin"] for m in linkedin.queue(self.d, DAY + dt.timedelta(days=n))]
        press("invited"); self.assertTrue(press("written2")); self.assertEqual(press("written", 3), ""); self.assertEqual((due(9), due(10)), ([], ["written"]))
        self.d.execute("insert into replies(id, account_id, at, kind) values ('r', 'A1', ?, 'read')", (f"{DAY + dt.timedelta(days=5)} 09:00:00",)); self.assertEqual(due(10), []); self.d.execute("delete from replies")
        self.assertEqual(press("written2", 10), ""); self.assertEqual(due(30), []); self.assertEqual(self.m()["linkedin"], "written2")

    def test_with_both_ways_the_invitation_comes_after_the_first_email(self):
        steps = [f for _, f, _ in message.PLAN["plans"]["both"]]; self.assertEqual(steps[:6], ["liFollow", "liLike", "sigBody1", "liInvite", "sigBody2", "liMessage"])

    def test_the_plans_use_the_texts_that_are_written(self):
        for way, plan in message.PLAN["plans"].items():
            self.assertEqual(({f for _, f, _ in plan} - {"liFollow", "liLike", "liInvite"}) | ({"sigSubject"} if way != "linkedin" else set()), set(message.needed({"route": "linkedin" if way == "linkedin" else "email", "way": way})))
            self.assertEqual("liInvite" in {f for _, f, _ in plan}, way != "email"); self.assertLessEqual({f for _, f, _ in plan}, set(message.CFG["names"]))
            self.assertLessEqual({by for *_, by in plan}, set(message.PLAN["by"]))


class Fresh(Base):
    def test_an_agent_at_work_is_not_called_unfinished(self):
        store.start(self.d, "checker"); d = lambda: dashboard.collect(self.d, DAY, {})["stages"]["checker"]["say"]; self.assertEqual(d(), "Working now")
        store.start(self.d, "guard"); self.assertEqual(d(), "Did not finish its last run")                                                    # they work one after the other

    def test_the_day_adds_up_the_runs(self):
        for n in (3, 4): store.finish(self.d, store.start(self.d, "checker"), {"links opened": n})
        a = dashboard.collect(self.d, DAY, {})["agents"]["checker"]; self.assertEqual((a["runs"], a["numbers"], a["hours"][-1], a["hours"][0]), (2, {"links opened": 7}, 7, None))

    def test_a_finished_agent_changes_the_numbers_of_an_open_page(self):
        data, marks = {"n": 0}, ["1"]
        def build():
            data["n"] += 1; d = dashboard.collect(self.d, DAY, {}); return {**d, "mark": marks[0]}
        site = serve.Site("a long password", build, pulse=lambda: {"mark": marks[0], "working": "", "last": ""})
        with mock.patch.multiple(serve, LOOK=-1, REST=-1), mock.patch.object(threading.Thread, "start", lambda t: t.run()):                # the test database belongs to this thread
            site.show(); first = site.news()["stamp"]; self.assertEqual((site.news()["stamp"], data["n"]), (first, 1))
            store.finish(self.d, store.start(self.d, "checker"), {"links opened": 3}); marks[0] = "2"; time.sleep(0.002); site.news(); self.assertNotEqual(site.news()["stamp"], first); self.assertEqual(data["n"], 2)

    def test_a_choice_made_while_counting_is_not_lost(self):
        site, n = None, []
        def build():
            n.append(1); site.saves += len(n) == 1; return {"n": len(n)}
        site = serve.Site("a long password", build); site.count(); self.assertEqual(site.data["n"], 2)


del Base
