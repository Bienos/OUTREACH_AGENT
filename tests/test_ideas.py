import json
import re
from unittest import mock

import requests

import serve
from agents import closer, desk, lemlist, planner, writer
from engine import company, dashboard, ideas, message

from .test_agents import DAY
from .test_messages import GOOD, Base

WORDS = "Chcę pisać do CTO w bankach w Wielkiej Brytanii, które wymieniają system. We build the check that compares old and new numbers every night. Don't mention prices, and we did it for Globex."
PLAN = {"name": "Night check for banks", "why": "While a system is replaced, somebody compares numbers by hand.", "we": "We build the check that compares the old and the new numbers.", "jobs_like": ["Every night a script compares both systems and lists the accounts that differ"], "avoid": ["prices"],
        "boxes": ["modernise"], "teams": ["C-Level Technology"], "countries": ["United Kingdom"], "sectors": ["Banking"], "people_from": None, "people_to": None, "left_out": [{"said": "Globex", "why": "A client name nobody cleared"}], "open": ["How long does it take?"]}


class Ideas(Base):
    def make(self, words=WORDS, error=None, **plan):
        self.seen = []
        def ask(content, shape, key):
            self.seen.append((content, shape))
            if error: raise error
            return {**PLAN, **plan}, {"input_tokens": 1000, "output_tokens": 200}
        return planner.make(self.d, {"words": words}, DAY, ask, "key")

    def do(self, do, i=1, **k): return desk.act(self.d, {"do": do, "id": str(i), **k}, DAY)
    def saved(self, **plan): i = self.make(**plan)["idea"]; self.assertEqual(self.do("idea_save", i, plan=json.dumps({**PLAN, **plan})), ("", "/ideas")); return i
    def page(self, i=1): return dashboard.view("ideas", dashboard.collect(self.d, DAY, {}), {"id": str(i)})
    def case(self): return message.case(company._open(self.d, "A1", DAY))

    def test_words_become_a_plan_and_nobody_is_written_to(self):
        self.assertEqual(self.make(), {"idea": 1}); self.assertIn(WORDS, self.seen[0][0]); self.assertEqual(set(self.seen[0][1]["properties"]["teams"]["items"]["enum"]), set(message.CFG["readers"]))
        v = self.page(); self.assertEqual((v["one"]["state"], v["one"]["words"], v["one"]["asks"]["left_out"][0]["said"], v["free"]), ("draft", WORDS, "Globex", 1))
        self.assertIn("Save the plan first", self.do("idea_take", who="A1|C1")[0]); self.assertNotIn("campaign", self.case())
        self.d.execute("update ideas set at = ?", (f"{DAY} 10:00:00",)); u = next(x for x in dashboard.ai_use(self.d, DAY)["agents"] if x["id"] == "planner"); self.assertEqual((u["done"], u["in"]), (1, 1000))

    def test_what_can_go_wrong_costs_nothing_and_saves_nothing(self):
        self.assertIn("a little more", self.make("Banks please")["wrong"]); self.assertIn("too long", self.make("bank word " * 3000)["wrong"]); self.assertEqual(self.seen, [])
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}): self.assertIn("not connected", planner.make(self.d, {"words": WORDS}, DAY)["wrong"])
        for e in (requests.ConnectionError(), ValueError("stopped: max_tokens")): self.assertIn("still here", self.make(error=e)["wrong"])
        self.assertIn("still here", self.make(left_out=[{}])["wrong"]); self.assertEqual(self.d.execute("select count(*) from ideas").fetchone()[0], 0)
        self.make(); self.d.execute("update ideas set at = ?", (f"{DAY} 10:00:00",))
        with mock.patch.dict(ideas.CFG, plans_per_day=1): self.assertIn("limit", self.make()["wrong"])

    def test_a_plan_keeps_only_what_we_know_and_our_rules(self):
        can = ideas.choices([{"sector": "Banking"}]); p = ideas.clean({**PLAN, "teams": ["Kings", "C-Level Technology"], "countries": "Sweden", "sectors": ["Farming"], "people_from": "1,000", "people_to": 5, "name": "x" * 200}, can)
        self.assertEqual((p["teams"], p["countries"], p["sectors"], p["people_from"], p["people_to"], len(p["name"])), (["C-Level Technology"], [], [], 1000, None, 60)); self.assertEqual(ideas.clean({}, can)["jobs_like"], [])
        self.make()
        for bad, why in (({"we": "We did it for MUFG."}, "never be named"), ({"we": ""}, "empty"), ({"jobs_like": ["See https://codest.example"]}, "No links")): self.assertIn(why, self.do("idea_save", plan=json.dumps({**PLAN, **bad}))[0])
        for bad in ("", "[]", "{"): self.assertIn("could not be read", self.do("idea_save", plan=bad)[0])
        self.assertIn("could not be read", self.do("idea_save", 9, plan=json.dumps(PLAN))[0]); self.assertEqual(self.page()["one"]["state"], "draft")
        self.assertEqual(ideas.new_numbers({**PLAN, "we": "We build 40 checks in 3 days."}, "3 days"), ["40"])

    def test_who_fits(self):
        line = {"kind": "Replaces or builds a system", "country": "United Kingdom", "sector": "Banking", "people": 9000, "person": {"team": "", "title": "Chief Technology Officer"}}; self.assertTrue(ideas.fits(PLAN, line))
        for k, v in (("kind", "New leader"), ("country", "Norway"), ("sector", ""), ("person", {"title": "Head of Procurement"}), ("person", None)): self.assertFalse(ideas.fits(PLAN, {**line, k: v}), k)
        self.assertFalse(ideas.fits({**PLAN, "people_from": 100}, {**line, "people": None})); self.assertFalse(ideas.fits({**PLAN, "people_to": 100}, line))              # an unknown size is no yes

    def test_the_writer_gets_the_idea_and_keeps_the_fact_and_the_rules(self):
        plain = self.case(); i = self.saved(); self.assertEqual(self.do("idea_take", i, who="A1|C1"), ("", "/ideas")); c = self.case()
        self.assertEqual((c["play"]["we"], c["campaign"]["avoid"], c["idea_id"]), (PLAN["we"], ["prices"], i)); self.assertEqual([c[k] for k in ("facts", "reader", "tone", "us", "rules")], [plain[k] for k in ("facts", "reader", "tone", "us", "rules")])
        self.write(); self.assertIn(PLAN["why"], self.asked[0][1]); self.assertNotIn("idea_id", self.asked[0][1]); self.assertIn("campaign: only there when", self.asked[0][0])
        self.assertEqual((self.m()["state"], json.loads(self.m()["given"])["idea_id"]), ("draft", i)); v = self.page(i); self.assertEqual((v["one"]["people"][0]["step"], v["one"]["count"]["written"], v["fit"][0]["held"]), ("read", 1, "Already in this campaign"))
        self.assertEqual(dashboard.collect(self.d, DAY, {})["messages"][0]["own"], PLAN["name"])

    def test_texts_that_are_there_are_written_again_without_a_wish(self):
        self.write(); self.assertEqual(self.act("approve"), ""); i = self.saved(); self.do("idea_take", i, who="A1|C1"); self.assertEqual((self.m()["state"], self.m()["approved_at"], self.m()["note"]), ("again", "", ""))
        self.write(); self.assertIn(PLAN["we"], self.asked[0][1]); self.assertNotIn("Pat wants this changed", self.asked[0][1])

    def test_what_pat_chose_or_wrote_wins(self):
        i = self.saved(); closer.decide(self.d, "A1", "C1", "skip", ""); self.assertIn("Nobody was put in", self.do("idea_take", i, who="A1|C1")[0]); self.assertEqual(self.page(i)["fit"][0]["held"], "You said Skip or Later")
        closer.decide(self.d, "A1", "C1", "approve", ""); self.write(); self.act("save", sigSubject="My own subject line"); self.assertIn("Nobody", self.do("idea_take", i, who="A1|C1")[0]); self.assertEqual(self.page(i)["fit"][0]["held"], "You changed the texts yourself")

    def test_nobody_on_the_way_or_not_ready_or_made_up(self):
        i = self.saved(); self.write(); self.act("approve"); self.send(); self.assertEqual(self.page(i)["fit"][0]["held"], "On the way to lemlist"); self.assertIn("Nobody", self.do("idea_take", i, who="A1|C1")[0])
        self.d.execute("update messages set state = 'in lemlist'"); self.assertIn("Nobody", self.do("idea_take", i, who="A1|C1,A2|C9,x|y,||")[0]); self.assertEqual(self.d.execute("select count(*) from idea_people").fetchone()[0], 0)
        with mock.patch.dict(ideas.CFG, most=35): self.assertIn("at most", self.do("idea_take", i, who=",".join(f"A{n}|C" for n in range(99)))[0])

    def test_his_yes_counts_as_the_approval_of_the_person(self):
        self.d.execute("delete from decisions"); i = self.saved(); self.do("idea_take", i, who="A1|C1"); self.assertEqual(self.d.execute("select decision from decisions").fetchone()[0], "approve"); self.assertEqual(self.write()["written"], 1)

    def test_stopping_lets_go_only_who_has_no_texts(self):
        i = self.saved(); self.do("idea_take", i, who="A1|C1"); self.do("idea_stop", i); self.assertNotIn("campaign", self.case()); self.assertIn("Save", self.do("idea_take", i, who="A1|C1")[0])
        self.do("idea_save", i, plan=json.dumps(PLAN)); self.do("idea_take", i, who="A1|C1"); self.write(); self.do("idea_stop", i); self.assertIn("campaign", self.case()); self.assertEqual(self.page(i)["one"]["count"]["all"], 1)

    def test_it_goes_to_lemlist_like_every_other_text_and_only_after_send(self):
        i = self.saved(); self.do("idea_take", i, who="A1|C1"); self.write(); self.act("approve"); self.assertEqual(self.page(i)["one"]["people"][0]["step"], "ready"); self.assertEqual(self.m()["note"], lemlist.WAITS)
        self.d.execute("update company_checks set checked_at = ?", (DAY.isoformat(),)); person, why = lemlist.ready(self.d, self.m(), set(), DAY); self.assertEqual((why, person["sigSubject"]), ("", GOOD["sigSubject"]))

    def test_the_plan_counts_only_for_the_person_who_was_chosen(self):
        i = self.saved(); self.do("idea_take", i, who="A1|C1"); w = company._open(self.d, "A1", DAY); w["idea"]["person"] = "C2"; self.assertNotIn("campaign", message.case(w))

    def test_people_of_a_campaign_are_written_first(self):
        i = self.saved(); self.do("idea_take", i, who="A1|C1"); self.d.execute("insert into decisions(account_id, person, decision) values ('A3', 'C3', 'approve')"); self.d.execute("insert into outreach(account_id, state, score, person, line) values ('A3', 'Ready', 999, 'C3', '{}') on conflict (account_id) do update set state = 'Ready', score = 999, person = 'C3'")
        seen = []
        with mock.patch.object(company, "_open", lambda db, a, today: seen.append(a)): writer.waiting(self.d, DAY)
        self.assertEqual(seen, ["A1", "A3"])

    def test_the_page_shows_no_words_as_html_and_the_site_asks_the_right_helper(self):
        self.make(WORDS + " </script><b>x</b>"); html = dashboard.page("/ideas", dashboard.collect(self.d, DAY, {}), "id=1"); self.assertEqual(json.loads(re.search(r'id="data">(.*?)</script>', html, re.S)[1])["one"]["words"][-8:], "<b>x</b>")
        with mock.patch.object(serve, "ask", lambda what: what(self.d)), mock.patch.object(planner, "make", lambda db, f: {"idea": 1}): out, new = serve.reply({"do": "idea", "words": WORDS})
        self.assertEqual((out, len(new["ideas"])), ({"idea": 1}, 1))
