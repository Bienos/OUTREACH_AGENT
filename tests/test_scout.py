import datetime as dt
import json
import types
import unittest
from unittest import mock

import requests

from agents import approver, closer, inbox, matcher, scout
from engine import dashboard, facts, outreach

from .test_agents import db

NOW = dt.datetime(2026, 12, 29, 9, tzinfo=dt.timezone.utc)
DAY = NOW.date()
U = "https://paper.example/northmoor"
WORDS = "We will replace our core banking system by the end of next year, said Edda Vale."
TEXT = f"<p>Northmoor Bank has presented its plan for the coming years to its owners and staff.</p><p>{WORDS}</p>"
DATED = '<script type="application/ld+json">{"datePublished": "2026-12-20"}</script>' + TEXT
GOOD = {"useful": True, "company": "Northmoor Bank", "country": "United Kingdom", "signal": "Replacing an old system", "happened": "Northmoor Bank replaces its core banking system by the end of next year.",
        "exact_words": WORDS, "date": "", "still_open": False, "sells_software": False, "attack": False}


class Web:
    def __init__(self, pages): self.pages, self.asked = pages, []
    def allowed(self, url): return "closed" not in url
    def get(self, url):
        self.asked.append(url)
        return self.pages.get(url, "").encode(), types.SimpleNamespace(headers={"Content-Type": "text/html"}, encoding="utf8", url=url)


def claude(links=(U,), cost=0.0, **answers):
    """An invented Claude: each kind of question has its answer. A list is used up one by one."""
    answers = {"page": GOOD, "where": {"website": "", "pages": []}, "firm": {"people_words": "", "sector": "Other", "sector_words": "", "country": "", "country_words": ""}, **answers}
    def ask(system, content, want, key, bill, tools=None):
        ask.asked.append((system, content, tools)); bill.usd += cost; bill.n.update(input_tokens=100, output_tokens=10)
        if want is scout.PLACES: return {"pages": [{"company": "x", "link": x, "why": ""} for x in links]}
        a = answers[{id(scout.PAGE): "page", id(scout.WHERE): "where", id(scout.FIRM): "firm"}[id(want)]]
        if isinstance(a, Exception): raise a
        return a
    ask.asked = []
    return ask


def go(d, ask, web, **k): return scout.run(d, **{"budget": 30, "now": NOW, "ask": ask, "web": web, "key": "k", **k})


class Searching(unittest.TestCase):
    def test_a_proven_find_ends_as_an_approved_person_without_a_click(self):
        d = db(); self.assertEqual(go(d, claude(), Web({U: DATED}))["saved"], 1)
        matcher.Matcher(d, DAY).run(); web = Web({U: DATED}); inbox.confirm(d, web)
        self.assertEqual(tuple(d.execute("select account_id, signal, published from signals").fetchone()), ("A1", "Replacing an old system", "2026-12-20"))
        d.execute("insert into people(id, account_id, first, last, title, level, country, email, email_state) values ('P1','A1','Edda','Vale','Chief Technology Officer','C-Level','United Kingdom','edda@northmoor.example','Verified')")
        d.execute("insert into company_checks values ('A1', ?)", (DAY.isoformat(),)); d.commit(); closer.run(d, DAY)
        self.assertEqual(d.execute("select state from outreach").fetchone()[0], "Ready")
        self.assertEqual(approver.people(d, DAY)["people"], 1)

    def test_what_the_page_does_not_prove_is_not_kept(self):
        for change, why in (({"exact_words": "We will buy a completely new platform from outside."}, "words not on the page"), ({"company": "Eastmoor Bank"}, "company not on the page"), ({"company": "moor"}, "company not on the page"), ({"attack": True}, "about an attack"),
                            ({"sells_software": True}, "sells the same as we do"), ({"country": "Other"}, "outside Europe"), ({"useful": False}, "nothing for us on the page"), ({"signal": "None"}, "nothing for us on the page")):
            d = db(); n = go(d, claude(page={**GOOD, **change}), Web({U: DATED}))
            self.assertEqual((n["saved"], n.get(why)), (0, 1), change); self.assertEqual(d.execute("select count(*) from finds").fetchone()[0], 0)

    def test_a_day_is_never_guessed_and_old_news_is_dropped(self):
        old = DATED.replace("2026-12-20", "2026-06-01")
        for page, change, want in ((TEXT, {}, "no date"), (TEXT, {"date": "2026-12-20"}, "no date"), (old, {}, "too old"), (old, {"still_open": True}, "saved"), (TEXT, {"still_open": True}, "saved"), (TEXT + "<p>Published on 20 December 2026 by the desk of the paper, in the morning edition.</p>", {"date": "2026-12-20"}, "saved")):
            self.assertEqual(go(db(), claude(page={**GOOD, **change}), Web({U: page})).get(want), 1, (change, want))

    def test_closed_pages_and_sites_we_leave_alone_are_not_opened(self):
        web = Web({U: DATED}); n = go(db(), claude(["https://closed.example/a", "https://www.linkedin.com/x", "https://jobs.x.com/1", "http://169.254.169.254/latest", "http://localhost/a", "file:///etc/passwd", U]), web)
        self.assertEqual((web.asked, n["address not used"], n["page said no"], n["saved"]), ([U], 5, 1, 1)); self.assertTrue(scout.usable("https://www.netflix.com/a"))

    def test_a_page_that_we_know_is_not_read_and_paid_for_again(self):
        d = db(); go(d, claude(), Web({U: DATED})); ask = claude(); self.assertEqual(go(d, ask, Web({U: DATED}))["known page"], 1); self.assertEqual(len(ask.asked), 1)


class Known(unittest.TestCase):
    """Every second run looks for a new reason at companies whose reason is too old."""
    def setUp(self):
        self.d = db()
        for i in ("A1", "A2"): self.d.execute("insert into outreach(account_id, state, score, line) values (?, 'Not now', 50, ?)", (i, json.dumps({"state_why": outreach.WATCHED if i == "A1" else "Already a client."})))

    def test_they_have_every_second_run_and_nobody_is_asked_about_twice(self):
        ask = claude(links=()); web = Web({})
        for _ in range(4): go(self.d, ask, web)
        said = [content for _, content, _ in ask.asked]; self.assertEqual(["Look only at these companies" in x for x in said], [False, True, False, False])
        self.assertIn("Northmoor Bank", said[1]); self.assertNotIn("(None)", said[1])
        self.assertEqual(json.loads(self.d.execute("select numbers from runs where numbers like '%asked%'").fetchone()[0])["asked"], ["A1"]); self.assertEqual(scout.turn(self.d)["region"], scout.CFG["regions"][3])

    def test_a_search_that_failed_keeps_their_turn(self):
        go(self.d, claude(links=()), Web({}))
        def broken(*a, **k): raise requests.ConnectionError("no")
        go(self.d, broken, Web({})); self.assertEqual([r["account_id"] for r in scout.known(self.d, DAY)], ["A1"])

    def test_each_sentence_of_a_quote_may_stand_by_itself(self):
        one, two = "We will replace our core banking system next year.", "Edda Vale leads the whole programme from January."
        self.assertTrue(scout.on_page(f"{one} {two}", f"<p>{one}</p><p>Read more</p><p>{two}</p>")); self.assertTrue(scout.on_page(f"{one} [...] {two}", f"{two} x {one}"))
        self.assertFalse(scout.on_page(f"{one} Edda Vale will buy it from us in the spring.", f"<p>{one}</p>")); self.assertFalse(scout.on_page(f"{one} Yes.", f"{one} No. Yes"))


class Money(unittest.TestCase):
    def test_it_is_off_without_a_budget_or_a_key(self):
        d, ask = db(), claude()
        with mock.patch.dict("os.environ", {}, clear=True): self.assertEqual((go(d, ask, None, budget=0), go(d, ask, None, key=None), scout.fill(d, 0)), ({"scout": "off"}, {"scout": "off"}, {"filler": "off"}))
        self.assertEqual((ask.asked, d.execute("select count(*) from runs").fetchone()[0]), ([], 0))

    def test_it_is_cheap_and_each_keeps_to_its_own_part(self):
        self.assertAlmostEqual(sum(scout.CFG["share"].values()), 1); self.assertLessEqual((scout.CFG["searches"] + scout.CFG["companies"] * scout.CFG["firm_searches"]) * scout.AI["search"] / 1000, 0.15); self.assertLessEqual(scout.CFG["fill_usd"], 0.2)      # dollars for the searches of one run, ten companies since 2 January 2027
        d, at = db(), dt.datetime(2026, 12, 31, 0, tzinfo=dt.timezone.utc)
        d.execute("insert into runs(agent, started, numbers) values ('scout', '2026-12-02 08:00:00', '{\"usd\": 7.5}')")
        self.assertIn("rests", scout.ready(d, 10, at, "k", "scout")); self.assertEqual(scout.ready(d, 10, at, "k", "filler"), "")

    @mock.patch.dict(scout.CFG, keep_back=0.25, share={"scout": 1, "filler": 1})
    def test_the_budget_is_spread_over_the_month_and_never_passed(self):
        d = db(); at = lambda day: dt.datetime(2026, 12, day, 0, tzinfo=dt.timezone.utc)
        self.assertAlmostEqual(scout.free(d, 31, at(1), "scout"), 1); self.assertAlmostEqual(scout.free(d, 31, at(10), "scout"), 10); self.assertAlmostEqual(scout.free(d, 31, at(31), "scout"), 31)
        d.execute("insert into runs(agent, started, numbers) values ('scout', '2026-12-02 08:00:00', '{\"usd\": 9.9}'), ('filler', '2026-12-03 08:00:00', '{\"usd\": 0}'), ('scout', '2026-11-30 08:00:00', '{\"usd\": 50}'), ('writer', '2026-12-03 08:00:00', '{\"usd\": 50}')")
        self.assertAlmostEqual(scout.spent(d, DAY), 9.9); self.assertIn("rests", go(d, claude(), None, budget=31, now=at(10))["scout"]); self.assertEqual(go(d, claude([]), Web({}), budget=31, now=at(11))["places"], 0)

    @mock.patch.dict(scout.CFG, keep_back=0.25)
    def test_one_run_stops_when_it_costs_too_much_and_the_bill_is_kept(self):
        d = db(); n = go(d, claude([U, U + "2", U + "3"], cost=0.2), Web({U: DATED})); self.assertEqual((n["opened"], n["left for the budget"]), (1, 2)); self.assertAlmostEqual(scout.spent(d, DAY), 0.4)
        a = next(x for x in dashboard.ai_use(d, dt.date.today())["agents"] if x["id"] == "scout"); self.assertAlmostEqual(a["cost"], 0.4)

    def test_searches_and_long_questions_have_their_price(self):
        b = scout.Bill(); b.add({"input_tokens": 1000, "output_tokens": 0, "server_tool_use": {"web_search_requests": 6}}); self.assertAlmostEqual(b.usd, 0.0601)
        self.assertAlmostEqual(scout.price("claude-haiku-5-5", 200_000, 0), 0.1); self.assertAlmostEqual(scout.price("claude-haiku-5-5", 100_000, 0), 0.01)
        with self.assertRaises(ValueError): scout.price("a-new-model", 1, 1)

    def test_every_region_topic_and_sector_has_its_turn(self):
        d, seen = db(), set()
        for _ in range(128): seen.add(tuple(scout.turn(d).values())); d.execute("insert into runs(agent, started) values ('scout', '2026-12-01')")
        self.assertEqual(len(seen), 128)


class Asking(unittest.TestCase):
    def answer(self, **k): return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"usage": {"input_tokens": 10, "output_tokens": 5}, "stop_reason": "end_turn", "content": [], **k})

    def test_a_pause_goes_on_and_the_last_text_is_the_answer(self):
        half = [{"type": "server_tool_use", "id": "1"}]; b = scout.Bill()
        with mock.patch.object(scout.requests, "post", side_effect=[self.answer(stop_reason="pause_turn", content=half), self.answer(content=[{"type": "text", "text": "I look."}, {"type": "text", "text": '{"pages": []}'}])]) as post:
            self.assertEqual(scout.ask("s", "c", scout.PLACES, "k", b, scout.search(6)), {"pages": []})
        self.assertEqual(post.call_args.kwargs["json"]["messages"][-1], {"role": "assistant", "content": half}); self.assertEqual(b.n["input_tokens"], 20)

    def test_an_answer_that_was_cut_or_refused_is_not_used(self):
        for stop in ("max_tokens", "refusal", "schema_enforcement_failed", "pause_turn"):
            with mock.patch.object(scout.requests, "post", return_value=self.answer(stop_reason=stop, content=[{"type": "text", "text": '{"pages": []}'}])), self.assertRaises(ValueError): scout.ask("s", "c", scout.PLACES, "k", scout.Bill())

    def test_a_failure_does_not_stop_the_run(self):
        d = db()
        def down(*a, **k): raise requests.ConnectionError("down")
        self.assertEqual(go(d, down, Web({}))["no answer"], 1); self.assertTrue(d.execute("select ended from runs").fetchone()[0])


class LookingUp(unittest.TestCase):
    HOME, ABOUT = "https://eastfield.example/", "https://eastfield.example/about"
    PAGES = {HOME: "<title>Eastfield Pay</title><p>Eastfield Pay runs card payments for shops in the whole of northern Europe.</p>", ABOUT: "<p>Eastfield Pay has 1,200 employees in five countries and runs payments for shops.</p>"}
    FIRM = {"people_words": "Eastfield Pay has 1,200 employees in five countries", "sector": "Payments", "sector_words": "Eastfield Pay runs card payments for shops", "country": "", "country_words": ""}

    def new(self):
        d = db(); d.execute("insert into accounts(id, name, country, origin) values ('N1', 'Eastfield Pay', 'Sweden', 'found by the Searcher')"); inbox.take(d, [], DAY)
        d.execute("insert into signals(account_id, signal, title, source_id, sure, fits, points) values ('N1', 'Replacing an old system', 'x', 'ai-search', 'certain', 'unknown', 20)"); d.commit(); return d

    def fill(self, d, web=None, **a): return scout.fill(d, 30, NOW, claude(**{"where": {"website": self.HOME, "pages": [self.ABOUT]}, "firm": self.FIRM, **a}), web or Web(self.PAGES), "k")
    def firm(self, d): return tuple(d.execute("select website, people, sector from accounts where id = 'N1'").fetchone())

    def test_size_website_and_sector_come_from_the_pages_and_the_fit_is_decided_again(self):
        d = self.new(); self.assertEqual(self.fill(d)["looked up"], 1); self.assertEqual(self.firm(d), ("eastfield.example", 1200, "Payments"))
        self.assertEqual(d.execute("select fits from signals").fetchone()[0], "yes"); self.assertEqual(d.execute("select link from facts where field = 'people'").fetchone()[0], self.ABOUT)
        self.assertEqual(self.fill(d), {"filler": "nothing to look up"})

    def test_what_no_page_says_stays_unknown_and_is_asked_once(self):
        d = self.new(); self.fill(d, firm={**self.FIRM, "people_words": "Eastfield Pay has 9,000 employees in five countries", "sector_words": "It is a bank for everybody."}); self.assertEqual(self.firm(d), ("eastfield.example", None, ""))
        self.assertEqual(self.fill(d), {"filler": "nothing to look up"})

    def test_a_page_about_another_company_proves_nothing(self):
        d = self.new(); self.fill(d, Web({self.HOME: "<p>Westfield Pay has 1,200 employees in five countries and runs payments for shops.</p>"})); self.assertEqual(self.firm(d), ("", None, ""))

    def test_a_number_in_a_small_box_counts_and_a_second_look_comes_after_a_month(self):
        d = self.new(); self.fill(d, Web({self.HOME: self.PAGES[self.HOME], self.ABOUT: "<nav>Home</nav><div>Eastfield Pay</div><div><span>Employees</span> <b>1,200</b></div><div>Founded in 1998, with offices in five countries.</div>"}), firm={**self.FIRM, "people_words": "Employees 1,200 Founded"})
        self.assertEqual(self.firm(d)[1], 1200); d = self.new(); self.fill(d, Web({})); ask = claude(where={"website": self.HOME, "pages": [self.ABOUT]}, firm=self.FIRM)
        self.assertEqual(scout.fill(d, 30, NOW, ask, Web(self.PAGES), "k"), {"filler": "nothing to look up"}); self.assertEqual(scout.fill(d, 30, NOW + dt.timedelta(days=31), ask, Web(self.PAGES), "k")["people"], 1)

    def test_a_change_of_the_rules_counts_for_old_signals_too(self):
        d = self.new(); d.execute("update accounts set country = 'France', sector = 'Payments', people = 900"); d.execute("update signals set fits = 'no', fits_why = 'x'"); d.commit()
        self.assertEqual((facts.refit(d), facts.refit(d)), (1, 0)); self.assertEqual(d.execute("select fits from signals").fetchone()[0], "low")

    def test_the_size_is_read_by_rule_and_two_numbers_say_nothing(self):
        for text, want in {"The company employs 1,200 people in five countries.": 1200, "Employees: 3.500": 3500, "rund 2.400 Mitarbeitende": 2400, "It employs around 4,000": 4000, "a workforce of 6,500": 6500, "zatrudnia ponad 5 000 osób": 5000, "Med 1 200 medarbetare": 1200, "a 250 people strong company": 250,
                           "employs 1,200 people, up from 900 people": None, "founded in 1998": None, "The IT team has 300 people": None, "employs 12 people": None, "": None, "employees grew by 20%": None, "employs 1.2 million": None,
                           "AB Eastby är verksam inom uthyrning och hade totalt 16 anställda 2025.": None, "Med 1 200 anställda 2025": 1200, "Employees 2,025": 2025, "a workforce of 2000": 2000, "It employs 2000 people": 2000}.items():
            self.assertEqual(facts.size(text), want, text)

    def test_a_company_that_only_buys_by_tender_is_not_looked_up(self):
        d = self.new(); d.execute("update signals set signal = 'Open tender', points = 40"); d.commit()
        self.assertEqual(self.fill(d), {"filler": "nothing to look up"})
        d.execute("insert into signals(account_id, signal, title, source_id, sure, fits, points) values ('N1', 'New technology chief', 'y', 'ai-search', 'certain', 'unknown', 20)"); d.commit()
        self.assertEqual(self.fill(d)["looked up"], 1)                                                        # with another reason somebody may write to it

    def test_a_country_that_we_do_not_know_comes_from_the_pages_too(self):
        said = "Eastfield Pay has 1,200 employees in five countries"
        for country, words, want in (("Sweden", said, ("Sweden", "yes")), ("France", said, ("France", "low")), ("Other", said, ("Another country", "no")), ("Sweden", "The head office is in Stockholm.", ("", "unknown"))):
            d = self.new(); d.execute("update accounts set country = ''"); d.commit(); self.fill(d, firm={**self.FIRM, "country": country, "country_words": words})
            self.assertEqual((d.execute("select country from accounts where id = 'N1'").fetchone()[0], d.execute("select fits from signals").fetchone()[0]), want)

    @mock.patch.dict(scout.CFG, companies=1)
    def test_a_company_without_a_country_waits_behind_the_others(self):
        d = self.new(); d.execute("update accounts set country = ''"); d.execute("update signals set points = 90")
        d.execute("insert into accounts(id, name, country, origin) values ('N2', 'Westfield Pay', 'Sweden', 'found by the Searcher')")
        d.execute("insert into signals(account_id, signal, title, source_id, sure, fits, points) values ('N2', 'New technology chief', 'y', 'ai-search', 'certain', 'unknown', 20)"); d.commit()
        for name in ("Westfield Pay", "Eastfield Pay"):
            ask = claude(); scout.fill(d, 30, NOW, ask, Web({}), "k"); self.assertIn(name, ask.asked[0][1])

    def test_no_answer_keeps_its_turn(self):
        d = self.new(); self.assertEqual(self.fill(d, where=requests.ConnectionError("down"))["no answer"], 1); self.assertEqual(self.fill(d)["looked up"], 1)


class Confirming(unittest.TestCase):
    FIND = {"company": "Northmoor Bank", "country": "United Kingdom", "signal": "Replacing an old system", "topic": "1", "happened": "Northmoor replaces its core banking system.", "words": f"{WORDS[:50]} [...] {WORDS[52:]}", "link": U, "published": "2026-12-20", "fits": "Check", "more": ""}

    def after(self, page, **change):
        d = db(); inbox.take(d, [{**self.FIND, **change}], DAY); matcher.Matcher(d, DAY).run(); inbox.confirm(d, Web({U: page})); return d

    def test_the_engine_confirms_a_doubtful_find_by_itself(self):
        d = self.after(TEXT); self.assertEqual(tuple(d.execute("select sure, how from signals").fetchone()), ("likely", inbox.PROVEN)); self.assertEqual(d.execute("select state from checks").fetchone()[0], "named")

    def test_no_proof_no_name_or_an_attack_confirms_nothing(self):
        for page, change in ((TEXT.replace("core banking", "phone"), {}), (TEXT.replace("Northmoor Bank", "Southmoor Bank"), {}), (TEXT, {"signal": "Cyber incident", "happened": "Northmoor was hit by a cyber attack."})):
            self.assertEqual(self.after(page, **change).execute("select state from checks").fetchone()[0], "not named", change)

    def test_a_short_name_inside_another_word_is_not_the_name(self):
        self.assertTrue(inbox.holds("The pricing of the bank was changed last week.", ["ING"], "The pricing of the bank")); self.assertEqual(inbox.holds("ING said: The pricing of the bank", ["ING"], "The pricing of the bank"), "")


class Showing(unittest.TestCase):
    def test_finds_of_the_web_search_can_be_picked_on_signals(self):
        d = db(); go(d, claude(), Web({U: DATED})); matcher.Matcher(d, DAY).run()
        self.assertEqual([r["company"] for r in dashboard.view("signals", dashboard.collect(d, DAY, {}), {"by": "search", "group": "all"})["list"]["rows"]], ["Northmoor Bank plc"])


if __name__ == "__main__":
    unittest.main()
