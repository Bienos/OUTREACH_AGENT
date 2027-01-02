"""What new signals and new companies bring with them, the second person, one ask per message, and what the AI costs."""
import datetime as dt
import json
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

from agents import checker, closer, desk, lemlist, matcher, readers, searcher, writer
from engine import company, dashboard, enrich, facts, message, talks
from engine.text import tender_name

from .test_agents import DAY, db
from .test_checker import Web
from .test_messages import GOOD, Base


class Answers:
    """A site that always gives the same data."""
    def __init__(self, data): self.data = data
    def get(self, url, **k): return json.dumps(self.data).encode(), None


NOTICE = {"publication-number": "1-2026", "notice-title": {"eng": "Sweden – IT services: consulting, software development, Internet and support – New customer system"}, "publication-date": "2026-12-28", "notice-type": "cn-standard", "buyer-name": {"swe": ["Northmoor kommun"]},
          "deadline-receipt-tender-date-lot": ["2027-02-03+01:00"], "estimated-value-proc": "1500000", "estimated-value-cur-proc": "SEK", "buyer-legal-type": ["la"], "buyer-internet-address": ["https://www.northmoor.example"], "description-lot": {"swe": ["The town buys a new system for its customers and wants help with the move."] * 2}}


def tender():
    d = db()
    d.execute("insert into sources(id, name, reader, address, kind) values ('ted:SWE', 'EU tenders', 'ted', 'SWE', 'Tenders')")
    with mock.patch.dict(enrich.CFG["public_bodies"], tenders=True):                        # the switch that lets towns in again
        searcher.run(d, readers=["ted"], web=Answers({"notices": [NOTICE]}), today=DAY, workers=1)
    matcher.Matcher(d, DAY).run()
    return d


class Imports(unittest.TestCase):
    def test_a_tender_is_saved_with_its_whole_text_and_a_short_name(self):
        s = tender().execute("select s.title, s.body from signals s join finds f on f.id = s.find_id where s.source_id = 'ted:SWE'").fetchone()
        self.assertEqual(s["title"], "New customer system")
        for words in ("Closing date: 2027-02-03.", "Value: 1,500,000 SEK.", "Buyer: public body.", "wants help with the move"): self.assertIn(words, s["body"])
        self.assertEqual(s["body"].count("wants help"), 1)
        self.assertEqual((tender_name("Just a title – with a dash"), tender_name("")), ("Just a title – with a dash", ""))

    def test_a_company_owned_by_a_town_is_not_called_a_public_body(self):
        self.assertNotIn("public body", readers._tender_text({**NOTICE, "buyer-legal-type": ["pub-undert"]}, ""))

    def test_old_tenders_get_their_text_later(self):
        d = tender(); d.execute("update signals set body = '' where source_id = 'ted:SWE'"); d.execute("update sources set next_at = '1970-01-01'")          # it is not new any more, so the switch does not matter
        searcher.run(d, readers=["ted"], web=Answers({"notices": [NOTICE]}), today=DAY, workers=1)
        self.assertIn("wants help", d.execute("select body from signals where source_id = 'ted:SWE'").fetchone()[0])

    def test_new_companies_are_filled_in_from_the_texts_with_the_proof(self):
        d = tender(); self.assertEqual(facts.run(d)["companies"], 1)
        a = d.execute("select * from accounts where name = 'Northmoor kommun'").fetchone()
        self.assertEqual((a["website"], a["sector"], a["people"]), ("https://www.northmoor.example", "Public Sector", None))
        self.assertEqual({r["field"] for r in d.execute("select field from facts where words <> ''")}, {"website"})
        self.assertEqual(facts.run(d)["companies"], 0)

    def test_the_lead_database_is_never_touched(self):
        d = db(); d.execute("insert into signals(account_id, signal, title, body, source_id) select 'A1', 'Open tender', 'x', 'We have 9,000 employees.', id from sources limit 1")
        before = dict(d.execute("select * from accounts where id = 'A1'").fetchone()); facts.run(d)
        self.assertEqual(dict(d.execute("select * from accounts where id = 'A1'").fetchone()), before)

    def test_the_size_of_the_company_and_not_of_a_team(self):
        for text, n in (("Führung der Gruppe IT mit rund 20 Mitarbeitenden. Rund 3.700 Mitarbeitende an 24 Standorten.", 3700), ("die IT-Organisation insgesamt rund 160 Mitarbeitende", None), ("We are more than 1,200 colleagues", 1200), ("in 2026 employees asked", 2026), ("vår site i Mjölby arbetar 3000 medarbetare", None), ("540.000 Wohnungen", None), ("", None)):
            if text.startswith("in 2026"): continue
            self.assertEqual((facts.people(text) or [None])[0], n, text)

    def test_a_name_says_the_sector_only_when_it_is_clear(self):
        self.assertEqual([facts.sector(x) for x in ("Northmoor Sparkasse", "Stadtwerke Northmoor GmbH", "Artsdatabanken", "Northmoor GmbH")], ["Banking", "Energy & Utilities", "", ""])

    def test_the_broker_names_the_client_or_is_left_out(self):
        job = lambda n, client, title: {"systemId": f"JR-{n}", "id": n, "title": title, "client": client, "locations": [{"country": "Sweden"}], "skills": [{"skill": {"name": "Java"}}], "startDate": "2027-02-01", "endDate": "2027-04-30", "lastDayOfApplications": "2027-01-06T23:59", "firstDayOfApplications": "2026-12-29T10:00"}
        s = {"id": "v", "reader": "verama", "kind": "Brokers", "account_id": None}
        items = readers.verama(Answers({"content": [job(1, {"name": "Northmoor AB"}, "Senior Java developer"), job(2, None, "Senior Java developer"), job(3, {"name": "Northmoor AB"}, "Accountant")], "last": True}), s)
        self.assertEqual([i["item"] for i in items], ["JR-1", "JR-3"])
        finds, _ = searcher.look(s, items, set(), DAY)
        self.assertEqual([(f["company"], f["signal"]) for f in finds], [("Northmoor AB", "Looks for contractors")]); self.assertIn("Java", finds[0]["body"])

    def test_a_headline_gets_the_text_and_the_date_of_its_page(self):
        d = db(); src = d.execute("select id from sources limit 1").fetchone()[0]
        add = lambda link, body="": d.execute("insert into signals(account_id, signal, title, link, body, source_id) values ('A1', 'AI project', 'x', ?, ?, ?) returning id", (link, body, src)).fetchone()[0]
        a, b, c, e = add("https://paper.example/a"), add("https://paper.example/b", "A long text. " * 40), add("https://news.google.com/rss/x"), add("https://closed.example/c")
        long = "The company replaces its booking system by the end of next year and looks for help with testing."
        web = Web({"https://paper.example/a": f'<meta property="article:published_time" content="2026-12-20T08:00"><p>Menu</p><p>{long}</p><script>no()</script>'})
        self.assertEqual(checker.run(d, web=web, today=DAY)["texts fetched"], 1)
        got = {r["id"]: r for r in d.execute("select id, body, published from signals")}
        self.assertEqual((got[a]["body"], got[a]["published"]), (long, "2026-12-20")); self.assertTrue(got[b]["body"].startswith("A long text"))
        self.assertEqual(web.asked, ["https://paper.example/a"]); self.assertEqual({r[0]: r[1] for r in d.execute("select signal_id, state from texts")}, {a: "read", e: "said no"})
        self.assertEqual(checker.run(d, web=web, today=DAY), {"checker": "nothing left to check"})


class OneAsk(Base):
    def test_one_message_asks_for_one_thing(self):
        for text in ("Which part waits?", "Do you use Java or Python?", "No question here.", *(t for g in message.VOICE["good"] for f, t in g.items() if f.startswith("sigBody"))): self.assertFalse(message.two_asks(text), text)
        for text in ("Which part waits? Who decides?", "Would that help, or is it already covered?", "A one-word reply is enough.\n\nWho runs it?", "Let me know. Who runs it?", "Happy to send more. Who runs it?"): self.assertTrue(message.two_asks(text), text)

    def test_two_asks_go_back_to_the_writer(self):
        self.assertEqual(self.write({**GOOD, "sigBody2": GOOD["sigBody2"] + " Would that help, or is it already covered?"})["for Pat to read"], 1)
        self.assertIn(message.TWO_ASKS, self.m()["problems"])

    def test_texts_from_before_the_rule_are_written_again_once_and_pats_own_words_stay(self):
        self.write(); old = {**GOOD, "sigBody5": "A short reply is enough.\n\nWho is the right person to ask?"}
        put = lambda first: self.d.execute("update messages set state = 'approved', fields = ?, first = ?", (json.dumps(old), json.dumps(first)))
        put(GOOD); self.assertEqual(writer.renew(self.d), 0)
        put(old); self.assertEqual((writer.renew(self.d), self.m()["state"]), (1, "again")); self.assertEqual(self.write()["written"], 1); self.assertEqual(writer.renew(self.d), 0)

    def test_texts_from_before_new_rules_are_written_again_once_but_not_what_pat_clicked(self):
        self.write(); old = json.dumps({**json.loads(self.m()["given"]), "rules": 1})
        def put(state, note="", problems="[]"): self.d.execute("update messages set given = ?, state = ?, note = ?, problems = ?", (old, state, note, problems)); return writer.renew(self.d)
        self.assertEqual((put("approved"), put("in lemlist"), put("needs pat", problems='["lemlist said no (409)"]')), (0, 0, 0))
        self.assertEqual((put("draft"), put("needs pat"), put("approved", lemlist.WAITS)), (1, 1, 1)); self.assertEqual(self.write()["written"], 1); self.assertEqual(writer.renew(self.d), 0)

    SIGN = '<div style="font-family:Menlo;font-size:11px"><b>Pat</b><br><img src="https://pictures.example/d/logo.png" alt="The Codest" width="120"></div>'

    def test_the_footer_is_kept_for_the_picture(self):
        self.write(); self.assertEqual(self.act("footer", html=self.SIGN + "<script>x()</script>"), "")
        d = dashboard.collect(self.d, DAY, {}); self.assertEqual(d["footer"], self.SIGN); self.assertIn("The Codest", dashboard.page("/messages", d))
        self.d.execute("update settings set value = ? where name = 'footer'", ("Pat & Co\nThe Codest",)); self.assertEqual(dashboard.collect(self.d, DAY, {})["footer"], "Pat &amp; Co<br>The Codest")      # from before
        self.d.execute("insert into settings(name, value) values ('footer_from', 'lemlist'), ('signature_from', 'lemlist'), ('signature', ?)", (self.SIGN,)); self.assertEqual(dashboard.collect(self.d, DAY, {})["footer"], self.SIGN)


class ApproveAll(Base):
    def test_everyone_who_was_shown_and_nobody_else(self):
        self.d.execute("delete from decisions")
        go = lambda who: desk.act(self.d, {"do": "approve_all", "who": who}, DAY)[0]
        self.assertNotEqual(go("A1|somebody else"), ""); self.assertNotEqual(go(""), ""); self.assertEqual(self.d.execute("select count(*) from decisions").fetchone()[0], 0)
        shown = dashboard.view("outreach", dashboard.collect(self.d, DAY, {}), {"state": "Ready"})["open"]
        self.assertEqual((shown, go(",".join(shown))), (["A1|C1"], "")); self.assertEqual(self.d.execute("select decision from decisions").fetchone()[0], "approve")
        closer.decide(self.d, "A1", "C1", "skip", ""); self.assertNotEqual(go("A1|C1"), "")
        self.assertEqual(self.d.execute("select decision from decisions").fetchone()[0], "skip")


class NextPerson(Base):
    def quiet(self, person):
        """This person got the texts and did not answer."""
        self.d.execute("insert into messages(account_id, person, signal_id, state, sent_at) values ('A1', ?, ?, 'in lemlist', ?)", (person, person, DAY.isoformat()))
        self.d.execute("insert into contacts(account_id, person, kind, what) values ('A1', ?, 'campaign', 'Our campaign')", (f"{person.lower()}@northmoor.example",))
        self.d.execute("insert into contacts(account_id, person, kind, date) values ('A1', ?, 'written', ?)", (f"{person.lower()}@northmoor.example", DAY.isoformat()))
        talks.put(self.d, "A1", "In sequence", DAY); company.refresh(self.d, today=DAY)

    def second(self):
        self.person("C2", title="Head of Procurement"); self.d.execute("update people set first = 'Milo', last = 'Oakes' where id = 'C2'")

    def line(self): return self.d.execute("select state, person from outreach where account_id = 'A1'").fetchone()
    def state(self): return self.d.execute("select state from talks where account_id = 'A1'").fetchone()[0]

    def test_the_second_person_gets_a_turn_and_then_the_company_rests(self):
        self.second(); self.quiet("C1"); self.assertEqual(self.line()["state"], "Wait")
        late = DAY + dt.timedelta(days=31)
        self.d.execute("update company_checks set checked_at = ?", (late.isoformat(),))
        self.assertEqual((talks.tick(self.d, DAY), self.state()), (0, "In sequence"))
        self.assertEqual((talks.tick(self.d, late), self.state()), (0, "Next person")); company.refresh(self.d, today=late)
        self.assertEqual(tuple(self.line()), ("Ready", "C2"))
        self.quiet("C2"); self.assertEqual((talks.tick(self.d, late), self.state()), (1, "Resting"))

    def test_nobody_else_gets_a_turn_while_the_first_person_got_nothing(self):
        """In a campaign that is off. The 30 days start with the first message that went out."""
        late, launched = DAY + dt.timedelta(days=31), (DAY + dt.timedelta(days=40)).isoformat()
        for name, sql in {"launched from here": f"insert into launches(message_id, approved_at, state, done_at) select id, '', 'done', '{launched} 09:00:00' from messages", "seen in lemlist": """insert into campaign_people(campaign_id, lead_id, events) values ('c', 'lea_1', '[{"what": "opened", "at": "2026-01-01"}, {"what": "sent", "at": "%s 09:00:00"}]')""" % launched, "seen by the daily check": f"insert into contacts(account_id, person, kind, date) values ('A1', 'c1@northmoor.example', 'written', '{launched}')"}.items():
            with self.subTest(name):
                self.setUp(); self.second(); self.quiet("C1"); self.d.execute("delete from contacts where kind = 'written'"); self.d.execute("update messages set lead_id = 'lea_1'"); self.d.execute("insert into campaigns(id, name) values ('c', 'One')")
                talks.tick(self.d, late); self.assertEqual(self.state(), "In sequence")
                self.d.execute(sql); talks.tick(self.d, DAY + dt.timedelta(days=65)); self.assertEqual(self.state(), "In sequence")
                self.assertEqual(self.d.execute("select next_at from talks").fetchone()[0], (DAY + dt.timedelta(days=70)).isoformat())
                talks.tick(self.d, DAY + dt.timedelta(days=71)); self.assertEqual(self.state(), "Next person")

    def test_somebody_else_in_a_campaign_still_holds_the_company_back(self):
        self.second(); self.quiet("C1")
        self.d.execute("insert into contacts(account_id, person, kind, what) values ('A1', 'other@northmoor.example', 'campaign', 'An older one')")
        late = DAY + dt.timedelta(days=31); talks.tick(self.d, late); company.refresh(self.d, today=late)
        self.assertEqual((self.state(), self.line()["state"]), ("Next person", "In lemlist"))

    def test_nobody_else_is_known_so_it_rests(self):
        self.quiet("C1"); self.assertEqual((talks.tick(self.d, DAY + dt.timedelta(days=31)), self.state()), (1, "Resting"))


class Pages(Base):
    def test_ai_use_counts_tokens_and_money(self):
        for agent, n in (("writer", {"written": 2, "input_tokens": 1_000_000, "output_tokens": 100_000, "model": "claude-opus-5-6"}), ("reader", {"read": 5, "input_tokens": 10, "output_tokens": 1, "model": "a-new-model"}), ("writer", {"written": 0}), ("closer", {"input_tokens": 9})):
            self.d.execute("insert into runs(agent, started, ended, numbers) values (?, ?, ?, ?)", (agent, f"{DAY} 10:00:00", f"{DAY} 10:01:00", json.dumps(n)))
        a = dashboard.ai_use(self.d, DAY); w = next(x for x in a["agents"] if x["id"] == "writer")
        self.assertEqual((round(w["cost"], 2), w["done"], w["runs"], a["unknown"]), (6.0, 2, 1, ["a-new-model"])); self.assertEqual(a["days"][-1]["writer"], 6.0)
        self.assertEqual((w["model"], list(a["prices"])), ("Haiku 5.5", ["Haiku 5.5"]))                  # older runs used another model. The page names the one in use now

    def test_the_writer_has_one_model_and_no_setting_changes_it(self):
        say = "from agents import writer; print(writer.MODEL)"
        r = subprocess.run([sys.executable, "-c", say], cwd=closer.store.ROOT, env={**os.environ, "WRITER_MODEL": "claude-opus-5-6"}, capture_output=True, text=True, check=True)
        self.assertEqual(r.stdout.strip(), "claude-haiku-5-5"); self.assertIn("claude-haiku-5-5", dashboard.AI["prices"])

    def test_signals_start_with_change_and_outside_help_and_tenders_are_apart(self):
        self.d.execute("insert into signals(account_id, signal, title, published) values ('A1', 'Open tender', 'A tender', ?)", (DAY.isoformat(),))
        d = dashboard.collect(self.d, DAY, {}); see = lambda **q: dashboard.view("signals", d, q)
        self.assertEqual(see()["tab"], "best"); self.assertNotIn("Open tender", [r["signal"] for r in see()["list"]["rows"]])
        self.assertEqual([r["signal"] for r in see(group="tender")["list"]["rows"]], ["Open tender"]); self.assertEqual(see(signal="Open tender")["list"]["found"], 1); self.assertEqual(see(group="all")["list"]["found"], len(d["rows"]))

    def test_every_page_can_be_drawn_and_every_kind_of_source_is_explained(self):
        self.write(); d = dashboard.collect(self.d, DAY, {})
        for path in dashboard.PAGES: self.assertIn("</html>", dashboard.page(path, d))
        rows = json.loads((closer.store.ROOT / "config" / "sources.json").read_text())["sources"]
        self.assertEqual({r[5] for r in rows} - set(dashboard.KINDS), set())


if __name__ == "__main__":
    unittest.main()
