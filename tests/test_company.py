import collections
import csv
import datetime as dt
import json
import os
import pathlib
import tempfile
import unittest

from starlette.testclient import TestClient

from agents import guard, store
from engine import committee, company, dashboard, example, import_people
from web import app as site

DAY = dt.date(2026, 12, 29)


def empty():
    d = store.connect(os.environ.get("TEST_DATABASE_URL") or ":memory:")
    if os.environ.get("TEST_DATABASE_URL"):
        d.execute("truncate " + ", ".join(store.TABLES) + " restart identity")
    return d


def filled():
    d = empty()
    example.fill(d, DAY)
    return d


def n(d, table): return d.execute(f"select count(*) from {table}").fetchone()[0]


class Example(unittest.TestCase):
    def setUp(self):
        self.d = filled()
        self.addCleanup(self.d.close)

    def see(self, i): return company.one(self.d, i, DAY)
    def person(self, i, role): return [p["name"] for s in self.see(i)["seats"] if s["id"] == role for p in s["people"]]

    def test_every_case_has_its_state(self):
        want = {"E01": "Ready", "E02": "Ready", "E03": "One step missing", "E04": "No signal yet", "E06": "Ask first", "E07": "Not now", "E08": "Ask first", "E09": "In lemlist", "E10": "Wait", "E11": "Ready", "E12": "Tender"}
        got = {r["account_id"]: r["state"] for r in self.d.execute("select account_id, state from lines")}
        self.assertEqual({k: got[k] for k in want}, want)
        self.assertEqual({k: self.see(k)["state"] for k in want}, want)

    def test_the_large_company(self):
        c = self.see("E02")
        self.assertEqual((c["signals"], c["know"], len(c["newest"])), (41, 276, 5))

    def test_the_page_tells_what_we_wrote_and_what_came_back(self):
        self.assertEqual(self.see("E01")["story"], [])
        self.d.execute("insert into messages(account_id, person, signal_id, kind, route, state, sent_at, given, fields) values ('E01', 'P0001', '1', 'system', 'email', 'in lemlist', '2026-12-20', ?, ?)", (json.dumps({"person": {"first": "Edda", "last": "Fennimore"}}), json.dumps({"sigSubject": "Your payment system"})))
        self.d.execute("insert into replies(id, account_id, first, last, at, text, kind) values ('r1', 'E01', 'Edda', 'Fennimore', '2026-12-22 09:00:00', 'Good timing.', 'question')")
        self.assertEqual([(s["say"], s["text"]) for s in self.see("E01")["story"]], [("Edda Fennimore answered", "Good timing."), ("Edda Fennimore was added to lemlist", "Your payment system")])
        self.assertEqual((self.see("E01")["mails"], company.the_committee(self.d, "E01", {}, DAY)["first"]), (9, "P0001"))

    def test_the_parts_add_up_and_nothing_unknown_is_a_zero(self):
        c = self.see("E01")
        self.assertEqual(c["score"], sum(p["points"] for p in c["parts"]))
        self.assertEqual([p["max"] for p in c["parts"]], [50, 20, 30])
        self.assertIsNone(self.see("E04")["score"])
        self.assertEqual([k["say"] for k in self.see("E04")["known"]], [""] * 5)

    def test_nobody_found_says_whom_to_look_for(self):
        c = self.see("E03")
        self.assertEqual((c["step"]["say"], [len(s["people"]) for s in c["seats"]]), ("Find the person", [0] * 5))
        self.assertTrue(all(s["look_for"] for s in c["seats"]))
        self.assertIsNone(c["parts"][2]["points"])

    def test_a_person_we_must_not_write_to_is_seen_but_never_suggested(self):
        c = self.see("E11")
        self.assertEqual(c["write_to"]["name"], "Mads Kjærgaard-Tarnhelm")
        self.assertEqual([(p["name"], p["stop"]) for p in c["seats"][0]["people"]], [("Astrid Højbjerg", True)])
        self.assertIn("Don’t write to Astrid Højbjerg.", c["watch"])

    def test_the_block_list_counts_too(self):
        import_people.load(self.d, {"blocks": [{"email": "", "linkedin": "https://uk.linkedin.com/in/invented-example-1/", "kind": "", "value": "", "note": "", "source": ""}]})
        self.assertNotEqual(self.see("E01")["write_to"]["name"], "Edda Fennimore")

    def test_only_the_blocked_person_is_there(self):
        self.d.execute("update people set may_write = 'no' where account_id = 'E10'")
        c = self.see("E10")
        self.assertIsNone(c["write_to"])
        self.assertEqual([p["stop"] for p in c["seats"][1]["people"]], [True])

    def leads(self, **q): return company.leads(self.d, q)
    def stands(self, i): return next(r["at"] for r in self.leads(q=self.d.execute("select search from people where id = ?", (i,)).fetchone()[0])["rows"] if r["id"] == i)
    def texts(self, i, person, state, route="email"): self.d.execute("delete from messages"); self.d.execute("insert into messages(account_id, person, signal_id, route, state, given, fields) values (?,?,'1',?,?,'{}','{}')", (i, person, route, state))

    def test_leads_shows_everybody_and_the_filters_add_up(self):
        self.assertEqual((self.leads()["found"], self.leads()["all"]), (n(self.d, "people"),) * 2)
        first = self.leads()["rows"][0]; self.assertEqual((first["company"], first["name"]), ("Northmoor Bank plc", "Edda Fennimore"))       # the best company, and there the one the engine picked
        self.assertEqual(sum(self.leads(email=k)["found"] for k in company.EMAIL), n(self.d, "people"))
        for name, choices in self.leads()["choices"].items():
            for v, many in choices: self.assertEqual(self.leads(**{name: v or "-"})["found"], many, (name, v))
        self.assertEqual({r["company"] for r in self.leads(q="fennimore northmoor")["rows"]}, {"Northmoor Bank plc"}); self.assertEqual({r["title"] for r in self.leads(q="scrum master")["rows"]}, {"Scrum Master"})
        seen = [r["id"] for p in range(1, self.leads()["pages"] + 1) for r in self.leads(page=str(p))["rows"]]; self.assertEqual((len(seen), len(set(seen))), (n(self.d, "people"),) * 2)
        for q in ({"q": "%"}, {"q": "_"}, {"at": "x", "email": ";", "page": "²"}, {"country": "Atlantis"}): self.leads(**q)
        self.assertEqual(self.leads(country="Atlantis")["rows"], [])

    def test_leads_says_where_each_one_stands(self):
        self.assertEqual(self.stands("P0001"), "Next in line")
        for state, route, say, at in (("approved", "email", "Ready to send", "send"), ("approved", "linkedin", "LinkedIn step is open", "send"), ("needs pat", "email", "Texts held back", "held"), ("again", "email", "Texts come next", ""), ("in lemlist", "email", "In lemlist", "out"), ("by hand", "linkedin", "Written to on LinkedIn", "out"), ("old", "email", "Next in line", "")):
            self.texts("E01", "P0001", state, route); self.assertEqual(self.stands("P0001"), say)
            for k in company.STANDS: self.assertEqual("P0001" in {r["id"] for r in self.leads(at=k)["rows"]}, k == at, (state, k))

    def test_from_one_page_to_any_other(self):
        self.assertEqual(company.numbers(1, 1), [1]); self.assertEqual(company.numbers(2, 4), [1, 2, 3, 4])
        self.assertEqual(company.numbers(150, 544), [1, None, 50, None, 140, None, 148, 149, 150, 151, 152, None, 160, None, 250, None, 544])
        for rows, size in (("", 100), ("50", 50), ("200", 200), ("9999", 100), ("x", 100)): self.assertEqual((len(self.leads(rows=rows)["rows"]), company.companies(self.d, {"rows": rows}, DAY)["size"]), (size, size), rows)

    def test_every_order(self):
        self.assertEqual((set(company.ORDER), set(company.LEAD_ORDER)), (set(company.SORTS), set(company.LEAD_SORTS))); usual = {r["id"] for p in "123" for r in self.leads(page=p)["rows"]}
        for sort in company.LEAD_SORTS: self.assertEqual({r["id"] for p in "123" for r in self.leads(sort=sort, page=p)["rows"]}, usual, sort)                       # nobody is lost and nobody stands twice
        for sort in company.SORTS: self.assertEqual(company.companies(self.d, {"sort": sort}, DAY)["found"], 12, sort)
        names = [r["last"].lower() for r in self.leads(sort="last")["rows"]]; self.assertEqual(names, sorted(names)); large = [r["size"] for r in self.leads(sort="large")["rows"] if r["size"]]; self.assertEqual(large, sorted(large, reverse=True))
        self.d.execute("update people set level = 'C-Level' where id = 'P0050'"); self.assertEqual(self.leads(sort="level")["rows"][0]["id"], "P0050"); self.assertEqual(self.leads(sort="; drop table people")["sort"], "score")
        many = [r["people"] for r in company.companies(self.d, {"sort": "small"}, DAY)["rows"] if r["people"]]; self.assertEqual(many, sorted(many))

    def test_leads_brings_the_photo_the_logo_and_what_we_know(self):
        who = company.profile(dict(self.d.execute("select linkedin from people where id = 'P0001'").fetchone())); row = lambda: next(r for r in self.leads(q="fennimore northmoor")["rows"] if r["id"] == "P0001")
        self.assertEqual((row()["face"], row()["headline"], row()["logo"], row()["wrote"]), ("",) * 4)
        self.d.execute("insert into faces(slug, state, kind, data) values (?, 'found', 'image/png', '')", (who,)); self.d.execute("insert into profiles(slug, headline) values (?, 'I run the platform')", (who,)); self.d.execute("insert into logos(account_id, site, state) values ('E01', '', 'found')")
        self.d.execute("insert into contacts(account_id, person, kind, date) values ('E01', ?, 'written', '2026-06-01')", (row()["email"].upper(),))
        r = row(); self.assertTrue(r["face"] and r["logo"]); self.assertEqual((r["headline"], r["wrote"], r["seat"], r["best"]), ("I run the platform", "2026-06-01", "United Kingdom", "Replacing an old system"))
        self.d.execute("insert into blocks(kind, value) values ('linkedin', ?)", (who,)); self.assertEqual((row()["face"], row()["headline"]), ("", ""))                 # who must be left alone has no photo here either

    def test_leads_marks_everyone_we_must_not_write_to(self):
        self.assertEqual({r["name"]: r["at"] for r in self.leads(q="hvidsten hojbjerg")["rows"]}, {"Astrid Højbjerg": "Don’t write"})
        mail = self.d.execute("select email from people where id = 'P0001'").fetchone()[0]; self.texts("E01", "P0001", "approved")
        self.d.execute("insert into blocks(kind, value) values ('email', ?)", (mail.lower(),)); self.assertEqual(self.stands("P0001"), "Don’t write")

    def test_a_wrong_signal_stays_and_no_longer_counts(self):
        before = self.see("E01")
        self.d.execute("insert into signal_reviews(signal_id, answer) values (1, 'wrong company')")
        after = self.see("E01")
        self.assertEqual(after["signals"], before["signals"])
        self.assertLess(after["score"], before["score"])
        self.assertNotEqual(after["why"]["text"], before["why"]["text"])
        self.d.execute("delete from signal_reviews where signal_id = 1")
        self.assertEqual(self.see("E01")["score"], before["score"])

    def test_no_date_and_a_date_in_the_future(self):
        c = self.see("E05")
        self.assertEqual({s["short"]: (s["date"], s["standing"]) for s in c["newest"]}, {"New platform planned": ("2027-02-27", "Check the date"), "Open supplier list": ("", "")})
        self.assertEqual(company.companies(self.d, {"q": "zolta"}, DAY)["rows"][0]["new_at"], "")

    def test_a_date_in_the_future_does_not_count_yet(self):
        c = self.see("E05")
        self.assertEqual((c["why"]["short"], {s["short"]: s["points"] for s in c["newest"]}["New platform planned"]), ("Open supplier list", None))
        self.assertTrue(any("date in the future" in x for x in c["watch"]))

    def test_both_screens_say_the_same(self):
        self.choose("E01", self.id_of("mira oakwell"), "problem", "in"); company.review(self.d, "E09", str(self.d.execute("select id from signals where account_id = 'E09'").fetchone()[0]), "wrong company", DAY)
        a = {r["account_id"]: (r["state"], r["score"]) for r in self.d.execute("select account_id, state, score from lines where score is not null")}
        b = {r["account_id"]: (r["state"], int(r["score"])) for r in self.d.execute("select account_id, state, score from outreach")}
        self.assertEqual(a, b); self.assertNotIn("E09", b)
        self.assertEqual(self.d.execute("select person from outreach where account_id = 'E01'").fetchone()[0], self.id_of("mira oakwell"))

    def test_the_list(self):
        see = lambda **q: company.companies(self.d, q, DAY)
        ids = lambda **q: {r["account_id"] for r in see(**q)["rows"]}
        first = see()
        self.assertEqual((first["found"], first["all"], first["with_signal"], first["ready"]), (12, 12, 11, 3))                    # every company, not only the ones with a signal
        self.assertEqual([r["score"] for r in first["rows"][:11]], sorted((r["score"] for r in first["rows"][:11]), reverse=True)); self.assertEqual(first["rows"][-1]["signals"], 0)
        self.assertEqual((see(signal="yes")["found"], ids(signal="no"), see(signal="x")["found"], see(new="1")["found"]), (11, {"E04"}, 12, first["new"]))
        for name in ("state", "country", "sector", "fits", "kind"):
            for c in first["choices"][name]: self.assertEqual(see(**{name: c[0] or "-"})["found"], c[-1], (name, c))
        self.assertEqual((ids(q="skovlund"), ids(q="LODZ"), ids(q="strassen"), ids(q="vsh")), ({"E04"}, {"E05"}, {"E12"}, {"E12"}))
        self.assertEqual(ids(q="Edda Fennimore") & {"E01"}, {"E01"})
        self.assertEqual((ids(q="%"), ids(q="_"), ids(q="' or 1=1 --")), (set(), set(), set()))
        self.assertEqual((ids(committee="nobody"), ids(state="Tender"), ids(kind="join"), ids(committee="complete")), ({"E03", "E04"}, {"E05", "E12"}, {"E08"}, {"E01", "E02"}))
        self.assertNotIn("E05", ids(new="1")); self.assertIn("E01", ids(new="1"))
        self.assertEqual([see(page=p)["page"] for p in ("0", "-1", "²", "999")], [1] * 4)
        self.assertEqual(see(sort="nonsense; drop table lines")["sort"], "score")

    def test_the_lines_follow_a_change(self):
        self.assertEqual(company.refresh(self.d, today=DAY), 0)
        self.d.execute("insert into contacts(account_id, kind, what) values ('E01', 'client', '')")
        self.assertEqual(company.refresh(self.d, "E01", DAY), 1)
        self.assertEqual(self.d.execute("select state from lines where account_id = 'E01'").fetchone()[0], "Not now")

    def test_only_web_links_can_be_opened(self):
        self.assertEqual([company.web(x) for x in ("javascript:alert(1)", "data:text/html,x", "https://a.example/x", "", "see https://a.example/y")], ["", "", "https://a.example/x", "", "https://a.example/y"])


    # ---- the buying committee ----

    def tab(self, i, **q): return company.the_committee(self.d, i, q, DAY)
    def choose(self, *a): return company.choose(self.d, *a, DAY)
    def id_of(self, name): return self.d.execute("select id from people where search = ?", (name,)).fetchone()[0]

    def test_pat_changes_who_we_write_to_and_can_undo_it(self):
        mira = self.id_of("mira oakwell")
        self.assertTrue(self.choose("E01", mira, "problem", "in"))
        c = self.see("E01")
        self.assertEqual((c["write_to"]["name"], self.person("E01", "problem"), c["seats"][1]["people"][0]["sure"]), ("Mira Oakwell", ["Mira Oakwell"], "Set by Pat"))
        self.assertIn("Set by Pat", c["write_to"]["why"])
        company.refresh(self.d, today=DAY)
        self.assertEqual(self.person("E01", "problem"), ["Mira Oakwell"])
        self.assertEqual([x["say"] for x in self.tab("E01")["changes"]], ["Mira Oakwell is in “Has the problem”"])
        self.assertTrue(self.choose("E01", mira, "problem", "undo"))
        self.assertEqual((self.see("E01")["write_to"]["name"], self.tab("E01")["changes"]), ("Edda Fennimore", []))

    def test_pat_may_choose_someone_the_rules_would_never_take(self):
        who = self.d.execute("select id from people where account_id = 'E02' and title = 'Head of Sales' order by id").fetchone()[0]
        self.choose("E02", who, "problem", "in")
        self.assertEqual(self.see("E02")["write_to"]["title"], "Head of Sales")

    def test_even_pat_cannot_make_us_write_to_a_blocked_person(self):
        astrid = self.id_of("astrid hojbjerg")
        self.choose("E11", astrid, "problem", "in")
        c = self.see("E11")
        self.assertEqual((self.person("E11", "problem"), c["write_to"]["name"]), (["Astrid Højbjerg"], "Mads Kjærgaard-Tarnhelm"))
        self.assertIsNone(self.tab("E11", person=astrid)["person"]["step"])

    def test_taken_out_and_left_the_company(self):
        edda = self.id_of("edda fennimore")
        self.choose("E01", edda, "problem", "out")
        self.assertNotEqual(self.see("E01")["write_to"]["name"], "Edda Fennimore")
        self.assertEqual(self.person("E01", "budget"), ["Edda Fennimore"])
        self.choose("E01", edda, "", "left")
        self.assertEqual(self.person("E01", "budget"), ["Hugo Tarnhelm"])
        self.assertTrue(self.tab("E01", person=edda)["person"]["left"])
        self.choose("E01", edda, "budget", "in")
        self.assertEqual(self.person("E01", "budget"), ["Edda Fennimore"])

    def test_a_choice_follows_a_person_who_gets_another_id(self):
        self.d.execute("update people set account_id = 'E04' where search = 'edda fennimore'")
        self.assertTrue(self.choose("E01", "signal:eddafennimore", "suppliers", "in"))
        self.d.execute("update people set account_id = 'E01' where search = 'edda fennimore'")
        self.assertEqual(self.person("E01", "suppliers"), ["Edda Fennimore"])
        self.choose("E01", self.id_of("edda fennimore"), "suppliers", "undo")
        self.assertEqual(n(self.d, "committee"), 0)

    def test_no_more_than_three_shape_the_choice_and_one_holds_the_budget(self):
        who = [r[0] for r in self.d.execute("select id from people where account_id = 'E02' and title = 'Test Manager' order by id limit 5")]
        for p in who:
            self.choose("E02", p, "shapes", "in"); self.choose("E02", p, "budget", "in")
        seats = {s["id"]: [p["id"] for p in s["people"]] for s in self.see("E02")["seats"]}
        self.assertEqual((len(seats["shapes"]), seats["budget"]), (3, [who[-1]]))

    def test_nonsense_changes_nothing(self):
        for a in (("E01", "nobody", "budget", "in"), ("E01", "P0001", "king", "in"), ("E01", "P0001", "budget", "drop"), ("nope", "P0001", "budget", "in"), ("E02", "P0001", "budget", "in"), ("E01", "P0001", "", "in")):
            self.assertFalse(self.choose(*a), a)
        self.assertEqual(n(self.d, "committee"), 0)

    def test_everyone_else_is_searched_and_cut(self):
        c = self.tab("E02")
        seated = {p["id"] for s in self.see("E02")["seats"] for p in s["people"]}
        self.assertEqual((c["rest"]["all"], len(c["rest"]["rows"]), c["rest"]["pages"]), (276 - len(seated), 25, 11))
        self.assertEqual({p["title"] for p in self.tab("E02", q="scrum")["rest"]["rows"]}, {"Scrum Master"})
        self.assertEqual({p["team"] for p in self.tab("E02", team="AI, Data & Cloud", page="99")["rest"]["rows"]}, {"AI, Data & Cloud"})

    def test_what_is_missing(self):
        self.assertEqual((len(self.tab("E03")["missing"]), self.tab("E01")["missing"]), (5, []))
        self.assertIn("We must not write", " ".join(m["say"] for m in self.tab("E11")["missing"]))

    def test_every_role_has_a_row_and_says_who_else_has_such_a_job(self):
        r = {x["id"]: x for x in self.tab("E01")["rows"]}; self.assertEqual(list(r), ["budget", "problem", "suppliers", "security", "shapes"])
        self.assertEqual((r["budget"]["people"][0]["name"], r["budget"]["people"][0]["also"], [p["name"] for p in r["budget"]["more"]]), ("Edda Fennimore", ["Has the problem"], ["Hugo Tarnhelm"]))
        self.assertEqual([p["name"] for p in r["problem"]["more"]], ["Mira Oakwell"]); self.assertEqual(self.tab("E03")["rows"][0]["people"], [])
        big = {x["id"]: x for x in self.tab("E02")["rows"]}["shapes"]; self.assertEqual((len(big["people"]), len(big["more"])), (3, company.MORE)); self.assertGreater(big["even_more"], 20)
        seated = {p["id"] for x in r.values() for p in x["people"]}; self.assertFalse(seated & {p["id"] for x in r.values() for p in x["more"]})

    def test_the_tree_has_one_card_per_person(self):
        t = self.tab("E01")["tree"]
        self.assertEqual(([r["id"] for r in t["top"]["roles"]], [x["id"] for x in t["middle"]], t["below"]), (["budget", "problem"], ["suppliers", "security"], "top"))
        self.assertEqual(self.tab("E03")["tree"]["below"], "1")

    def test_somebody_from_more_can_be_put_first(self):
        who = self.tab("E01")["rows"][0]["more"][0]; self.assertTrue(self.choose("E01", who["id"], "budget", "in")); r = self.tab("E01")["rows"][0]
        self.assertEqual((r["people"][0]["name"], r["more"][0]["name"] if r["more"] else ""), (who["name"], ""))

    # ---- the signal history ----

    def past(self, i, **q): return company.history(self.d, i, q, DAY)

    def test_the_history_shows_every_signal_once(self):
        c = self.past("E02")
        ids = [s["id"] for g in c["groups"] for s in g["signals"]]
        self.assertEqual((len(ids), len(set(ids)), c["groups"][-1]["name"], len(c["chart"]["dots"]), c["left_out"]), (41, 41, "No date", 38, 3))
        self.assertEqual([len(s["links"]) for g in self.past("E01")["groups"] for s in g["signals"]][0], 3)
        self.assertEqual([g["name"] for g in self.past("E05")["groups"]], ["Date in the future", "No date"])
        self.assertEqual({bool(s["found"]) for g in c["groups"] for s in g["signals"] if s["id"] not in ("6", "7")}, {False})

    def test_every_signal_says_when_it_was_added(self):
        self.d.execute("update signals set saved_at = '2026-12-29 14:05:09' where account_id = 'E01'"); self.d.commit()
        c = self.past("E01")
        self.assertEqual({s["added"] for g in c["groups"] for s in g["signals"]} | {s["added"] for s in self.see("E01")["newest"]}, {"2026-12-29 14:05:09"})

    def test_the_chart_ends_at_the_score_of_today(self):
        for i in ("E01", "E02"):
            self.assertEqual(self.past(i)["now"], self.see(i)["parts"][0]["points"])
        for i in ("E03", "E04", "E05"):
            self.assertEqual(self.past(i)["charts"], [])

    def test_the_chart_leaves_out_the_empty_months_and_keeps_every_dot(self):
        sig = lambda i, days: {"id": str(i), "short": "x", "date": (DAY - dt.timedelta(days=days)).isoformat(), "answer": "", "use": "", "signal": "New CTO", "proof": ""}
        for ages, weeks in (((3, 8, 100), 18), ((3, 8, 9), 13), ((3, 8, 360), 53), ((3, 8, 100, 500), 53)):
            c = company.weeks([sig(n, a) for n, a in enumerate(ages)], DAY); self.assertLessEqual(abs(len(c["line"]) - weeks), 1, ages); self.assertEqual(c["line"][-1]["date"], DAY.isoformat()); self.assertEqual(c["cut"], len(c["line"]) < 53)
            self.assertEqual((c["path"][-1]["points"], sum(p["points"] for p in c["parts"])), (c["line"][-1]["points"],) * 2)
            for width in (1080, 350):
                g = company.drawing(c, width); self.assertTrue(all(g["left"] <= d["x"] <= g["right"] and g["top"] <= d["y"] <= g["base"] for d in g["dots"]), ages)

    def chart(self, signals, width):
        rows = [{"id": str(n), "short": short, "date": (DAY - dt.timedelta(days=days)).isoformat(), "answer": answer, "use": "", "signal": short, "proof": "Page opened"} for n, (short, days, answer) in enumerate(signals)]
        return company.drawing(company.weeks(rows, DAY), width)

    def test_the_chart_names_its_signals(self):
        four = [("Works with outside teams", 110, ""), ("Hiring", 90, ""), ("New technology chief", 28, ""), ("New product launched", 8, "")]
        self.assertTrue(all(d["name"] for d in self.chart(four, 1080)["dots"]))
        self.assertLessEqual({"New technology chief", "New product launched"}, {d["short"] for d in self.chart(four, 350)["dots"] if d["name"]})       # a phone has no room for all, but the ones that count today are there
        self.assertEqual({w["from"] for w in self.chart(four, 1080)["weeks"][-4:]}, {"New technology chief"})
        page = TestClient(site.make(self.file(four), lambda: DAY), base_url="http://127.0.0.1").get("/companies/E04/signals").text
        self.assertIn("New technology chief</text>", page); self.assertIn("Strongest signal then: New technology chief", page)

    def file(self, signals):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        where = str(pathlib.Path(folder.name) / "x.db"); d = store.connect(where); example.fill(d, DAY)
        with d:
            for n, (short, days, _) in enumerate(signals):
                d.execute("insert into signals(id, account_id, signal, title, link, published, how, sure, fits, proof) values (?, 'E04', ?, ?, ?, ?, '', 'certain', '', '')", (90000 + n, short, short, f"https://paper.example/{90000 + n}", (DAY - dt.timedelta(days=days)).isoformat()))
        d.close()
        return where

    def test_no_name_in_the_chart_covers_another_name_or_a_pole(self):
        kinds = ["Works with outside teams", "New technology chief", "Move to the cloud", "Hiring", "Tender, closing date not known", ""]
        many = [(kinds[n % 6], 3 + n * 9, "wrong company" if n % 7 == 0 else "") for n in range(40)]
        for signals in (many, many[:9], [(k, 5, "") for k in kinds[:5]], [(k, 5 + n, "") for n, k in enumerate(kinds[:5])]):
            for width in (1080, 350):
                g = self.chart(signals, width); named = [d for d in g["dots"] if d["name"]]
                self.assertTrue(named)
                for d in named:
                    f = d["name"]; self.assertTrue(g["left"] <= f["from"] and f["to"] <= width and 0 < f["y"] - 11 and f["y"] < g["top"], (len(signals), width))
                    for o in named:
                        if o is not d:
                            self.assertFalse(o["name"]["row"] == f["row"] and o["name"]["from"] < f["to"] and f["from"] < o["name"]["to"], (d["short"], o["short"], width))
                            self.assertFalse(o["name"]["row"] > f["row"] and f["from"] < o["x"] < f["to"], (d["short"], o["short"], width))

    def test_three_signals_in_nine_days_all_have_a_name_on_a_phone(self):
        three = [("Works with outside teams", 8, ""), ("New technology chief", 11, ""), ("Several open jobs", 2, "")]
        self.assertEqual({d["short"] for d in self.chart(three, 350)["dots"] if d["name"]}, {s[0] for s in three})

    def test_the_chart_says_where_the_points_come_from(self):
        c = self.past("E02"); parts = c["chart"]["parts"]
        self.assertEqual((sum(p["points"] for p in parts), parts[0]["short"], [p["points"] for p in parts[1:]]), (c["now"], "Move to the cloud", [6, 4]))
        self.assertTrue({p["id"] for p in parts} <= {d["id"] for d in c["charts"][0]["dots"] if d["name"]})

    def test_the_line_goes_up_on_the_day_of_the_signal(self):
        c = company.weeks([{"id": str(n), "short": s, "date": (DAY - dt.timedelta(days=d)).isoformat(), "answer": a, "use": "", "proof": "Page opened"} for n, (s, d, a) in enumerate([("New credit", 60, ""), ("New technology chief", 24, ""), ("Open tender", 40, "wrong company")])], DAY)
        path = {p["day"]: p["points"] for p in c["path"]}; chief = c["dots"][-1]
        self.assertEqual((chief["short"], chief["at"], chief["rise"], len(c["dots"])), ("New technology chief", path[chief["day"]], path[chief["day"]] - path[chief["day"] - 1], 2)); self.assertGreater(chief["rise"], 15)

    def test_the_filters_of_the_history(self):
        self.assertEqual((self.past("E01", useful="1")["found"], self.past("E01", new="1")["found"], self.past("E01", kind="join")["found"], self.past("E01", kind="x")["found"]), (3, 1, 1, 0))

    def test_a_review_counts_and_undo_takes_it_back(self):
        score_ = lambda: (self.see("E01")["score"], self.d.execute("select score from lines where account_id = 'E01'").fetchone()[0])
        before, marked = score_(), n(self.d, "signal_reviews")
        self.assertTrue(company.review(self.d, "E01", "1", "not a real reason", DAY))
        after = score_()
        self.assertLess(after[0], before[0]); self.assertEqual(after[0], after[1])
        s = self.past("E01")["groups"][0]["signals"][0]
        self.assertEqual((s["id"], s["wrong"], s["standing"]), ("1", True, "Not a real reason"))
        self.assertEqual(dashboard.collect(self.d, DAY, {})["trust"]["reviewed"], marked + 1)
        self.assertTrue(company.review(self.d, "E01", "1", "", DAY))
        self.assertEqual((score_(), n(self.d, "signal_reviews")), (before, marked))
        self.assertTrue(company.review(self.d, "E01", "1", "right", DAY)); self.assertEqual(score_(), before)
        for a in (("E02", "1", "right"), ("E01", "x", "right"), ("E01", "1", "maybe"), ("E01", "²", "right")):
            self.assertFalse(company.review(self.d, *a, DAY), a)


class Committee(unittest.TestCase):
    def man(self, i, title, **k): return {"id": i, "first": "Anna", "last": i, "title": title, "country": "", "linkedin": "x", **k}
    def go(self, who, first=None, picks=()): return {s["id"]: [p["id"] for p in s["people"]] for s in committee.seats(who, first, [{"state": "in", **p} for p in picks])}

    def test_the_rules(self):
        who = [self.man("cfo", "Chief Financial Officer"), self.man("cio", "CIO"), self.man("steel", "Head of Direct Material Procurement"), self.man("buyer", "Head of IT Procurement"), self.man("ciso", "CISO"), self.man("help", "Assistant to the CTO")] + [self.man(f"e{i}", "Engineering Manager") for i in range(5)]
        self.assertEqual(self.go(who, who[6]), {"budget": ["cio"], "problem": ["e0"], "suppliers": ["buyer"], "security": ["ciso"], "shapes": ["e1", "e2", "e3"]})

    def test_one_person_can_hold_two_roles(self):
        cto = self.man("cto", "Chief Technology Officer")
        self.assertEqual({k: v for k, v in self.go([cto], cto).items() if v}, {"budget": ["cto"], "problem": ["cto"]})
        self.assertEqual([r["roles"] for r in company._short(committee.seats([cto], cto, []))][0], ["Holds the budget", "Has the problem"])

    def test_the_choice_of_pat_wins(self):
        who = [self.man("cio", "CIO"), self.man("cto", "CTO"), self.man("odd", "Head of Gardens")]
        self.assertEqual(self.go(who, picks=[dict(person="odd", role="budget")])["budget"], ["odd"])
        self.assertEqual(self.go(who, picks=[dict(person="cio", role="budget", state="out")])["budget"], ["cto"])
        self.assertEqual(self.go(who, who[0], [dict(person="cio", role="", state="left")]), {"budget": ["cto"], "problem": [], "suppliers": [], "security": [], "shapes": []})


class Import(unittest.TestCase):
    PEOPLE = [["Account ID", "First name", "Last name", "Job title", "LinkedIn", "Email", "Email state", "may_write", "Shoe size"], ["A1", "Łucja", "Reed", "CTO", "linkedin.com/in/x-reed", "L@A.example", "verified", "yes", "38"], ["A1", "Łucja", "Reed", "CTO", "https://www.linkedin.com/in/x-reed/", "", "", "no", ""], ["ZZ", "Bo", "Gone", "CIO", "", "", "", "yes", ""]]

    def setUp(self):
        self.d = empty(); self.addCleanup(self.d.close)
        self.d.execute("insert into accounts(id, name) values ('A1', 'Northmoor Bank'), ('A2', 'Elmtree')")
        self.d.execute("insert into signals(id, account_id, signal, title) values (1, 'A1', 'Open tender', 'x'), (2, 'A2', 'Open tender', 'y')")
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.dir = pathlib.Path(t.name)
        self.write("people", self.PEOPLE)
        self.write("contact_history", [["account_id", "kind", "date", "what", "source"], ["A1", "written", "2026-12-01", "", ""], ["A1", "Open deal", "", "Team", "Pipedrive"], ["ZZ", "client", "", "", ""]])
        self.write("do_not_contact", [["email", "linkedin"], ["Stop@a.example", ""], ["", ""], ["", "https://de.linkedin.com/in/Stop-Me/?x=1"]])
        self.write("signal_details", [["db_signal_id", "account_id", "category", "use"], ["1", "A1", "Hiring", "Closed"], ["2", "A1", "Hiring", "Yes"], ["9", "A1", "", ""]])

    def write(self, name, rows):
        with open(self.dir / f"{name}.csv", "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(rows)

    def run_it(self): return import_people.run(self.d, str(self.dir), "2026-12-28", say=lambda *a: None)

    def test_what_comes_in_and_what_is_skipped(self):
        r = self.run_it()
        self.assertEqual({k: v["saved"] for k, v in r.items()}, {"people": 1, "blocks": 2, "contacts": 2, "signal_details": 1})
        self.assertEqual(r["people"]["skipped"], {"the same person twice": 1, "the company is not in the database": 1})
        self.assertEqual(r["signal_details"]["skipped"], {"the signal belongs to another company in the database": 1, "the signal is not in the database": 1})
        p = dict(self.d.execute("select * from people").fetchone())
        self.assertEqual((p["linkedin"], p["email"], p["email_state"], p["may_write"], p["search"]), ("https://linkedin.com/in/x-reed", "l@a.example", "Verified", "no", "lucja reed"))
        self.assertEqual({x[0] for x in self.d.execute("select value from blocks")}, {"stop@a.example", "stop-me"})

    def test_the_check_counts_for_every_company_and_an_old_file_does_not_turn_it_back(self):
        self.run_it()
        checks = lambda: [tuple(r) for r in self.d.execute("select account_id, checked_at from company_checks order by 1")]
        self.assertEqual(checks(), [("A1", "2026-12-28"), ("A2", "2026-12-28")])
        import_people.run(self.d, str(self.dir), "2026-12-01", say=lambda *a: None)
        self.assertEqual(checks()[0][1], "2026-12-28")
        for bad in ("yesterday", "2099-01-01"):
            with self.assertRaises(SystemExit): import_people.run(self.d, str(self.dir), bad, say=lambda *a: None)

    def test_an_invalid_address_is_left_out(self):
        self.write("people", [["account_id", "name", "title", "email", "email_state", "may_write"], ["A1", "Anna Reed", "CTO", "a@a.example", "Invalid", "yes"]]); self.run_it()
        self.assertEqual(self.d.execute("select email from people").fetchone()[0], "")

    def test_twice_makes_no_doubles_and_keeps_what_pat_chose(self):
        self.run_it()
        self.d.execute("insert into committee(account_id, person, role, chosen_by) values ('A1', 'A1:x-reed', 'budget', 'Pat')")
        self.d.execute("insert into signal_reviews(signal_id, answer) values (1, 'right')")
        count = lambda: [n(self.d, t) for t in ("people", "blocks", "contacts", "signal_details", "committee", "signal_reviews")]
        before = count(); self.run_it()
        self.assertEqual((count(), before), (before, [1, 2, 2, 1, 1, 1]))

    def test_a_closed_deal_goes_and_an_old_message_stays(self):
        self.run_it()
        self.write("contact_history", [["account_id", "kind", "date"], ["A2", "client", ""]]); self.run_it()
        self.assertEqual({(r[0], r[1]) for r in self.d.execute("select account_id, kind from contacts")}, {("A1", "written"), ("A2", "client")})

    def test_a_file_never_takes_away_what_the_daily_check_found(self):
        self.assertEqual(import_people.DAILY, guard.SOURCE)
        self.d.execute("insert into contacts(account_id, kind, what, source) values ('A2', 'client', 'Elmtree', ?)", (guard.SOURCE,))
        self.run_it()
        self.assertEqual({(r[0], r[1]) for r in self.d.execute("select account_id, kind from contacts")}, {("A1", "written"), ("A1", "open deal"), ("A2", "client")})

    def test_what_we_do_not_understand_stops_everything(self):
        self.write("contact_history", [["account_id", "kind"], ["A1", "blorp"]])
        with self.assertRaisesRegex(SystemExit, "blorp"): self.run_it()
        self.write("contact_history", [["account_id", "date"], ["A1", ""]])
        with self.assertRaisesRegex(SystemExit, "no column for kind"): self.run_it()
        self.assertEqual(n(self.d, "people"), 0)


class Pages(unittest.TestCase):
    def setUp(self):
        where = os.environ.get("TEST_DATABASE_URL")
        if not where:
            t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
            where = t.name + "/x.db"
            d = store.connect(where); example.fill(d, DAY); d.close()
        else:
            filled().close()
        self.web = TestClient(site.make(where, lambda: DAY), base_url="http://127.0.0.1")

    def test_every_page_opens(self):
        self.assertIn("3 companies are ready to write to", self.web.get("/").text)
        for i in range(1, 13):
            for tab in ("", "/committee", "/signals"):
                r = self.web.get(f"/companies/E{i:02d}{tab}")
                self.assertEqual(r.status_code, 200)
                self.assertNotIn("reports to", r.text.lower())
                for word in ("account_id", "None", "null", "enrichment"):
                    self.assertNotRegex(r.text, rf">\s*{word}\s*<")
        self.assertEqual(self.web.get("/companies/nobody").status_code, 404)
        self.assertEqual(self.web.get("/companies?page=x&state=%3Cb%3E&sort=;&new=1&q=%25").status_code, 200)
        self.assertEqual([self.web.get(p).status_code for p in ("/assets/brand.css", "/assets/logo-white.svg", "/static/app.css", "/assets/..%2f..%2frun.py")], [200, 200, 200, 404])

    def test_the_list_of_leads_opens_and_leads_on(self):
        r = self.web.get("/people?q=fennimore&email=verified"); self.assertEqual(r.status_code, 200); self.assertIn('href="/companies/E01/people/P0001"', r.text); self.assertNotRegex(r.text, r">\s*(None|null)\s*</(small|a|b)>")
        self.assertEqual(self.web.get("/companies/E01/people/P0001").status_code, 200)
        r = self.web.get("/people?country=Norway&rows=50&page=2").text; self.assertIn('href="/people?country=Norway&amp;page=4&amp;rows=50"', r); self.assertIn('<input type="hidden" name="rows" value="50">', r); self.assertEqual(r.count("<tr>"), 51)
        self.assertIn('href="/people?country=Norway&amp;page=2"', self.web.get("/people?country=Norway").text)
        for q in ("page=x&at=%3Cb%3E&q=%25", "q=nobodyatall"): self.assertEqual(self.web.get("/people?" + q).status_code, 200)

    def test_a_choice_stays_when_somebody_searches(self):
        r = self.web.get("/companies?signal=yes&new=1").text
        for f in ('name="signal" value="yes"', 'name="new" value="1"'): self.assertIn(f, r)
        self.assertIn('href="/companies?new=1" aria-current="true"', r); self.assertIn("12 companies in the database, 11 with a signal", r); self.assertIn("Skovlund", self.web.get("/companies").text)

    def test_the_page_of_a_person_leads_to_the_others(self):
        r = self.web.get("/companies/E01/people/P0001").text; self.assertIn("Others with a say there", r); self.assertNotIn('href="/companies/E01/people/P0001"', r); self.assertRegex(r, r'href="/companies/E01/people/P000[2-9]"')

    def test_the_pages_show_when_a_signal_was_added(self):
        for tab in ("", "/signals"):
            self.assertRegex(self.web.get("/companies/E01" + tab).text, r"Added on \d+ [A-Z][a-z]+ \d{4}, \d\d:\d\d")

    def test_a_headline_cannot_run(self):
        for path in ("/companies", "/companies/E12", "/companies/E12/signals"):
            r = self.web.get(path)
            self.assertNotIn("<script>alert", r.text); self.assertIn("&lt;script&gt;alert", r.text)
            self.assertIn("script-src 'self'", r.headers["content-security-policy"])

    def test_the_buttons_save_and_come_back(self):
        r = self.web.post("/companies/E01/signals/1?useful=1", data={"answer": "wrong company"}, follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/companies/E01/signals?useful=1#s1"))
        self.assertIn("Wrong company. Undo", self.web.get("/companies/E01/signals").text)
        r = self.web.post("/companies/E01/committee", data={"person": "P0003", "what": "in", "role": "problem"}, follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/companies/E01/committee?person=P0003#person"))
        self.assertIn("Set by Pat", self.web.get("/companies/E01/committee").text)
        self.assertEqual([self.web.post(p, data=d).status_code for p, d in (("/companies/E01/signals/99", {"answer": "right"}), ("/companies/E01/committee", {"person": "x", "what": "in"}), ("/companies/E01/committee", {}))], [404, 404, 422])

    def test_another_website_cannot_press_our_buttons(self):
        for h in ({"origin": "https://bad.example"}, {"sec-fetch-site": "cross-site"}, {"origin": "null"}):
            self.assertEqual([self.web.post(p, data=d, headers=h).status_code for p, d in (("/companies/E01/signals/1", {"answer": "right"}), ("/companies/E01/committee", {"person": "P0001", "what": "left"}))], [403, 403])

    def test_a_strange_address_does_not_reach_it(self):
        self.assertEqual(self.web.get("/companies", headers={"host": "bad.example"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
