import datetime as dt
import json
import re
import unittest
from unittest import mock

import requests

from agents import approver, closer, guard, desk, lemlist, store, writer
from engine import company, dashboard, letter, limits, message, talks

from .test_agents import DAY, db, feed, go

FACT = "We are replacing our core banking system"
FIVE = message.CFG["fixed"]["sigBody5"]["English"]
GOOD = {
    "sigSubject": "The new core banking system",
    "sigBody1": "I read that Northmoor Bank is replacing its core banking system.\n\nEvery account that moves has to show the same balance the next morning.\n\nI'm Pat from The Codest, a software company in Poland. We could build that check for one group of accounts, so your engineers see only the ones that differ.\n\nCould we talk it through on a short call?",
    "sigBody2": "The first accounts to move will probably be the easy ones.\n\nWhat stays until the end are the old ones, with a closed card or a note that somebody typed in by hand years ago.\n\nIt can help to move a few of those first.\n\nCan I send you a short list of what we'd check on them?",
    "sigBody3": "I'd guess the support desk feels a new system first.\n\nA customer calls about a payment from last year, and the person on the phone has to find it in the old data or in the new one.\n\nCan your support desk see both systems on one screen today?",
    "sigBody4": "For those old payments I'd start with one thing, a search that looks in both systems.\n\nTwo of our developers would build it on a copy, let two people from support use it for a few days, and change what gets in their way.\n\nCan I show you how we'd set it up on a short call?",
    "sigBody5": FIVE,
    "liMessage": "Thanks for connecting. I read about the new core banking system. Is your own team moving the accounts?",
    "liMessage2": "A move like this probably means one month in which finance closes the books in both systems and compares. Has anybody in your team done that before?"}
USES = [{"sentence": "Northmoor Bank is replacing its core banking system", "words": "replacing our core banking system"}]


class Base(unittest.TestCase):
    def setUp(self):
        self.d = db()
        go(self.d, own=feed(FACT))
        self.person()
        self.d.execute("insert into company_checks values ('A1', ?)", (DAY.isoformat(),))
        closer.run(self.d, DAY)
        self.assertTrue(closer.decide(self.d, "A1", "C1", "approve", ""))

    def person(self, i="C1", country="United Kingdom", title="Chief Technology Officer", state="Verified"):
        self.d.execute("insert into people(id, account_id, first, last, title, country, linkedin, email, email_state) values (?,'A1','Anna','Reed',?,?,?,?,?)", (i, title, country, f"https://www.linkedin.com/in/{i.lower()}", f"{i.lower()}@northmoor.example", state))

    def write(self, fields=GOOD, uses=USES, wrong=(), limit=5, today=DAY):
        self.asked = []
        def ask(system, content, form, key):
            self.asked.append((system, content))
            return {"wrong": list(wrong)} if form is writer.LOOK else {**fields, "uses": uses}
        return writer.run(self.d, limit, today, ask, "key")

    def m(self): return dict(self.d.execute("select * from messages order by id desc").fetchone())
    def form(self, do, **k): m = self.m(); return {"do": do, "id": str(m["id"]), "made_at": str(m["made_at"]), "state": m["state"], **json.loads(m["fields"]), **k}
    def act(self, do, **k): return desk.act(self.d, self.form(do, **k), DAY)[0]
    def send(self, **k): return desk.act(self.d, {"do": "push", "all": "1", "until": "9", **k}, DAY)[0]          # the button Send, on a page that is up to date


class Writing(Base):
    def test_only_approved_people_get_texts_and_only_when_it_is_switched_on(self):
        self.assertEqual(self.write(limit=0)["writer"], "off"); self.assertEqual(self.asked, [])
        closer.decide(self.d, "A1", "C1", "later", ""); self.assertEqual(self.write()["written"], 0); self.assertEqual(self.asked, [])
        closer.decide(self.d, "A1", "C1", "approve", ""); self.assertEqual(self.write()["written"], 1)
        self.assertEqual((self.m()["state"], self.m()["route"], self.m()["approved_at"]), ("draft", "email", ""))
        self.assertEqual(self.write()["written"], 0); self.assertEqual(self.asked, [])                 # never paid for twice

    def test_the_writer_gets_the_signal_the_position_and_no_ids(self):
        self.write()
        for word in (FACT, "Chief Technology Officer", message.CFG["readers"]["C-Level Technology"]["talk"][:40], message.CFG["us"][0], message.CFG["countries"]["United Kingdom"]): self.assertIn(word, self.asked[0][1])
        self.assertNotIn('"ask":', self.asked[0][1])                                     # what Pat wants to learn in a meeting is no question for a stranger
        self.assertNotIn("person_id", self.asked[0][1]); self.assertNotIn("@northmoor", self.asked[0][1])

    def test_positions_get_their_own_angle(self):
        self.assertEqual(set(message.CFG["readers"]), set(company.people.CFG["why_team"]))
        asks = [q for r in message.CFG["readers"].values() for q in r["asks"]]; self.assertEqual(len(asks), len(set(asks)))
        for q in asks: self.assertFalse(message.two_asks(q) or [say for rx, say in message.NEVER + message.AVOID if rx.search(q)], q)

    def test_what_is_not_proven_goes_to_pat_after_two_tries(self):
        r = self.write(wrong=[{"sentence": "It ends in May.", "why": "No date in the facts"}])
        self.assertEqual((r["for Pat to read"], len(self.asked), self.m()["state"]), (1, 4, "needs pat")); self.assertIn("It ends in May", self.m()["problems"])
        self.assertIn("It ends in May", self.asked[2][1])

    def test_words_that_are_not_in_the_source(self):
        self.write(uses=[{"sentence": "x", "words": "replacing the payment engine"}]); self.assertIn("Not in the source", self.m()["problems"])

    def test_no_email_outside_the_uk_and_sweden_or_without_a_country(self):
        for country in ("Germany", ""):
            self.assertEqual(message.route({"country": country, "email": "a@b.example", "email_state": "Verified", "linkedin": "x"}, "United Kingdom"), "linkedin")
        self.assertEqual(message.route({"country": "Sweden", "email": "", "email_state": "", "linkedin": "x"}, "Sweden"), "email")                    # written first, the address is found later
        self.assertEqual([message.has_address(p) for p in ({"email": "a@b.example", "email_state": "Verified"}, {"email": "a@b.example", "email_state": "Unverified"}, {"email": "", "email_state": "Verified"})], [True, False, False])

    def test_the_rules(self):
        c = message.case(company._open(self.d, "A1", DAY))
        self.assertEqual(message.check(GOOD, c), {"stop": [], "look": []})
        def bad(kind, f, text): return " ".join(message.check({**GOOD, f: text}, c)[kind])
        self.assertIn("never be named", bad("stop", "sigBody2", GOOD["sigBody2"] + " We did it for MUFG."))
        self.assertIn("No links", bad("stop", "sigBody2", "See https://thecodest.example")); self.assertIn("Curly", bad("stop", "sigBody1", "{{firstName}}"))
        self.assertIn("empty", bad("stop", "sigBody5", "")); self.assertIn("greeting", bad("look", "sigBody4", "Hi Anna, " + GOOD["sigBody4"]))
        self.assertIn("40", bad("look", "sigBody2", GOOD["sigBody2"].replace("the old ones", "40 pairs"))); self.assertIn("Klarna", bad("look", "sigBody2", GOOD["sigBody2"].replace("the old ones", "what Klarna holds")))
        self.assertIn("Long dash", bad("look", "liMessage", "One thing — is it covered?")); self.assertIn("greeting", bad("look", "sigBody1", "Hi Anna, " + GOOD["sigBody1"]))
        self.assertIn("stay empty", " ".join(message.check(GOOD, {**c, "route": "linkedin"})["stop"]))

    def test_the_guidelines(self):
        c = message.case(company._open(self.d, "A1", DAY))
        def look(**k): return " ".join(message.check({**GOOD, **k}, c)["look"])
        self.assertIn("about them", look(sigBody1="I'm Pat from The Codest. We build software.\n\n" + GOOD["sigBody1"]))
        self.assertIn("same question", look(sigBody4=GOOD["sigBody4"].replace("Can I show you how we'd set it up on a short call?", "Could we talk it through on a short call?")))
        self.assertIn("Emoji", look(liMessage=GOOD["liMessage"] + " \U0001F600")); self.assertIn("Re:", look(sigSubject="Re: the new banking system")); self.assertIn("Standard", look(liMessage="Congratulations on the new system."))
        self.assertIn("no question", look(sigBody1=GOOD["sigBody1"].split("\n\nCould we")[0]))
        first, middle, last = GOOD["sigBody4"].split("\n\n")
        self.assertIn("1 paragraph, it should have 3", look(sigBody2=" ".join((first, middle, last)))); self.assertIn("2 paragraphs", look(sigBody2=f"{first}\n\n{last}")); self.assertIn("end with the question", look(sigBody2=f"{first}\n\n{last}\n\n{middle}"))

    def test_the_last_email_is_the_free_prototype_word_for_word(self):
        self.write({**GOOD, "sigBody5": "Something else that the AI wrote?"}); self.assertEqual((json.loads(self.m()["fields"])["sigBody5"], self.m()["state"]), (FIVE, "draft"))
        self.assertIn("prototyp", FIVE); self.assertNotIn(FIVE[:40], self.asked[1][1])                                   # the second look has nothing to say about what Pat wrote
        c = json.loads(self.m()["given"]); self.assertEqual((message.fixed({**c, "way": "linkedin", "route": "linkedin"}), message.fixed({**c, "language": "Polish"})), ({}, {}))
        seen = []; writer.write({**c, "language": "Polish"}, "key", lambda s, content, form, k: seen.append(content) or ({"wrong": []} if form is writer.LOOK else {**GOOD, "uses": USES})); self.assertIn("write_five", seen[0])

    def test_a_call_is_one_ask_and_a_call_next_to_a_question_is_two(self):
        for ok in ("We build it.\n\nWould a 15-minute call be useful?", "Is that worth a call?", "Could we talk it through on a short call?", "Can I send you a short list?"): self.assertFalse(message.two_asks(ok), ok)
        for bad in ("Happy to talk next week. Who runs it?", "Who runs it? Could we have a call?", "Let me know. Is that worth a call?"): self.assertTrue(message.two_asks(bad), bad)

    def test_the_examples_keep_our_own_rules_and_the_bad_ones_are_shown(self):
        c = message.case(company._open(self.d, "A1", DAY))
        for g in message.VOICE["good"]:
            fields = {f: g[f] for f in message.FIELDS}; way = {} if g["sigBody1"] else {"route": "linkedin", "way": "linkedin"}
            r = message.check(fields, {**c, **way}); self.assertEqual((r["stop"], [x for x in r["look"] if "not in our facts" not in x]), ([], []), g["case"])
            self.assertIn(json.dumps(g["liMessage"], ensure_ascii=False), writer.WRITE)
        for g in message.VOICE["good"][:2]: self.assertEqual([f for f in message.CFG["email_fields"] if re.search(r"short call|15 minutes", g[f].split("\n\n")[-1])], ["sigBody1", "sigBody4"], g["case"])        # not every email asks for a call
        for x, why in message.VOICE["bad"]: self.assertIn(x, writer.WRITE); self.assertIn(why, writer.WRITE)

    def test_what_sounds_like_a_machine(self):
        c = message.case(company._open(self.d, "A1", DAY))
        def look(**k): return " ".join(message.check({**GOOD, **k}, c)["look"])
        for text, say in {"With deals like that, someone has to decide early.": "Explains", "A move like that usually comes with a lot of checking.": "Explains", "We could take one defined part.": "Consultant", "What are your priorities for 2027?": "private",
                          "The result? It's faster.": "own question", "I noticed your news.": "Standard", "It's not about speed, it's about care.": "Not this but that", "This isn't a pitch. It's a question.": "Not this but that", "We take one job, not a whole team.": "Not this but that", "They bought two companies: one in Finland.": "Colon"}.items(): self.assertIn(say, look(sigBody4=text), text)
        self.assertNotIn("private", look(sigBody4=GOOD["sigBody4"].replace("Can I show you how we'd set it up on a short call?", "Do you have a move like that ahead?")))
        same = "We could take the accounts and check them. Your team decides when it goes live."
        r = look(sigBody2=same, sigBody3=same + " Is that covered?", sigBody4=same); self.assertIn("what their team keeps", r); self.assertIn("“we could take", r); self.assertIn("start with the same words", r)
        self.assertIn("stands in Email 1 too", look(liMessage="Thanks for connecting. " + GOOD["sigBody1"].split("\n\n")[3]))

    def test_the_same_sentence_for_many_people_is_seen(self):
        c = message.case(company._open(self.d, "A1", DAY)); line = "{} has a list that somebody has to check every month."
        other = lambda name: ({"sigBody2": line.format(name)}, {"company": name, "person": {"first": "Bo", "last": "Lind"}})
        many = [other(n) for n in ("Aldgate Insurance", "Birkholm", "Cavendish Pay")]; mine = {"sigBody2": line.format("Northmoor Bank")}
        self.assertEqual(len(message.said_before(mine, c, many)), 1); self.assertEqual(message.said_before(mine, c, many[:2]), [])
        self.assertEqual(message.said_before({"sigBody5": line.format("Northmoor Bank")}, c, [({"sigBody5": f["sigBody2"]}, x) for f, x in many]), [])

    def test_a_sentence_that_others_got_is_worth_one_more_try_and_no_more(self):
        self.write(); given = json.dumps({**json.loads(self.m()["given"]), "company": "Aldgate"}); self.d.execute("insert into accounts(id, name) values ('A9', 'Aldgate')")
        for n in range(3): self.d.execute("insert into messages(account_id, person, signal_id, given, fields, first, state, sent_at) values ('A9', ?, 'S', ?, ?, ?, 'in lemlist', '2026-12-20')", (str(n), given, json.dumps(GOOD), json.dumps(GOOD)))
        self.d.execute("update messages set state = 'again' where account_id = 'A1'"); r = self.write()
        self.assertEqual((r["written"], len(self.asked)), (1, 3)); self.assertIn("other sets already", self.asked[1][1])

    def test_a_thin_reason_is_marked_but_holds_nothing_back_and_is_not_paid_for_twice(self):
        plan = {"reason_holds": False, "why": "The advert is for a buyer.", "question": "", "picture": "", "new": []}
        r = self.write({**GOOD, "plan": plan}); self.assertEqual((r["for Pat to read"], len(self.asked)), (1, 2)); self.assertEqual(json.loads(self.m()["problems"]), ["Thin reason: The advert is for a buyer."])
        self.act("save"); self.assertEqual(self.m()["state"], "needs pat")                                          # pressing Save on the same texts does not hide it
        approver.people(self.d, DAY); self.assertEqual(approver.texts(self.d, DAY)["texts"], 1); self.assertEqual((self.m()["state"], self.m()["note"]), ("approved", lemlist.WAITS))      # and it still waits for Send

    def test_the_writer_learns_from_what_pat_changed_and_sees_no_names(self):
        self.write(); given = json.dumps({**json.loads(self.m()["given"]), "company": "Aldgate Insurance", "person": {"first": "Bo", "last": "Lind"}})
        self.d.execute("insert into accounts(id, name) values ('A9', 'Aldgate Insurance')")
        put = lambda state: self.d.execute("insert into messages(account_id, person, signal_id, kind, team, given, fields, first, state) values ('A9', ?, 'S', 'system', '', ?, ?, ?, ?)", (state, given, json.dumps({"sigBody2": "Aldgate is busy, so I keep it short, Bo."}), json.dumps({"sigBody2": "Aldgate Insurance may benefit."}), state))
        put("draft"); self.assertEqual(writer.earlier(self.d, json.loads(self.m()["given"]) | {"team": ""})[1], [])                           # not approved, so not yet his word
        put("in lemlist"); self.d.execute("update messages set state = 'again' where account_id = 'A1'"); self.write(); asked = self.asked[0][1]
        self.assertIn("pat_changed", asked); self.assertIn("[company] is busy, so I keep it short, [first name].", asked); self.assertNotIn("Aldgate", asked)

    def test_polish_endings_are_not_new_names(self):
        have, text = "Marta Zielna Bank Wierzbowy Kasa Olszowa", "Dzwonię do Pani Marto w sprawie Banku Wierzbowego i Kasy Olszowej"
        self.assertEqual(message.unknown_names(text, have + " Pani", True), []); self.assertIn("Marto", message.unknown_names(text, have))
        self.assertEqual(message.unknown_names("Piszę o Klarnie i Martinie", have, True), ["Klarnie", "Martinie"])

    def test_a_wrong_key_stops_and_a_busy_service_waits(self):
        calls = []
        def no(*a): calls.append(1); raise writer.Refused("answered 401")
        self.assertIn("401", writer.run(self.d, 5, DAY, no, "key")["stopped"]); self.assertEqual(len(calls), 1)
        def busy(*a): raise requests.ConnectionError()
        self.assertEqual(writer.run(self.d, 5, DAY, busy, "key")["no answer"], 1); self.assertEqual(self.d.execute("select count(*) from messages").fetchone()[0], 0)

    def test_a_long_answer_is_asked_once_more_with_less_thinking(self):
        cut, good = ({"stop_reason": s, "content": [{"type": "text", "text": '{"a": 1}'}]} for s in ("max_tokens", "end_turn"))
        with mock.patch.object(writer.requests, "post", side_effect=[mock.Mock(status_code=200, json=lambda: cut), mock.Mock(status_code=200, json=lambda: good)]) as post: self.assertEqual(writer.ask("s", "c", {}, "k"), {"a": 1})
        self.assertEqual([x.kwargs["json"]["output_config"]["effort"] for x in post.call_args_list], ["high", "medium"]); self.assertEqual(post.call_args.kwargs["json"]["max_tokens"], message.CFG["answer"]["most_tokens"])

    def test_who_fails_goes_to_the_back_and_after_three_runs_to_pat(self):
        def cut(*a): raise writer.Cut("cut off, too long")
        for n in (1, 2): r = writer.run(self.d, 5, DAY, cut, "key"); self.assertEqual((r["why: cut off, too long"], self.m()["state"], self.m()["tries"]), (1, "again", n))
        self.assertEqual(len(writer.waiting(self.d, DAY)), 1)
        for page, q in (("messages", {"state": "Old"}), ("sequences", {}), ("overview", {})): dashboard.page("/" + page if page != "overview" else "/", dashboard.collect(self.d, DAY, {}), "&".join(f"{k}={v}" for k, v in q.items()))
        writer.run(self.d, 5, DAY, cut, "key"); self.assertEqual(self.m()["state"], "needs pat"); self.assertIn("cut off", self.m()["problems"])
        self.assertTrue(self.act("approve")); self.assertEqual(self.m()["approved_at"], "")                          # empty texts never go out
        self.write(); self.assertEqual(self.asked, []); self.assertEqual(writer.renew(self.d), 0)                      # nobody pays for it again by itself
        self.assertEqual(self.act("again"), ""); self.assertEqual(self.write()["written"], 1); self.assertEqual((self.m()["state"], self.m()["tries"], self.m()["problems"]), ("draft", 0, "[]"))

    def test_all_is_no_limit(self):
        self.assertEqual([writer.most({"WRITER_LIMIT": x}) for x in ("all", " ALL ", "5", "0", "", "many")], [limits.NONE, limits.NONE, 5, 0, 0, 0])

    def test_several_at_the_same_time_and_a_wrong_key_starts_no_new_group(self):
        c, seen = message.case(company._open(self.d, "A1", DAY)), []
        def no(*a): seen.append(1); raise writer.Refused("answered 401")
        size = message.CFG["answer"]["at_once"]; got = []
        for _, _, answer in writer.at_once(self.d, [(c, None)] * (size + 5), "k", no):
            with self.assertRaises(writer.Refused): answer()
            got.append(1)
        self.assertEqual((len(seen), len(got)), (size, size))

    def test_people_who_did_not_fail_come_first(self):
        case = message.case(company._open(self.d, "A1", DAY)); self.write(limit=0)
        writer.failed(self.d, case, None, writer.Cut("cut off, too long"))
        self.d.execute("insert into accounts(id, name, country, sector, people) values ('A8', 'Quarry Bank plc', 'United Kingdom', 'Banking', 9000)"); self.d.execute("insert into signals(account_id, signal, title, body, proof, link, published, source_id, sure) select 'A8', signal, title, body, proof, link, published, source_id, sure from signals where account_id = 'A1' limit 1")
        self.d.execute("insert into people(id, account_id, first, last, title, country, linkedin, email, email_state) values ('C8', 'A8', 'Bo', 'Tarn', 'Chief Technology Officer', 'United Kingdom', 'https://www.linkedin.com/in/c8', 'c8@quarry.example', 'Verified')"); self.d.execute("insert into company_checks values ('A8', ?)", (DAY.isoformat(),))
        closer.run(self.d, DAY); closer.decide(self.d, "A8", "C8", "approve", ""); self.d.execute("update outreach set score = 1 where account_id = 'A8'")
        self.assertEqual([c["account_id"] for c, _ in writer.waiting(self.d, DAY)], ["A8", "A1"])

    def test_an_answer_that_was_cut_off_is_not_used(self):
        r = mock.Mock(status_code=200, json=lambda: {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "{}"}]})
        with mock.patch.object(writer.requests, "post", return_value=r), self.assertRaises(ValueError): writer.ask("s", "c", {}, "k")


class Approving(Base):
    def test_change_and_approve(self):
        self.write()
        self.assertEqual(self.act("save", sigSubject="Your new core system"), "")
        m = self.m(); self.assertEqual((json.loads(m["fields"])["sigSubject"], json.loads(m["first"])["sigSubject"], m["state"]), ("Your new core system", GOOD["sigSubject"], "draft"))
        self.assertEqual(self.act("approve"), ""); m = self.m(); self.assertEqual(m["state"], "approved"); self.assertTrue(m["approved_at"])
        self.assertEqual(self.act("save", sigSubject="Changed after the yes"), ""); self.assertEqual((self.m()["state"], self.m()["approved_at"]), ("draft", ""))      # a change takes the yes back

    def test_a_forbidden_claim_is_saved_but_never_approved(self):
        self.write(); self.assertIn("Not named".split()[0].lower(), self.act("approve", sigBody2="We did this for Allegro. Is it covered?").lower())
        self.assertEqual((self.m()["state"], self.m()["approved_at"]), ("needs pat", "")); self.assertIn("Allegro", self.m()["fields"])

    def test_an_old_page_can_not_overwrite(self):
        self.write(); old = self.form("save", sigSubject="From the old page"); self.act("approve")
        self.assertIn("changed", desk.act(self.d, old, DAY)[0]); self.assertEqual(self.m()["state"], "approved")

    def test_the_person_must_still_be_approved(self):
        self.write(); closer.decide(self.d, "A1", "C1", "skip", ""); self.assertIn("Outreach page", self.act("approve")); self.assertEqual(self.m()["approved_at"], "")

    def test_texts_get_old_and_can_be_written_again(self):
        self.write(); self.d.execute("update messages set made_at = '2026-12-01 10:00:00'"); self.write(limit=0); self.assertEqual(self.m()["state"], "old")
        self.assertEqual(self.act("again", note="shorter"), ""); self.write(); self.assertIn("shorter", self.asked[0][1]); self.assertEqual(self.m()["state"], "draft")

    def test_nonsense_does_nothing(self):
        self.assertTrue(desk.act(self.d, {}, DAY)[0]); self.assertTrue(desk.act(self.d, {"do": "approve", "id": "x"}, DAY)[0]); self.assertTrue(desk.act(self.d, {"do": "back", "id": "9"}, DAY)[0])


class FalseAlarms(Base):
    """On 31 December 2026 the checks held back 104 of 115 sets of emails, most of them for nothing."""
    def case(self): return message.case(company._open(self.d, "A1", DAY))
    def look(self, **k): return " ".join(message.check({**GOOD, **k}, self.case())["look"])
    def hold(self, problems, fields=GOOD, checks=1):
        """A set as an older check left it."""
        self.write(); c = {**json.loads(self.m()["given"]), "checks": checks}; js = json.dumps(fields)
        self.d.execute("update messages set state = 'needs pat', problems = ?, given = ?, fields = ?, first = ?", (json.dumps(problems), json.dumps(c), js, js)); self.d.commit()

    def test_the_second_look_knows_the_reader(self):
        """'Thanks for connecting, Anna' was no proven name, and the job title was not in the facts."""
        self.write(); system, content = self.asked[1]
        for word in ("<to>", "Anna", "Chief Technology Officer", "Northmoor Bank"): self.assertIn(word, content)
        self.assertIn("accepted the invitation", system); self.assertNotIn('"checks"', self.asked[0][1])

    def test_one_word_too_many_holds_nobody_back(self):
        text = lambda n: GOOD["sigBody1"].replace("the next morning.", "the next morning" + " again" * (n - message.words(GOOD["sigBody1"])) + ".")
        most = message.CFG["words"]["sigBody1"][1]
        self.assertEqual(self.look(sigBody1=text(most + 1)), ""); self.assertEqual(self.look(sigBody1=text(most + message.CFG["words_over"])), ""); self.assertIn("words, it should have", self.look(sigBody1=text(most + message.CFG["words_over"] + 1)))

    def test_our_own_fixed_email_does_not_count_as_a_repeat(self):
        two = GOOD["sigBody2"].replace("It can help to move a few of those first.", "We could test a few of those first.")
        self.assertIn("We can build", FIVE); self.assertEqual(self.look(sigBody2=two), "")
        self.assertIn("stands in 3 emails", self.look(sigBody2=two, sigBody4=GOOD["sigBody4"].replace("Two of our developers would build it", "We would build it")))

    def test_every_day_of_the_week_is_a_known_word(self):
        for day in ("Monday", "Saturday", "Sunday"): self.assertEqual(self.look(sigBody3=GOOD["sigBody3"].replace("A customer calls", f"On a {day} a customer calls")), "", day)

    def test_held_sets_are_checked_again_once_and_not_written_again(self):
        self.hold(["Not proven: “Thanks for connecting.” No name in the facts"]); r = self.write()
        self.assertEqual((r["checked again"], r["written"], len(self.asked)), ({"fine now": 1}, 0, 1)); self.assertEqual((self.m()["state"], self.m()["problems"], json.loads(self.m()["fields"])), ("draft", "[]", GOOD))
        self.assertEqual(approver.texts(self.d, DAY)["texts"], 1); self.assertEqual(self.m()["note"], lemlist.WAITS)                 # and it still waits for the click

    def test_what_is_still_wrong_stays_held_back_and_is_not_asked_twice(self):
        self.hold(["Email 1: 81 words, it should have 40 to 80"]); r = self.write(wrong=[{"sentence": "It ends in May.", "why": "No date"}])
        self.assertEqual((r["checked again"], self.m()["state"]), ({"still held back": 1}, "needs pat")); self.assertIn("It ends in May", self.m()["problems"])
        self.assertNotIn("checked again", self.write()); self.assertEqual(self.asked, [])

    def test_what_a_person_has_to_decide_is_not_checked_again(self):
        for problem in (f"{message.THIN} an advert for a buyer", f"{writer.FAILED} in 3 runs", "lemlist said no (400)"):
            self.d.execute("delete from messages"); self.hold([problem]); self.assertNotIn("checked again", self.write(), problem); self.assertEqual(self.m()["state"], "needs pat")
        self.d.execute("delete from messages"); self.hold(["x"]); self.d.execute("update messages set first = '{}'"); self.assertNotIn("checked again", self.write())

    def test_a_service_that_is_down_changes_nothing(self):
        self.hold(["x"])
        def down(*a): raise requests.ConnectionError()
        self.assertEqual(writer.run(self.d, 5, DAY, down, "key")["checked again"], {"no answer": 1}); self.assertEqual((self.m()["state"], self.m()["problems"], json.loads(self.m()["given"])["checks"]), ("needs pat", '["x"]', 1))

    STYLE = {**GOOD, "liMessage": GOOD["liMessage"].replace("I read about", "I came across")}
    def page(self, name="sequences"): return dashboard.view(name, dashboard.collect(self.d, DAY, {}), {})
    def accept(self, **k): s = self.page()["small"]; return desk.act(self.d, {"do": "accept", "until": s["until"], "n": str(s["n"]), "from": "/sequences", **k}, DAY)

    def test_style_notes_go_with_one_press_and_their_facts_were_checked(self):
        self.write(self.STYLE); self.assertEqual((self.m()["state"], len(self.asked)), ("needs pat", 3)); self.assertIs(self.asked[2][0], writer.CHECK)      # written twice, then the second look
        self.assertEqual(self.page()["small"]["n"], 1); self.assertIn("Nothing was approved", self.accept(until="2000")[0]); self.assertIn("Nothing was approved", self.accept(n="0")[0])
        self.assertEqual(self.accept(), ("", "/sequences")); self.assertEqual((self.m()["state"], self.m()["note"]), ("approved", lemlist.WAITS)); self.assertTrue(self.accept()[0])

    def test_only_what_may_be_false_holds_a_set_back(self):
        for change in ({"sigBody2": GOOD["sigBody2"] + " We did it for MUFG."}, {"sigBody2": GOOD["sigBody2"].replace("the old ones", "what Klarna holds")}, {"sigBody2": ""}):
            self.assertTrue(message.serious({**GOOD, **change}, self.case(), message.check({**GOOD, **change}, self.case())["look"]), change)
        self.assertFalse(message.serious(self.STYLE, self.case(), ["LinkedIn message 1: Standard phrase", "Thin reason: x", "Not proven: “A customer calls.” Not marked as imagined"]))
        self.assertTrue(message.serious(GOOD, self.case(), ["lemlist said no (409): Lead already in other campaign"]))

    def test_one_press_never_takes_what_may_be_untrue(self):
        self.write(self.STYLE, wrong=[{"sentence": "It ends in May.", "why": "No date"}]); self.assertEqual(self.page()["small"]["n"], 0); self.assertTrue(self.accept()[0]); self.assertEqual(self.m()["state"], "needs pat")
        for fields, checks in ((self.STYLE, 1), ({**self.STYLE, "sigBody2": GOOD["sigBody2"].replace("the old ones", "what Klarna holds")}, message.CFG["checks"]), ({**self.STYLE, "sigBody2": GOOD["sigBody2"] + " We did it for MUFG."}, message.CFG["checks"])):
            r = message.check(fields, self.case()); self.d.execute("delete from messages"); self.hold(r["stop"] + r["look"], fields, checks); self.assertEqual(self.page()["small"]["n"], 0)

    def test_the_boxes_count_everybody_without_an_address(self):
        self.d.execute("update people set email = '', email_state = ''"); closer.run(self.d, DAY); self.write(self.STYLE); v = self.page()
        self.assertEqual((v["no_address"], v["to_find"], v["counts"]["write"]), (1, 1, 1))
        self.d.execute("update people set email = 'c1@northmoor.example', email_state = 'Verified'"); self.assertEqual(self.page()["no_address"], 0)

    def test_outreach_says_where_somebody_is_now(self):
        step = lambda: self.page("outreach")["list"]["rows"][0]["step"]
        self.assertEqual(step(), ""); self.write(); approver.texts(self.d, DAY); self.assertEqual(step(), "wait"); self.assertEqual(self.send(), ""); self.assertEqual(step(), "going")


class ByItself(Base):
    """What the engine approves without Pat."""
    def setUp(self):
        super().setUp(); self.d.execute("delete from decisions")
        p = mock.patch.dict(lemlist.CFG, clicked_until=""); p.start(); self.addCleanup(p.stop)
    def choice(self): r = self.d.execute("select decision, note from decisions").fetchone(); return tuple(r) if r else None

    def test_a_ready_person_and_clean_texts(self):
        self.assertEqual(approver.people(self.d, DAY)["people"], 1); self.assertEqual(self.choice(), ("approve", approver.MARK)); self.assertEqual(approver.people(self.d, DAY)["people"], 0)
        self.write(); self.assertEqual(self.m()["approved_at"], ""); self.assertEqual(approver.texts(self.d, DAY)["texts"], 1); self.assertEqual(self.m()["state"], "approved")

    def test_the_engine_stops_at_the_last_step_before_lemlist(self):
        approver.people(self.d, DAY); self.write(); approver.texts(self.d, DAY); self.assertEqual((self.m()["state"], self.m()["note"]), ("approved", lemlist.WAITS))
        env, api = {"LEMLIST_CAMPAIGNS": "modernise=cam_1"}, Fake()
        lemlist.run(self.d, DAY, api, env); self.assertEqual((api.added, self.m()["state"]), ([], "approved"))
        page = lambda: dashboard.view("messages", dashboard.collect(self.d, DAY, {}), {"state": "Approved"})
        self.assertEqual(page()["to_push"], 1)
        self.assertEqual(self.act("push", until=page()["seen"]), ""); self.assertTrue(self.act("push", until="9")); self.assertEqual(page()["to_push"], 0)
        lemlist.run(self.d, DAY, api, env); self.assertEqual((len(api.added), self.m()["state"]), (1, "in lemlist"))

    def test_all_who_wait_go_with_one_click_and_the_stop_can_be_switched_off(self):
        approver.people(self.d, DAY); self.write(); approver.texts(self.d, DAY)
        self.assertEqual(self.send(), ""); self.assertEqual(self.m()["note"], "")
        self.d.execute("delete from messages"); self.write()
        with mock.patch.dict(lemlist.CFG, wait_for_click=False): approver.texts(self.d, DAY)
        self.assertEqual((self.m()["state"], self.m()["note"]), ("approved", ""))

    def test_what_pat_chose_wins(self):
        for choice in ("skip", "later", ""):
            closer.decide(self.d, "A1", "C1", choice, ""); self.assertEqual(approver.people(self.d, DAY)["people"], 0); self.assertEqual(self.choice()[0], choice)

    def test_nobody_who_is_not_ready(self):
        self.d.execute("update outreach set state = 'Ask first'"); self.assertEqual(approver.people(self.d, DAY)["people"], 0)

    def test_changed_or_taken_back_texts_and_those_that_may_be_false_wait_for_pat(self):
        approver.people(self.d, DAY)
        for kind, held in (("a scene", 0), ("a fact", 1), ("about us", 1)):
            self.d.execute("delete from messages"); self.write(wrong=[{"sentence": "It ends in May.", "why": "No date", "kind": kind}]); r = approver.texts(self.d, DAY); self.assertEqual((r["texts"], r["for Pat to read"]), (1 - held, held), kind)
        self.d.execute("delete from messages"); self.write(); approver.texts(self.d, DAY); self.assertEqual(self.act("back"), ""); self.assertEqual(approver.texts(self.d, DAY)["texts"], 0); self.assertEqual(self.m()["state"], "draft")
        self.assertEqual(self.act("approve"), ""); self.assertEqual(self.m()["note"], lemlist.WAITS); self.act("save", sigSubject="My new core system"); self.assertEqual(approver.texts(self.d, DAY)["texts"], 0)

    def test_only_so_many_in_a_week(self):
        with mock.patch.dict(approver.CFG, people_per_week=0): r = approver.people(self.d, DAY); self.assertEqual((r["people"], r["wait for next week"], r["Ready by email"]), (0, 1, 1))

    def test_places_are_held_by_who_waits_and_who_was_written_to(self):
        line = json.dumps({"person": {"name": "Bo", "country": "Norway", "linkedin": "https://www.linkedin.com/in/bo"}, "country": "Norway"})
        for i in ("A2", "A3"): self.d.execute("insert or ignore into accounts(id, name) values (?, ?)", (i, i)); self.d.execute("insert into outreach(account_id, state, score, person, line) values (?, 'Ready', 99, 'X', ?)", (i, line))
        ask = lambda: approver.people(self.d, DAY)
        with mock.patch.dict(approver.CFG, people_per_week=1, linkedin_per_week=1):
            self.assertEqual(ask()["people"], 2); self.d.execute("update decisions set at = '2026-11-01 10:00:00'")
            self.assertEqual((ask()["people"], ask()["wait for next week"]), (0, 1))                       # approved long ago, but nobody wrote: the place is still taken
            self.d.execute("insert into messages(account_id, person, route, state, sent_at) values ('A2', 'X', 'linkedin', 'by hand', ?)", (DAY.isoformat(),)); self.assertEqual(ask()["people"], 0)
            self.d.execute("update messages set sent_at = '2026-11-02'"); self.assertEqual(ask()["people"], 1)                       # written to more than a week ago
            self.d.execute("insert into messages(account_id, person, route, state, note) values ('A3', 'X', 'linkedin', 'old', ?)", (writer.TOO_LONG,))
            self.d.execute("insert or ignore into accounts(id, name) values ('A4', 'A4')"); self.d.execute("insert into outreach(account_id, state, score, person, line) values ('A4', 'Ready', 99, 'X', ?)", (line,)); self.assertEqual(ask()["people"], 1)

    def test_linkedin_has_no_limit_when_email_has_one(self):
        line = json.dumps({"person": {"name": "Bo", "country": "Norway", "linkedin": "https://www.linkedin.com/in/bo"}, "country": "Norway"})
        for n in range(50): self.d.execute("insert into outreach(account_id, state, score, person, line) values (?, 'Ready', 99, 'X', ?)", (f"L{n}", line))
        self.assertIsNone(approver.CFG["linkedin_per_week"])
        with mock.patch.dict(approver.CFG, people_per_week=0): r = approver.people(self.d, DAY); self.assertEqual((r["people"], r["by email"], r["wait for next week"]), (50, 0, 1))

    def test_linkedin_people_do_not_use_up_the_places_for_email(self):
        with mock.patch.dict(approver.CFG, people_per_week=1):
            self.d.execute("insert into outreach(account_id, state, score, person, line) values ('A2', 'Ready', 99, 'X', ?)", (json.dumps({"person": {"name": "Bo", "country": "Norway", "linkedin": "https://www.linkedin.com/in/bo"}, "country": "Norway"}),))
            r = approver.people(self.d, DAY); self.assertEqual((r["people"], r["by email"], r["Ready by LinkedIn only"]), (2, 1, 1))

    def test_the_click_pat_gave_counts_only_for_who_was_approved_before_it(self):
        approver.people(self.d, DAY); self.write(); self.d.execute("update decisions set at = '2026-12-30 00:20:00'")
        with mock.patch.dict(lemlist.CFG, clicked_until="2026-12-30 00:10:00"): approver.texts(self.d, DAY); self.assertEqual(self.m()["note"], lemlist.WAITS)
        with mock.patch.dict(lemlist.CFG, clicked_until="2026-12-30 00:26:00"): self.assertEqual(approver.texts(self.d, DAY)["clicked for lemlist"], 1); self.assertEqual((self.m()["state"], self.m()["note"]), ("approved", ""))

    def test_no_old_yes_counts_as_the_click(self):
        """Pat took it back on 1 January 2027: everybody waits for Add to lemlist."""
        self.assertEqual(json.loads((store.ROOT / "config" / "lemlist.json").read_text())["clicked_until"], "")
        approver.people(self.d, DAY); self.write(); self.d.execute("update decisions set at = '2026-12-29 10:00:00'")
        self.assertEqual(approver.texts(self.d, DAY)["clicked for lemlist"], 0); self.assertEqual(self.m()["note"], lemlist.WAITS)

    def test_approved_texts_about_a_reason_that_is_none_do_not_go_out(self):
        approver.people(self.d, DAY); self.write(); approver.texts(self.d, DAY); self.assertEqual(self.send(), "")
        self.d.execute("insert into signal_reviews(signal_id, answer) select id, 'not a real reason' from signals"); self.d.commit(); closer.run(self.d, DAY)
        api = Fake("running"); lemlist.run(self.d, DAY, api, {"LEMLIST_CAMPAIGNS": "modernise=cam_1"}); self.assertEqual((api.added, api.launched, self.m()["state"]), ([], [], "needs pat"))

    def test_the_log_says_why_lemlist_refused_and_shows_no_address(self):
        approver.people(self.d, DAY); self.write(); self.d.execute("update messages set state = 'needs pat', problems = ?", (json.dumps(['lemlist said no (400): Lead "bo@example.com" is in another campaign', "Too long"]),))
        self.assertEqual(lemlist.said_no(self.d), {'lemlist said no (400): Lead "(address)" is in another campaign': 1})

    def test_texts_that_waited_too_long_are_not_paid_for_again(self):
        approver.people(self.d, DAY); self.write(); self.d.execute("update messages set made_at = '2026-12-01 10:00:00'"); self.assertEqual(self.write()["written"], 0); self.assertEqual((self.asked, self.m()["state"]), ([], "old"))

    def test_it_can_be_switched_off(self):
        with mock.patch.dict(approver.CFG, people=False, texts=False): self.assertEqual((approver.people(self.d), approver.texts(self.d)), ({"people": "off"}, {"texts": "off"}))


class Fake:
    """lemlist. It has one way in, 'add', and one way out, 'launch', and counts both."""
    def __init__(self, status="paused", steps=None, auto=False, **data):
        self.status, self.data, self.added, self.auto, self.launched, self.says = status, data, [], auto, [], ("done", "")
        self.steps = steps or "{{sigSubject}} {{sigBody1}} {{sigBody2}} {{sigBody3}} {{sigBody4}} {{sigBody5}} {{unsubscribeUrl}}"
    def get(self, path, **k):
        x = {"campaigns": [{"_id": "cam_1", "name": "One", "status": self.status}], "campaigns/cam_1": {"status": self.status, **({"autoReview": True} if self.auto else {})}, "campaigns/cam_1/sequences": {"steps": [self.steps]}}.get(path) or self.data.get(k.get("type") or path, [])
        if isinstance(x, Exception): raise x
        return x[k["offset"]:k["offset"] + k["limit"]] if "offset" in k else x
    def add(self, campaign, person, waits=False):
        self.added.append(person); self.waits = waits
        self.data.setdefault("leads", [{"_id": "lea_1", "isPaused": False, "status": "review", "campaign": {"id": campaign}, "variables": person}])
        if e := self.data.get("error"): raise e
        return {"_id": "lea_1", "campaignName": "One", **person}
    def launch(self, lead):
        self.launched.append(lead); return self.says


def said(i, text, mail="c1@northmoor.example", **k):
    return {"_id": i, "createdAt": "2026-12-28T09:00:00.000Z", "messagePreview": text, "leadEmail": mail, "leadFirstName": "Anna", "leadLastName": "Reed", "leadCompanyName": "Northmoor Bank", "campaignName": "One", "lead": {"variables": {"linkedinUrl": "https://www.linkedin.com/in/c1"}}, **k}


class Adding(Base):
    ENV = {"LEMLIST_CAMPAIGNS": "modernise=cam_1"}
    def setUp(self):
        super().setUp(); self.write(); self.act("approve"); self.send()
        on = mock.patch.dict(lemlist.CFG, on=True); on.start(); self.addCleanup(on.stop)

    def go(self, api=None, today=DAY, env=None):
        self.api = api or Fake(); return lemlist.run(self.d, today, self.api, self.ENV if env is None else env)

    def test_a_person_in_another_campaign_is_not_added_and_the_page_names_it(self):
        api = Fake(error=ValueError("lemlist said no (409): Lead already in other campaign"), **{"v2/campaigns/cam_1/export/leads": [{"email": "C1@northmoor.example"}]})
        self.assertEqual(self.go(api)["refused"], 1); self.assertEqual(self.m()["state"], "needs pat")
        self.assertEqual(json.loads(self.m()["problems"]), ["lemlist said no (409): Lead already in other campaign: One (paused)"])
        self.assertEqual(lemlist.where(self.d, api), 0)                                # looked up once

    def test_refused_for_a_draft_that_blocks_nobody_gets_fresh_texts_and_another_try(self):
        no = "lemlist said no (409): Lead already in other campaign: "
        put = lambda *p: self.d.execute("update messages set state = 'needs pat', problems = ?", (json.dumps(list(p)),))
        with mock.patch.dict(guard.CFG, idle_drafts=["Old draft"]):
            for p in ([no + "Old draft (running)"], [no + "Old draft (draft), Two (draft)"], [no + "My Old draft (draft)"], [no + "Old draft (draft)", "Too long"], []):
                put(*p); self.assertEqual(lemlist.free(self.d), 0, p); self.assertEqual(self.m()["state"], "needs pat")
            put(no + "Old draft (draft)"); self.assertEqual(lemlist.free(self.d), 1); self.assertEqual((self.m()["state"], self.m()["problems"]), ("again", "[]"))
            self.assertTrue(guard.idle({"name": "Old draft", "status": "draft"})); self.assertFalse(guard.idle({"name": "Old draft", "status": "running"})); self.assertFalse(guard.idle({"name": "Old draft 2", "status": "draft"}))

    def test_off_means_off(self):
        with mock.patch.dict(lemlist.CFG, on=False): self.assertEqual(self.go()["adding people"], "off")
        self.assertEqual(self.go(env={})["adding people"], "off"); self.assertEqual(self.api.added, [])
        self.assertFalse(json.loads((store.ROOT / "config" / "pipedrive.json").read_text())["on"])

    def test_the_signal_chooses_the_campaign(self):
        self.assertEqual(set(lemlist.GROUP), set(company.score.CFG["kinds"]))
        self.assertEqual(lemlist.numbers("Capacity = cam_2, ai=cam_4,other=x,leader="), {"capacity": "cam_2", "ai": "cam_4"})
        r = self.go(env={"LEMLIST_CAMPAIGNS": "ai=cam_4"}); self.assertEqual((self.api.added, self.m()["state"]), ([], "approved")); self.assertIn("Replaces or builds a system", r["not adding"][0])

    def test_a_campaign_that_is_gone_does_not_stop_the_others(self):
        r = self.go(Fake(**{"campaigns/cam_9": RuntimeError("campaigns/cam_9 answered 404")}), env={"LEMLIST_CAMPAIGNS": "ai=cam_9,modernise=cam_1"})
        self.assertEqual((r["added"], r["campaigns"]["modernise"]), (1, "ready")); self.assertIn("404", r["campaigns"]["ai"])

    def test_an_approved_person_goes_in_once(self):
        r = self.go(); self.assertEqual((r["added"], r["campaigns"], r["shared"]), (1, {g: "ready" for g in ("modernise", "join", "rules")}, {"join": "modernise", "rules": "modernise"})); p = self.api.added[0]
        self.assertEqual((p["email"], p["firstName"]), ("c1@northmoor.example", "Anna")); self.assertIn("morning.<br><br>I'm Pat", p["sigBody1"])
        self.assertEqual((self.m()["state"], self.m()["lead_id"]), ("in lemlist", "lea_1"))
        self.assertEqual(self.d.execute("select state from outreach").fetchone()[0], "In lemlist"); self.assertEqual(self.d.execute("select state from talks").fetchone()[0], "In sequence")
        self.assertEqual(self.go()["added"], 0); self.assertEqual(self.api.added, [])

    def test_a_running_campaign_takes_new_people_too(self):
        r = self.go(Fake("running")); self.assertEqual((r["added"], r["campaigns"]["modernise"], self.m()["state"]), (1, "ready", "in lemlist"))

    def test_not_when_lemlist_would_write_at_once_or_the_campaign_is_over_or_lacks_our_fields(self):
        for api, why in ((Fake("running", auto=True), "auto-launch is on"), (Fake("ended"), "ended"), (Fake("errors"), "errors"), (Fake(""), "unknown state"), (Fake(steps="{{sigSubject}} {{unsubscribeUrl}}"), "sigBody1"), (Fake(steps="{{sigSubject}}{{sigBody1}}{{sigBody2}}{{sigBody3}}{{unsubscribeUrl}}"), "sigBody4"), (Fake(steps="{{sigSubject}}{{sigBody1}}{{sigBody2}}{{sigBody3}}{{sigBody4}}{{sigBody5}}"), "unsubscribe")):
            self.assertIn(why, self.go(api)["not adding"][0]); self.assertEqual(api.added, [])
        self.assertEqual(self.m()["state"], "approved")

    def test_a_set_from_before_with_three_emails_goes_back_to_pat(self):
        old = {k: v for k, v in GOOD.items() if k not in ("sigBody4", "sigBody5")}
        self.d.execute("update messages set fields = ?", (json.dumps(old),)); self.go()
        self.assertEqual((self.api.added, self.m()["state"]), ([], "needs pat")); self.assertIn("Email 4: is empty", self.m()["problems"])

    def test_everything_is_looked_at_once_more(self):
        self.go(Fake(**{"v2/unsubscribes/exports/variables": [{"value": "C1@northmoor.example"}]})); self.assertEqual(self.api.added, []); self.assertIn("block list", self.m()["problems"])

    def test_an_old_check_waits(self):
        self.d.execute("update company_checks set checked_at = '2026-12-26'"); self.assertEqual(self.go()["not ready"], 1); self.assertEqual((self.api.added, self.m()["state"]), ([], "approved"))

    def test_an_answer_comes_before_a_new_message(self):
        self.go(Fake(emailsReplied=[said("a1", "Thanks, we have our own team for this kind of work")])); self.assertEqual(self.api.added, [])
        self.assertEqual(self.d.execute("select state from outreach").fetchone()[0], "Wait")

    def test_no_clear_answer_is_never_tried_again(self):
        self.go(Fake(error=lemlist.Unsure("ReadTimeout"))); self.assertEqual((len(self.api.added), self.m()["state"]), (1, "sending"))
        self.go(); self.assertEqual(self.api.added, []); self.assertEqual(self.act("settle", there="yes"), ""); self.assertEqual(self.m()["state"], "in lemlist")

    def test_a_no_goes_back_to_pat(self):
        self.go(Fake(error=ValueError("lemlist said no (409): Lead already in other campaign"))); self.assertEqual((self.m()["state"], self.m()["approved_at"]), ("needs pat", "")); self.assertIn("other campaign", self.m()["problems"])

    def test_someone_who_only_waits_in_a_paused_wave_can_still_be_added(self):
        wave = "BUYING SIGNALS | 2-WAVE | W1"
        for status, others, waits in (("paused", [], True), ("running", [], False), ("paused", [("old", "Old", "ended")], False)):
            self.d.execute("delete from messages"); self.d.execute("delete from contacts"); self.d.execute("delete from talks"); closer.run(self.d, DAY); self.write(); self.act("approve"); self.send()
            api = Fake(**{"v2/campaigns/w/export/leads": [{"_id": "x", "email": "C1@northmoor.example"}]}); real = api.get
            for i, n, s in others: api.data[f"v2/campaigns/{i}/export/leads"] = [{"_id": "y", "email": "c1@northmoor.example"}]
            api.get = lambda path, **k: ([{"_id": i, "name": n, "status": s, "createdAt": "2026-12-01"} for i, n, s in [("cam_1", "One", "paused"), ("w", wave, status), *others]] if k["offset"] == 0 else []) if path == "campaigns" else real(path, **k)
            self.d.execute("delete from sending"); self.assertEqual(self.go(api)["added"], 1); self.assertEqual(api.waits, waits, (status, others))

    def test_nothing_is_limited(self):
        for f, keys in (("approve", ("people_per_week", "linkedin_per_week")), ("lemlist", ("per_run", "per_week")), ("ideas", ("plans_per_day", "most")), ("replies", ("sends_per_day", "drafts_per_day")), ("find_people", ("searches_per_day",))):
            cfg = json.loads((store.ROOT / "config" / f"{f}.json").read_text())
            for k in keys: self.assertIsNone(cfg[k], k)
        self.assertEqual((limits.most(None) > 10 ** 6, limits.most(0), limits.said("all") == limits.NONE, limits.said("", 200), limits.said("0", 200)), (True, 0, True, 200, 0))

    def test_the_stop_line_only_warns(self):
        sent = [{"_id": f"s{n}", "campaignId": "cam_1", "createdAt": "2026-12-20T09:00:00.000Z", "sendUserEmail": "pat@mail.example"} for n in range(60)]
        self.assertEqual(self.go(Fake(emailsSent=sent, emailsBounced=[{**s, "_id": "b" + s["_id"]} for s in sent[:2]]))["added"], 1)
        self.assertTrue(dashboard.view("results", dashboard.collect(self.d, DAY, {}), {})["sending"][0]["over"])

    @mock.patch.dict(lemlist.CFG, stop_blocks=True)
    def test_the_stop_line(self):
        sent = [{"_id": f"s{n}", "campaignId": "cam_1", "createdAt": "2026-12-20T09:00:00.000Z", "sendUserEmail": "pat@mail.example"} for n in range(60)]
        r = self.go(Fake(emailsSent=sent, emailsBounced=[{**s, "_id": "b" + s["_id"]} for s in sent[:2]])); self.assertIn("stop line", r["not adding"][0]); self.assertEqual(self.api.added, [])

    @mock.patch.dict(lemlist.CFG, stop_blocks=True)
    def test_a_mailbox_over_the_stop_line_stops_its_campaigns(self):
        """The mailbox got its bad numbers in another campaign."""
        sent = [{"_id": f"s{n}", "campaignId": "other", "createdAt": "2026-12-20T09:00:00.000Z", "sendUserEmail": "Bad@mail.example"} for n in range(60)]
        bad = {"emailsSent": sent, "emailsBounced": [{**s, "_id": "b" + s["_id"]} for s in sent[:2]]}
        for senders, added in (([{"email": "bad@mail.example"}], 0), ([{"id": "u", "mailboxes": [{"email": "ok@mail.example"}, {"email": "bad@mail.example"}]}], 0), ([], 0), ([{"email": "ok@mail.example"}], 1)):
            api = Fake(**bad); real = api.get
            api.get = lambda path, **k: {"status": "paused", "senders": senders} if path == "campaigns/cam_1" else real(path, **k)
            r = self.go(api); self.assertEqual((len(api.added), r["added"]), (added, added), senders)
            if not added: self.assertIn("bad@mail.example", r["not adding"][0]); self.assertEqual(self.m()["state"], "approved")

    def test_no_more_than_the_week_allows(self):
        with mock.patch.dict(lemlist.CFG, per_week=0): self.assertEqual(self.go()["added"], 0)

    def test_when_lemlist_does_not_answer_nobody_is_added(self):
        self.assertIn("failed", self.go(Fake(emailsReplied=RuntimeError("activities answered 500")))["lemlist"]); self.assertEqual(self.api.added, [])

    def sent(self): r = self.d.execute("select state, say from launches").fetchone(); return tuple(r) if r else None
    def step(self): return next(p["step"] for c in dashboard.view("sequences", dashboard.collect(self.d, DAY, {}), {})["campaigns"] for p in c["people"])

    def test_send_adds_and_launches_in_a_running_campaign_and_only_once(self):
        r = self.go(Fake("running")); self.assertEqual((r["added"], r["launched"], self.api.launched, self.sent(), self.step()), (1, 1, ["lea_1"], ("done", ""), "soon"))
        self.assertNotIn("launched", self.go(Fake("running"))); self.assertEqual(self.api.launched, [])

    def test_nobody_is_launched_without_the_button(self):
        self.d.execute("delete from launches"); self.assertEqual(self.go(Fake("running"))["added"], 1); self.assertEqual((self.api.launched, self.step()), ([], "launch"))

    def test_the_launch_can_be_switched_off(self):
        with mock.patch.dict(lemlist.CFG, send_launches=False): self.assertEqual(self.go(Fake("running"))["added"], 1); self.assertEqual(self.api.launched, [])

    def test_a_campaign_that_does_not_run_yet_gets_its_launch_later(self):
        api = Fake("draft"); r = self.go(api); self.assertEqual((r["added"], r["wait for their launch"], api.launched, self.step()), (1, 1, [], "launch")); self.assertIn("Start it in lemlist", self.sent()[1])
        api.status = "running"; self.assertEqual(self.go(api)["launched"], 1); self.assertEqual((api.launched, self.step()), (["lea_1"], "soon"))

    def test_a_press_from_too_long_ago_launches_nobody(self):
        api = Fake("draft"); self.go(api); api.status = "running"; self.d.execute("update launches set asked_at = '2026-12-10 09:00:00'"); self.go(api); self.assertEqual((api.launched, self.sent()[0]), ([], "no"))

    def test_whatever_changed_between_the_press_and_the_launch_stops_it(self):
        later = {"skip": ("update decisions set decision = 'skip'", "said no"), "answer": ("insert into replies(id, account_id, at, kind) values ('r', 'A1', '2099-01-01 09:00:00', 'no')", "answered"), "client": ("insert into contacts(account_id, kind) values ('A1', 'client')", "client"),
                 "block": ("insert into blocks(kind, value) values ('email', 'c1@northmoor.example')", "must not"), "profile": ("insert into blocks(kind, value) values ('linkedin', 'c1')", "must not"), "never": ("update people set may_write = 'no'", "must not"), "lead": ("update messages set lead_id = ''", "which entry"),
                 "ask": ("insert into contacts(account_id, kind, what) values ('A1', 'ask first', 'We worked with them before')", "worked with them"), **{s: (f"update talks set state = '{s}', by_who = 'Pat', next_at = '2099-01-01'", why) for s, why in (("Never again", "stay away"), ("Meeting set", "meeting is set"), ("Talking", "answered us"), ("Resting", "resting until"))}}
        for name, (sql, why) in later.items():
            with self.subTest(name):
                self.setUp(); api = Fake("draft"); self.go(api); self.assertEqual(self.sent()[0], "asked"); self.d.execute(sql)
                n = lemlist.launch(self.d, setattr(api, "status", "running") or api, {"modernise": "cam_1"}, DAY); self.assertEqual((n["not launched"], api.launched, self.sent()[0]), (1, [], "no")); self.assertIn(why, self.sent()[1])
        self.setUp(); api = Fake("draft"); self.go(api); api.status, api.data["v2/unsubscribes/exports/variables"] = "running", [{"value": "@Northmoor.example"}]
        lemlist.launch(self.d, api, {"modernise": "cam_1"}, DAY); self.assertEqual(api.launched, [])

    def test_only_the_texts_that_were_sent_are_launched(self):
        for change in ({"variables": {"sigSubject": "An old subject"}}, {"variables": {}}, {"isPaused": True}, {"campaign": {"id": "cam_7"}}, {"_id": "lea_2"}):
            with self.subTest(change):
                self.setUp(); api = Fake("draft"); self.go(api); lead = api.data["leads"][0]; api.status = "running"
                api.data["leads"] = [{**lead, **change, **({"variables": {**lead["variables"], **change["variables"]} if change["variables"] else {}} if "variables" in change else {})}]
                self.go(api); self.assertEqual((api.launched, self.sent()[0]), ([], "no"))
        self.setUp(); api = Fake("draft"); self.go(api); lead = api.data["leads"][0]; api.status = "running"          # another way to write the same line break is no difference
        api.data["leads"] = [{**lead, "variables": {k: v.replace("<br>", "<br />") for k, v in lead["variables"].items()}}]; self.go(api); self.assertEqual(api.launched, ["lea_1"])

    def test_texts_that_were_approved_again_need_a_new_press(self):
        self.setUp(); self.assertEqual(self.act("back"), ""); self.act("approve"); self.d.execute("update messages set approved_at = '2099-01-01 09:00:00', note = ''"); self.go(Fake("running"))
        self.assertEqual((len(self.api.added), self.api.launched), (1, []))

    def test_a_stop_line_or_an_unclear_answer_waits_and_is_tried_again(self):
        api = Fake("running"); api.says = ("wait", "lemlist gave no clear answer (ReadTimeout)"); self.go(api); self.assertEqual((self.sent()[0], self.step()), ("asked", "launch"))
        api.steps = "nothing"; self.go(api); self.assertEqual(len(api.launched), 1); self.assertIn("does not use", self.sent()[1])
        api.steps, api.says = Fake().steps, ("done", ""); self.go(api); self.assertEqual(self.sent(), ("done", ""))

    def test_send_takes_only_the_people_whom_the_page_showed(self):
        self.setUp(); self.act("back"); self.act("approve"); seen = str(self.m()["approved_at"]); self.d.execute("delete from launches")
        for k in ({"until": ""}, {"until": "2020-01-01"}, {"until": seen, "n": "0"}): self.assertIn("Nobody was sent", self.send(**k)); self.assertEqual((self.m()["note"], self.sent()), (lemlist.WAITS, None))
        self.assertEqual(self.send(until=seen, n="1"), ""); self.assertEqual(self.sent(), ("asked", ""))

    def test_what_lemlist_says_to_a_launch(self):
        door = lemlist.Door("https://x.example/"); seen = []
        def says(code, body): door.s.request = lambda how, url, **k: seen.append((how, url)) or mock.Mock(status_code=code, text=json.dumps(body), json=lambda: body); return door.launch("lea_1")[0]
        self.assertEqual([says(200, {"ok": True, "launched": 1}), says(200, {"ok": True, "launched": 0}), says(400, {"error": "CAMPAIGN_LEAD_REVIEW_LEAD_ALREADY_REVIEWED"}), says(400, {"error": "CAMPAIGN_LEAD_REVIEW_LEAD_PAUSED"}), says(400, {"error": "CAMPAIGN_LEAD_REVIEW_LEAD_NOT_SCANNED"}), says(500, {}), says(401, [])], ["done", "wait", "done", "no", "wait", "wait", "wait"])
        self.assertEqual(set(seen), {("POST", "https://x.example/leads/review/lea_1")})
        door.s.request = mock.Mock(side_effect=requests.ConnectionError()); self.assertEqual(door.launch("lea_1")[0], "wait")

    def test_the_door_adds_to_a_campaign(self):
        door, seen = lemlist.Door("https://x.example/"), []
        door.s.request = lambda how, url, **k: seen.append((how, url, k["params"])) or mock.Mock(status_code=200, json=lambda: {})
        door.add("cam_1", {}); self.assertEqual(seen, [("POST", "https://x.example/campaigns/cam_1/leads/", {"deduplicate": "true", "updateStrategy": "overwriteIgnoreEmpty"})])
        door.add("cam_1", {}, True); self.assertEqual(seen[1][2]["deduplicate"], "false")
        door.s.request = lambda *a, **k: mock.Mock(status_code=502)
        with self.assertRaises(lemlist.Unsure): door.add("cam_1", {})


class Campaigns(Base):
    def setUp(self):
        super().setUp()
        ev = lambda i, lead, day, **k: {"_id": i, "campaignId": k.pop("c", "run"), "leadId": lead, "createdAt": f"2026-12-{day}T09:00:00.000Z", "sendUserEmail": "pat@mail.example", **k}
        lead = lambda i, name, **k: {"_id": i, "firstName": name, "lastName": "Reed", "email": f"{name.lower()}@northmoor.example", "companyName": "Northmoor Bank", "jobTitle": "CTO", **k}
        camp = lambda i, status, name="": {"_id": i, "name": name or i, "status": status, "createdAt": "2026-12-01T00:00:00Z"}
        self.api = Fake(**{"v2/campaigns/run/export/leads": [lead("l1", "Anna"), lead("l2", "Bo"), lead("l3", "Cy")], "v2/campaigns/end/export/leads": [lead("l4", "Di")],
            "emailsSent": [ev("s1", "l1", 10, sequenceStep=0, subject="Your core system"), ev("s2", "l1", 14, sequenceStep=1, subject=""), ev("s3", "l2", 10, sequenceStep=0, subject="Your core system")], "emailsOpened": [ev("o1", "l1", 11, sequenceStep=0), ev("o2", "l1", 11, sequenceStep=0)],
            "emailsReplied": [ev("r1", "l1", 15, sequenceStep=1, messagePreview="Hi Pat,")], "emailsUnsubscribed": [ev("u1", "l2", 12)], "entityUnsubscribed": [ev("u2", "l2", 12)]})
        real = self.api.get
        self.api.get = lambda path, **k: ([camp("run", "running"), camp("end", "ended"), camp("draft", "draft"), camp("test", "ended", "TEST ONLY x")] if k["offset"] == 0 else []) if path == "campaigns" else real(path, **k)
        self.r = lemlist.run(self.d, DAY, self.api, {})

    def view(self, **q): return dashboard.view("campaigns", dashboard.collect(self.d, DAY, {}), q)

    def test_running_and_stopped_only(self):
        v = self.view(); self.assertEqual(([c["id"] for c in v["campaigns"]], self.r["people in campaigns"]), (["run", "end"], 4))
        self.assertEqual({k: v["campaigns"][0][k] for k in ("people", "sent", "mails", "opened", "answered", "stopped", "bounced")}, {"people": 3, "sent": 2, "mails": 3, "opened": 1, "answered": 1, "stopped": 1, "bounced": 0})

    def test_one_box_goes_and_the_others_stay(self):
        self.d.execute("delete from messages")
        for n, kind in enumerate(("product", "hands", "money")): self.d.execute("insert into accounts(id, name, country) values (?, ?, '')", (f"B{n}", f"Firm {n}")); self.d.execute("insert into messages(account_id, person, signal_id, kind, route, state, approved_at, note) values (?, ?, 'S', ?, 'email', 'approved', '2026-12-28', ?)", (f"B{n}", f"P{n}", kind, lemlist.WAITS))
        for n in range(3): self.person(f"P{n}"); self.d.execute("insert into outreach(account_id, state, person, score, line) values (?, 'Ready', ?, 50, '{}')", (f"B{n}", f"P{n}"))
        self.assertTrue(desk.act(self.d, {"do": "push", "box": "nothing", "until": "9"}, DAY)[0]); self.assertEqual(desk.act(self.d, {"do": "push", "box": "growth", "until": "9"}, DAY)[0], "")
        self.assertEqual([r[0] for r in self.d.execute("select kind from messages where note = '' order by kind")], ["money", "product"]); self.assertTrue(desk.act(self.d, {"do": "push", "box": "growth", "until": "9"}, DAY)[0])

    SIGN = '<div style="color:#000000"><b>Pat Example</b><br><a href="https://codest.example/">codest.example</a></div>'

    def test_the_signature_comes_from_the_running_campaign_until_pat_saves_his_own(self):
        saved = lambda: {r[0]: r[1] for r in self.d.execute("select name, value from settings where name not like 'lines%'")}
        step = lambda text: {"seq_1": {"steps": [{"type": "email", "message": text}, {"type": "linkedinSend", "message": "Best, no"}]}}
        self.assertEqual(saved(), {})
        for bad in ("Hi,<br>Best,<br>{{signature}}", f"Hi,<br>Best,<br>{self.SIGN}<a href='{{{{unsubscribeUrl}}}}'>x</a>", "Hi there", "Best,"):       # a field that only lemlist can fill is no signature
            self.api.data["campaigns/run/sequences"] = step(bad); self.assertFalse(lemlist.signed(self.d, self.api), bad)
        self.api.data["campaigns/run/sequences"] = step(f"<p>Hi {{{{firstName}}}},</p><p>Best,</p><p><br></p>{self.SIGN}")
        self.assertTrue(lemlist.signed(self.d, self.api)); self.assertEqual((saved()["signature"], saved()["footer"]), (self.SIGN, self.SIGN))
        self.assertEqual(dashboard.collect(self.d, DAY, {})["signature"], self.SIGN)
        desk.act(self.d, {"do": "signature", "html": "<b>My own signature</b>"}, DAY); desk.act(self.d, {"do": "footer", "footer": ""}, DAY)
        self.assertFalse(lemlist.signed(self.d, self.api)); self.assertEqual((saved()["signature"], saved()["footer"]), ("<b>My own signature</b>", ""))

    def test_a_box_without_its_own_campaign_uses_the_next_best_one(self):
        every, shared = lemlist.filled({"modernise": "cam_1", "capacity": "cam_2", "join": "cam_9"})
        self.assertEqual((every["join"], every["rules"], every["outside"], shared), ("cam_9", "cam_1", "cam_2", {"rules": "modernise", "outside": "capacity", "growth": "capacity"})); self.assertNotIn("ai", every)

    def test_every_reason_has_its_way_of_writing_and_purchasing_has_its_own(self):
        for k in message.BOXES: self.assertTrue(message.play(k, "")["we"] and len(message.play(k, "")["jobs_like"]) > 1, k)
        self.assertEqual(message.play("system", "Procurement & Vendor Management"), message.CFG["plays"]["supplier"])
        for p in message.CFG["plays"].values(): self.assertFalse([say for rx, say in message.NEVER + message.AVOID for x in (p["we"], *p["jobs_like"]) if rx.search(x)])

    def test_the_log_shows_counts_and_no_people(self):
        t = dashboard.totals(self.d); self.assertEqual((t[0][0], t[0][1]["people"], t[0][1]["answered"]), ("run (running)", 3, 1)); self.assertNotIn("Anna", str(t))

    def test_one_campaign_email_by_email_and_every_person(self):
        v = self.view(id="run"); self.assertEqual([(s["step"], s["subject"], s["sent"], s["opened"], s["answered"]) for s in v["steps"]], [(1, "Your core system", 2, 1, 0), (2, "", 1, 0, 1)])
        self.assertEqual({p["name"]: p["result"] for p in v["list"]["rows"]}, {"Anna Reed": "answered", "Bo Reed": "stopped", "Cy Reed": "waiting"})
        self.assertEqual([e["what"] for e in v["list"]["rows"][0]["events"]], ["sent", "opened", "opened", "sent", "answered"]); self.assertEqual(v["list"]["rows"][0]["account"], "A1")
        self.assertEqual([p["name"] for p in self.view(id="run", result="stopped")["list"]["rows"]], ["Bo Reed"]); self.assertEqual(self.view(id="nothing")["list"]["found"], 4)

    def test_the_whole_answer_when_pat_pasted_it(self):
        desk.act(self.d, {"do": "reply", "id": "r1", "text": "Hi Pat, call me on Monday please."}, DAY)
        self.assertEqual(self.view(id="run")["list"]["rows"][0]["events"][-1]["words"], "Hi Pat, call me on Monday please.")

    def test_a_person_who_stops_counts_once_for_the_stop_line(self):
        self.assertEqual(self.d.execute("select sent, stopped from sending where kind = 'campaign' and value = 'run'").fetchone()[1], 1)

    def test_it_is_read_every_few_hours_and_at_once_when_the_page_is_empty(self):
        self.assertNotIn("people in campaigns", lemlist.run(self.d, DAY, self.api, {}))
        self.d.execute("delete from campaign_people"); self.d.execute("delete from campaigns"); self.assertEqual(lemlist.run(self.d, DAY, self.api, {})["people in campaigns"], 4)

    def test_when_lemlist_breaks_off_the_old_numbers_stay(self):
        self.d.execute("update sending set at = '2026-12-28 01:00:00'"); self.api.data["v2/campaigns/end/export/leads"] = RuntimeError("answered 500")
        self.assertIn("failed", lemlist.run(self.d, DAY, self.api, {})["lemlist"]); self.assertEqual(len(self.view()["campaigns"]), 2)


class Answering(Base):
    def go(self, *replies): return lemlist.run(self.d, DAY, Fake(emailsReplied=list(replies)), {})
    def state(self): r = self.d.execute("select state, next_at from talks").fetchone(); return tuple(r) if r else None

    def test_kinds_in_several_languages(self):
        for text, kind in {"Please remove me from this list": "stop", "Bitte entfernen Sie mich": "stop", "Proszę o usunięcie moich danych z bazy": "stop", "I am out of office until 4 January": "away", "Happy to talk next week, does Tuesday work?": "meeting", "Can you share your rates by role please": "rates",
                           "Please register on our supplier portal first": "way in", "I'm not the right person, please contact Bo": "colleague", "We already have preferred suppliers for this": "covered", "Not now, maybe next year when budgets open": "later", "Thanks but we are not interested": "no", "What exactly do you offer to banks?": "question", "Mamy już dostawców w tym obszarze": "covered"}.items():
            self.assertEqual(talks.sort(text), kind, text)

    def test_the_signature_does_not_count_and_a_thank_you_is_not_the_end(self):
        no = "Hi Pat,\n\nThank you for reaching out. At the moment we are not looking to progress any discussions in this area.\n\n"
        for bye in ("Many thanks\nKim", "Many thanks Kim", "Thanks,", "Best, Kim Vale", "Kind regards"):
            text = f"{no}{bye}\n\nKim Vale\nSourcing Manager\nFor more information visit our page. Any questions?"
            self.assertEqual(talks.sort(talks.body(text), True), "later", bye); self.assertEqual(talks.gist(text), "At the moment we are not looking to progress any discussions in this area.")
        for line in ("Thanks for your mail.", "Thanks, not interested", "Thanks but no", "Best would be Tuesday"): self.assertFalse(talks.goodbye(line), line)
        self.assertEqual(talks.sort(talks.body("Hi Pat,\nThanks for your mail.\nWe are not interested."), True), "no")
        self.assertEqual((talks.gist("not interested thanks"), talks.gist("Hi,")), ("not interested thanks", "Hi,"))

    def test_a_few_words_are_not_an_answer(self):
        for t in ("Hi,", "", "Hello Pat,", "No thanks"): self.assertEqual(talks.sort(t), "read", t)
        self.assertEqual(talks.sort("No thanks", True), "no")

    def test_our_own_words_below_do_not_count(self):
        self.assertEqual(talks.sort("What do you charge for a senior developer? What rates?\n\nOn Mon, 28 Dec 2026 at 09:00 Pat wrote:\n> unsubscribe", True), "rates")

    def test_any_answer_stops_the_whole_company(self):
        self.assertEqual(self.go(said("a1", "Hi,"))["answers"], 1); self.assertEqual(self.state()[0], "Talking"); company.refresh(self.d, "A1", DAY)
        self.assertEqual(self.d.execute("select state from outreach").fetchone()[0], "Ask first"); self.assertNotIn("answers", self.go(said("a1", "Hi,")))

    def test_stop_blocks_the_person(self):
        self.go(said("a1", "Please remove me from your list")); self.assertEqual({tuple(r) for r in self.d.execute("select kind, value from blocks")}, {("email", "c1@northmoor.example"), ("linkedin", "c1")})
        desk.act(self.d, {"do": "reply", "id": "a1", "kind": "question"}, DAY); self.assertEqual(self.d.execute("select count(*) from blocks").fetchone()[0], 0); self.assertEqual(self.state()[0], "Talking")

    def test_out_of_office_changes_nothing(self):
        self.go(said("a1", "Automatic reply: I am out of office")); self.assertIsNone(self.state())

    def test_the_whole_text_is_sorted_again(self):
        self.go(said("a1", "Hi,")); desk.act(self.d, {"do": "reply", "id": "a1", "kind": "read", "text": "Hi,\nwe have an own team for that."}, DAY)
        self.assertEqual(self.d.execute("select kind from replies").fetchone()[0], "covered"); self.assertEqual(self.state(), ("Resting", (DAY + dt.timedelta(days=180)).isoformat()))

    def test_a_rest_ends_on_its_date(self):
        t = {"state": "Resting", "next_at": "2027-01-10", "why": ""}
        self.assertEqual(talks.holds(t, DAY)[0], "Wait"); self.assertIsNone(talks.holds(t, dt.date(2027, 1, 10)))

    def test_only_a_date_that_pat_chose_is_due(self):
        """The start page said '18 dates are due, you wanted to come back to them'. The rules had set all 18, and every answer was done."""
        late = DAY + dt.timedelta(days=40); look = lambda: [(t["due"], t["quiet"]) for t in dashboard.work(self.d, late)["talks"]]
        self.go(said("a1", "What exactly do you offer to banks?")); self.assertEqual((self.state()[0], look()), ("Talking", [(False, True)]))
        desk.act(self.d, {"do": "talk", "account": "A1", "state": "Talking", "next_at": late.isoformat()}, DAY); self.assertEqual(look(), [(True, False)])
        self.assertEqual(talks.due({"state": "Talking", "next_at": late.isoformat(), "by_who": "Pat"}, DAY), "")
        for state in ("In sequence", "Resting"): self.assertEqual(talks.due({"state": state, "next_at": DAY.isoformat(), "by_who": "rules"}, late), "", state)       # the engine goes on by itself

    def test_silence_becomes_a_rest(self):
        talks.put(self.d, "A1", "In sequence", DAY); self.go(); self.assertEqual(self.state()[0], "In sequence")
        talks.tick(self.d, DAY + dt.timedelta(days=31)); self.assertEqual(self.state()[0], "Resting")

    def test_never_again_stays(self):
        desk.act(self.d, {"do": "talk", "account": "A1", "state": "Never again"}, DAY); self.go(said("a1", "What exactly do you offer to banks?")); self.assertEqual(self.state()[0], "Never again")


def mail(i, kind, text, at="2026-12-28T09:00:00.000Z"): return {"_id": i, "type": kind, "createdAt": at, "subject": "Re: Core", "message": text, "sendUserId": "usr_1", "sendUserEmail": "pat@mail.example", "sendUserMailboxId": "usm_1"}


class Conversation(Base):
    """lemlist's list of answers holds only the first line. The whole conversation comes from its inbox."""
    def go(self, thread, *replies, today=DAY):
        api = Fake(emailsReplied=[{**r, "contactId": "ctc_1"} for r in replies or [said("a1", "Hi,")]], **{"inbox/ctc_1": thread if isinstance(thread, Exception) else {"data": thread}}); return lemlist.run(self.d, today, api, {})
    def reply(self, i="a1"): return dict(self.d.execute("select * from replies where id = ?", (i,)).fetchone())

    def test_a_stop_below_the_greeting_is_found(self):
        self.go([mail("a1", "emailsReplied", "<div>Hi,</div><div><br></div><div>We plan nothing here. Kindly take me off your list.</div><div class='gmail_quote'>On Mon Pat wrote: rates?</div>"), mail("u1", "emailsSent", "<p>Hi Anna,</p><p>One question.</p><p>Best,</p><p>Pat, unsubscribe here</p>", "2026-12-27T09:00:00.000Z"), mail("o1", "emailsOpened", "")])
        r = self.reply(); self.assertEqual((r["kind"], r["text"], r["state"]), ("stop", "Hi,\n\nWe plan nothing here. Kindly take me off your list.", "open"))
        self.assertIn(("email", "c1@northmoor.example"), {tuple(x) for x in self.d.execute("select kind, value from blocks")})
        t = dashboard.view("conversations", dashboard.collect(self.d, DAY, {}), {})["replies"][0]["thread"]; self.assertEqual([(m["side"], m["text"]) for m in t], [("us", "Hi Anna,\n\nOne question."), ("them", r["text"])])

    def test_an_answer_given_in_lemlist_closes_it_and_a_new_one_opens_again(self):
        first, ours = mail("a1", "emailsReplied", "What exactly do you offer to banks?"), mail("u1", "emailsSent", "Hi Anna, this.", "2026-12-28T10:00:00.000Z")
        self.go([first]); self.assertEqual((self.reply()["state"], self.reply()["kind"]), ("open", "question")); self.go([first, ours]); self.assertEqual((self.reply()["state"], self.reply()["note"]), ("done", "Answered in lemlist"))
        self.go([first, ours, mail("a2", "emailsReplied", "Thanks, we are not interested.", "2026-12-28T11:00:00.000Z")], said("a1", "What"), said("a2", "Thanks,", createdAt="2026-12-28T11:00:00.000Z")); self.assertEqual((self.reply("a2")["state"], self.reply("a2")["kind"], self.reply()["state"]), ("open", "no", "done"))
        self.assertEqual(self.d.execute("select state from talks").fetchone()[0], "Resting")

    def test_what_pat_chose_stays_and_a_conversation_that_cannot_be_read_stops_nothing(self):
        self.assertEqual(self.go(RuntimeError("answered 500"))["conversations not read"], 1); self.assertEqual(self.reply()["kind"], "read")
        desk.act(self.d, {"do": "reply", "id": "a1", "kind": "later"}, DAY); self.go([mail("a1", "emailsReplied", "Please remove me")]); self.assertEqual(self.reply()["kind"], "later")

    def test_an_open_answer_is_sorted_again_when_the_rules_got_better(self):
        text = "At the moment we are not looking into this."
        for chosen, state in ((False, "Resting"), (True, "Talking")):                  # what Pat chose for the company stays
            self.d.execute("delete from replies"); self.d.execute("delete from talks"); self.go([mail("a1", "emailsReplied", text)])
            self.d.execute("update replies set kind = 'question'"); self.d.execute("update talks set state = 'Talking', by_who = ?", ("Pat" if chosen else "rules",))
            self.go([mail("a1", "emailsReplied", text)]); self.assertEqual((self.reply()["kind"], self.d.execute("select state from talks").fetchone()[0]), ("later", state))
        self.d.execute("update replies set kind = 'question', state = 'done'"); self.go([mail("a1", "emailsReplied", text)]); self.assertEqual(self.reply()["kind"], "question")

    def test_an_older_answer_does_not_undo_a_later_one(self):
        old, new = mail("a1", "emailsReplied", "What exactly do you offer to banks?", "2026-11-20T09:00:00.000Z"), mail("a2", "emailsReplied", "Not interested, thanks.", "2026-12-28T09:00:00.000Z")
        self.go([old, new], said("a2", "Hi,")); self.go([old, new], said("a1", "Hi,", createdAt="2026-11-20T09:00:00.000Z"), said("a2", "Hi,")); self.assertEqual(self.d.execute("select state from talks").fetchone()[0], "Resting")

    def test_many_thanks_below_the_greeting_does_not_end_the_answer(self):
        rest = "Currently we are highly focused on preferred suppliers. In case we change this we might approach you again."
        for start in ("Dear Pat,\n\nMany thanks.", "Pat,\n\nThanks!", "Dear Pat,\n\nI read your mail to our team.\n\nThank you."):
            t = f"{start}\n\n{rest}\n\nKind regards,\n\nBo\n\nInternal"; self.assertEqual(talks.body(t), f"{start}\n\n{rest}", start); self.assertIn("preferred suppliers", talks.gist(t))
        self.go([mail("a1", "emailsReplied", f"<p>Dear Pat,</p><p>Many thanks.</p><p>{rest}</p><p>Kind regards,</p><p>Bo</p>")]); self.assertEqual(self.reply()["kind"], "covered")
        self.go([mail("a1", "emailsReplied", "<p>Dear Pat,</p><p>Many thanks.</p><p>Please take me off your list.</p><p>Bo</p>")]); self.assertEqual(self.reply()["kind"], "stop")
        self.assertEqual(talks.body("Dear Pat,\n\nWe have our own team.\n\nMany thanks\nBo Lind\nIf this reached you by mistake, do not contact us"), "Dear Pat,\n\nWe have our own team.")

    def test_their_email_keeps_its_fonts_and_nothing_that_could_run(self):
        page = ("<html><head><style>p.MsoNormal, li.MsoNormal {margin:0cm; font-size:10.0pt; font-family:\"Aptos\",sans-serif;}</style></head><body><div><p class=MsoNormal>Hi Pat,</p><p class=MsoNormal onclick='x()'>No need.</p>"
                "<p style='font-size:8pt;color:#888888;position:fixed;margin-left:-900px;background:url(https://x.example/a)'>Example Bank<br>Legal &lt;b&gt; lines</p><script>x()</script><img src='https://x.example/track.gif'><img src='cid:1' alt='Example Bank'><a href='javascript:x()'>one</a> <a href='https://bank.example'>two</a><p>&nbsp;</p></div>"
                "<div style='border-top:solid 1pt'><p class=MsoNormal><b>From:</b> Pat</p><p>rates?</p></div></body></html>")
        out = letter.theirs(page)
        for w in ("font-size:10.0pt", "Aptos", "font-size:8pt;color:#888888", "Legal &lt;b&gt; lines", "[Example Bank]", 'href="https://bank.example"'): self.assertIn(w, out)
        for w in ("script", "onclick", "position", "url", "-900", "<img", "track", "From:", "rates", "border-top"): self.assertNotIn(w, out)
        self.assertTrue(out.endswith("two</a></div>"), out[-60:])
        for bad in ("background:image-set('https://x' 1x)", "col\\6fr:red", "font-size:expression(1)", "color:red}a{b:c", "z-index:9"): self.assertNotIn("style", letter.theirs(f'<p style="{bad}">a</p>'), bad)
        self.assertEqual((letter.theirs("Only words"), letter.theirs("<p>" + "a" * 70000 + "</p>")), ("", ""))
        self.go([mail("a1", "emailsReplied", page), mail("u1", "emailsSent", "<p>Hi Anna,</p>", "2026-12-27T09:00:00.000Z")])
        self.assertEqual([(m["side"], m["page"]) for m in dashboard.view("conversations", dashboard.collect(self.d, DAY, {}), {})["replies"][0]["thread"]], [("us", ""), ("them", out)])

    def test_answers_are_ticked_off_and_come_back_with_undo(self):
        self.go([mail("a1", "emailsReplied", "Not interested, thanks.")]); self.d.execute("insert into replies(id, at) values ('a2', '2026-12-28')")
        see = lambda: {r[0]: (r[1], r[2]) for r in self.d.execute("select id, state, note from replies")}; tick = lambda **k: desk.act(self.d, {"do": "tick", **k}, DAY)
        self.d.execute("update replies set note = 'Call in May' where id = 'a2'")
        self.assertEqual(tick(ids="a1,a2"), ("", "/conversations")); self.assertEqual(see(), {"a1": ("done", "Ticked off"), "a2": ("done", "Call in May")})
        self.go([mail("a1", "emailsReplied", "Not interested, thanks.")]); self.assertEqual(see()["a1"][0], "done")                         # the next run does not open it again
        self.assertEqual(self.d.execute("select state from talks").fetchone()[0], "Resting")                                              # a tick changes nothing for the company
        tick(ids="a1", undo="1"); self.assertEqual(see()["a1"], ("open", "")); self.assertTrue(tick(ids="nobody")[0]); self.assertTrue(tick()[0])

    def test_finished_answers_have_their_own_tab_and_are_drawn_like_the_open_ones(self):
        page = (dashboard.HERE / "conversations.html").read_text(); done = page[page.index("// 2. answered"):page.index("// 3. meetings")]
        for w in ("reader(D.done", "...chat(r)", "$('p-answered')"): self.assertIn(w, done)
        self.assertNotIn("'table'", done)                                                 # in a table an open conversation squeezed the date to two letters a line
        self.assertIn('id="p-answered"', page); self.assertIn("reader(all, talk", page)

    def test_the_start_page_counts_everybody_in_lemlist_and_not_only_the_texts_from_here(self):
        sent, e = lambda *w: json.dumps([{"_id": f"e{n}", "what": x, "way": "", "at": "2026-12-20", "step": 1, "subject": "", "words": ""} for n, x in enumerate(w)]), "insert into campaign_people(campaign_id, lead_id, email, linkedin, events) values (?,?,?,?,?)"
        self.go([mail("a1", "emailsReplied", "Not interested, thanks.")])                    # the same person as 1 and 2
        self.d.execute("insert into campaigns(id, name, status) values ('x', 'One', 'running'), ('y', 'Two', 'paused')")
        self.d.executemany(e, [("x", "1", "C1@northmoor.example", "", sent("sent", "sent", "answered")), ("y", "2", "c1@northmoor.example", "https://www.linkedin.com/in/c1", sent("sent")), ("x", "3", "", "https://www.linkedin.com/in/c3/", sent("sent", "bounced")), ("x", "4", "c4@a.example", "", "[]"), ("y", "5", "c5@a.example", "", "[]")])
        self.d.execute("insert into replies(id, email, at, kind, state) values ('a2', 'gone@b.example', '2026-12-28', 'no', 'done'), ('a3', 'away@b.example', '2026-12-28', 'away', 'open')")      # one is in no campaign any more, one is out of office
        d = dashboard.collect(self.d, DAY, {}); v = dashboard.view("overview", d, {}); c = v["chain"]
        self.assertEqual({k: c[k] for k in ("sent", "answered", "messages", "bounced", "running", "next", "open")}, {"sent": 3, "answered": 2, "messages": 4, "bounced": 1, "running": 1, "next": 1, "open": 2})
        # two people at one company, one of them without our number, and one company that we know only from the address
        self.d.execute("update campaign_people set company = 'Northmoor Bank', account_id = 'A1' where lead_id = '1'"); self.d.execute("update campaign_people set company = 'NORTHMOOR BANK' where lead_id in ('2', '3')")
        c = dashboard.view("overview", dashboard.collect(self.d, DAY, {}), {})["chain"]; self.assertEqual((c["sent"], c["firms_sent"], c["answered"]), (3, 2, 2))
        self.d.execute("insert into replies(id, email, at, kind) values ('a4', 'c1@northmoor.example', '2026-12-29', 'no')"); self.assertEqual(dashboard.view("overview", dashboard.collect(self.d, DAY, {}), {})["chain"]["firms_sent"], 2)      # an answer without a company name
        self.assertEqual(sum(s["n"] for s in v["stages"]), len({r["account_id"] for r in d["rows"]})); self.assertEqual(v["base"]["checked"], len(d["lines"])); self.assertIn("Everything right now", dashboard.page("/", d))

    def test_the_list_of_answers_says_who_it_is_and_what_comes_next(self):
        self.go([mail("a1", "emailsReplied", "Not interested, thanks.")])
        self.d.execute("insert into campaigns(id, name) values ('x', 'One')"); self.d.execute("insert into campaign_people(campaign_id, lead_id, email, title, company) values ('x', 'l', 'C1@northmoor.example', 'Head of Payments', 'Northmoor')")
        r = dashboard.view("conversations", dashboard.collect(self.d, DAY, {}), {})["replies"][0]
        self.assertEqual((r["title"], r["country"], r["talk"], r["next_at"]), ("Head of Payments", "United Kingdom", "Resting", self.d.execute("select next_at from talks").fetchone()[0])); self.assertTrue(r["next_at"]); self.assertIn("linkedin.com/in/c1", r["linkedin"])

    def test_the_legal_lines_below_the_name_do_not_count(self):
        t = talks.letter("<p>We don&#8217;t outsource.</p><p>Best regards</p><p>Bo</p><p>If this reached you by mistake, do not contact us</p>"); self.assertEqual(talks.sort(talks.body(t), True), "covered")


class Meeting(Base):
    def test_from_the_answer_to_the_result(self):
        self.write(); self.act("approve"); self.send()
        with mock.patch.dict(lemlist.CFG, on=True): lemlist.run(self.d, DAY, Fake(), Adding.ENV)
        lemlist.run(self.d, DAY, Fake(emailsReplied=[said("a1", "Happy to talk, does Tuesday work for you?", createdAt="2026-12-30T09:00:00.000Z")]), {})
        self.assertEqual(desk.act(self.d, {"do": "meet", "account": "A1", "name": "Anna Reed", "day": "2027-01-05", "clock": "14:00 London"}, DAY)[0], "")
        d = dashboard.view("conversations", dashboard.collect(self.d, DAY, {}), {}); p = d["meetings"][0]["prep"]
        self.assertEqual((p["signal"], p["said"][0]["text"][:13]), (FACT, "Happy to talk")); self.assertIn("Hi Anna, see you tomorrow at 14:00 London", p["reminder"]); self.assertIn("Tuesday", d["meetings"][0]["log"])
        self.assertEqual(desk.act(self.d, {"do": "met", "id": "1", "state": "held", "notes": "Wants a scope", "next_at": "2027-01-12"}, DAY)[0], "")
        self.assertEqual(tuple(self.d.execute("select state, next_at from talks").fetchone()), ("After the meeting", "2027-01-12"))
        r = dashboard.work(self.d, DAY)["results"]; self.assertEqual(r["total"], {"sent": 1, "answered": 1, "open door": 1, "meeting": 1, "held": 1}); self.assertEqual(r["groups"]["Position"][0]["name"], "C-Level Technology")

    def test_no_date_no_meeting(self):
        self.assertTrue(desk.act(self.d, {"do": "meet", "account": "A1", "day": "soon"}, DAY)[0]); self.assertTrue(desk.act(self.d, {"do": "meet", "account": "A9", "day": "2027-01-05"}, DAY)[0])


class ByHand(Base):
    def test_linkedin_steps(self):
        self.d.execute("update people set country = 'Germany'"); closer.run(self.d, DAY); closer.decide(self.d, "A1", "C1", "approve", "")
        self.write({**GOOD, **{f: "" for f in message.CFG["email_fields"]}}); self.assertEqual(self.m()["route"], "linkedin")
        self.assertTrue(self.act("linkedin", step="invited")); self.assertEqual(self.act("approve"), "")
        with mock.patch.dict(lemlist.CFG, on=True): api = Fake(); lemlist.run(self.d, DAY, api, Adding.ENV); self.assertEqual(api.added, [])
        v = lambda: dashboard.view("messages", dashboard.collect(self.d, DAY, {}), {})["tabs"]["LinkedIn"]
        self.assertEqual(v(), 1); self.assertEqual(self.act("linkedin", step="invited"), ""); self.assertEqual((self.m()["state"], v()), ("by hand", 1))
        self.assertTrue(self.act("linkedin", step="invited")); self.assertEqual(self.act("linkedin", step="written"), ""); self.assertEqual(v(), 0)
        self.assertEqual(self.d.execute("select state from outreach").fetchone()[0], "Wait")


class Logging(Base):
    def go(self, api):
        from agents import crm
        with mock.patch.dict(crm.CFG, on=True): return crm.run(self.d, api, {})

    def test_one_lead_for_one_press(self):
        desk.act(self.d, {"do": "meet", "account": "A1", "name": "Anna Reed", "person": "C1", "day": "2027-01-05"}, DAY)
        api = mock.Mock(); api.find.side_effect = lambda what, *a: [{"id": 7}] if what == "organizations" else []; api.new.return_value = {"id": 9}
        self.assertEqual(self.go(api)["logged"], 0); desk.act(self.d, {"do": "met", "id": "1", "state": "booked", "log": "1"}, DAY)
        self.assertEqual(self.go(api)["logged"], 1); self.assertEqual([c.args[0] for c in api.new.call_args_list], ["api/v2/persons", "api/v1/leads", "api/v1/notes"]); self.assertEqual(self.go(api)["logged"], 0)

    def test_two_companies_with_one_name_stop_it(self):
        desk.act(self.d, {"do": "meet", "account": "A1", "name": "Anna Reed", "day": "2027-01-05"}, DAY); desk.act(self.d, {"do": "met", "id": "1", "state": "booked", "log": "1"}, DAY)
        api = mock.Mock(); api.find.return_value = [{"id": 1}, {"id": 2}]; self.assertEqual(self.go(api)["failed"], 1); api.new.assert_not_called()


if __name__ == "__main__":
    unittest.main()
