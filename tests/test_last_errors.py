"""The last errors of the big review of 1 January 2027: double companies, one word in a headline, texts that can't go out, and failures that nobody saw. All companies are invented."""
import json
import unittest

from agents import desk, guard, lemlist
from agents.matcher import vague
from engine import alarm, join, message, outreach

from .test_agents import DAY, db

NEW = "found by the Searcher"


class Joined(unittest.TestCase):
    """A second entry of a company goes into the first one by itself, in every run."""
    def setUp(self): self.d = db(); self.addCleanup(self.d.close); self.d.execute("delete from sources"); self.d.execute("delete from accounts")
    def firm(self, i, name, country="Sweden", site="", origin=NEW): self.d.execute("insert into accounts(id, name, country, website, origin) values (?,?,?,?,?)", (i, name, country, site, origin)); self.d.commit()
    def left(self): return {r[0] for r in self.d.execute("select id from accounts")}

    def test_the_same_name_in_the_same_country(self):
        self.firm("A1", "Brackenholm", origin="lead database"); self.firm("N1", "Brackenholm Aktiebolag"); self.d.execute("insert into signals(account_id, signal, title) values ('N1', 'x', 'y')")
        self.assertEqual(join.auto(self.d), {"companies joined": 1}); self.assertEqual(self.left(), {"A1"}); self.assertEqual(self.d.execute("select account_id from signals where title = 'y'").fetchone()[0], "A1"); self.assertEqual(join.auto(self.d), {})

    def test_two_new_entries_the_older_one_stays(self):
        self.firm("N1", "Brackenholm AB"); self.firm("N2", "Brackenholm Aktiebolag"); self.assertEqual(join.auto(self.d), {"companies joined": 1}); self.assertEqual(self.left(), {"N1"})

    def test_the_same_website_needs_a_name_that_begins_the_same(self):
        self.firm("A1", "Quillfeather", "Germany", "quillfeather.example", "lead database"); self.firm("N1", "Quillfeather Rock Tools", "", "https://www.quillfeather.example/")
        self.firm("N2", "Office for Passports of the Ministry of Inner Affairs", "Poland", "https://www.state.example/a"); self.firm("N3", "Medical Institute of the Ministry of Inner Affairs", "Poland", "https://www.state.example/b")
        join.auto(self.d); self.assertEqual(self.left(), {"A1", "N2", "N3"})

    def test_what_is_not_sure_stays_for_a_person(self):
        self.firm("A1", "Brackenholm", origin="lead database"); self.firm("N1", "Brackenholm", "Austria"); self.firm("N2", "Brackenholm", ""); self.assertEqual(join.auto(self.d), {}); self.assertEqual(self.left(), {"A1", "N1", "N2"})

    def test_an_entry_somebody_works_with_stays(self):
        self.firm("A1", "Brackenholm", origin="lead database"); self.firm("N1", "Brackenholm AB"); self.d.execute("insert into people(id, account_id, first, last) values ('p', 'N1', 'Ida', 'Moe')"); self.d.commit()
        self.assertEqual(join.auto(self.d), {"left alone, somebody works with it": 1}); self.assertEqual(self.left(), {"A1", "N1"})


class OneWord(unittest.TestCase):
    def test_a_longer_name_or_an_abbreviation_is_not_the_company(self):
        for title, word in (("Tarnhelm Wires & Cables Appoints a CTO", "Tarnhelm"), ("Startup brings insights into QRN damage", "QRN"), ("Tarnhelm Qatar Acquires a Startup", "Tarnhelm")): self.assertTrue(vague(title, title.index(word), word), title)

    def test_an_ordinary_headline_still_counts(self):
        for title in ("Tarnhelm Names New CIO", "Tarnhelm ernennt neuen CTO", "Tarnhelm Accelerates AI Strategy", "Tarnhelm Group Acquires a Startup", "Tarnhelm: neuer Vorstand", "QRN appoints a CIO", "New CTO at Tarnhelm"): w = "QRN" if "QRN" in title else "Tarnhelm"; self.assertFalse(vague(title, title.index(w), w), title)


class OnHold(unittest.TestCase):
    def setUp(self): self.d = db(); self.addCleanup(self.d.close)
    def text(self, i, state="Ready", person="p", linkedin="", route="email"):
        self.d.execute("insert or ignore into accounts(id, name, country) values (?, ?, '')", (i, f"Firm {i}")); self.d.execute("insert into outreach(account_id, state, person, score, line) values (?, ?, ?, 50, '{}')", (i, state, person)); return self.d.execute("insert into messages(account_id, person, signal_id, route, state, approved_at, note, linkedin) values (?, 'p', 's', ?, 'approved', '2026-12-28', ?, ?) returning id", (i, route, lemlist.WAITS, linkedin)).fetchone()[0]

    def test_only_who_can_get_it_is_counted(self):
        good, cold, other, going = self.text("A1"), self.text("A2", "Not now"), self.text("A3", person="q"), self.text("A4", "In sequence", linkedin="invited", route="linkedin")
        self.assertEqual(message.on_hold(self.d), {cold, other})                          # who was invited on LinkedIn still gets the second message

    def test_send_leaves_them_out(self):
        for i, state in (("B1", "Ready"), ("B2", "Not now")): self.text(i, state)
        self.d.execute("insert into people(id, account_id, first, last, email, email_state) values ('p', 'B1', 'Ida', 'Moe', 'ida@tarnhelm.example', 'Verified')"); self.d.commit()
        self.assertEqual(desk.push(self.d, {"all": "1", "until": "9", "n": "1"}, DAY), ""); self.assertEqual([r[0] for r in self.d.execute("select account_id from messages where note = ''")], ["B1"])

    def test_the_country_of_the_person_decides_about_the_email(self):
        p = {"email": "a@b.example", "email_state": "Verified", "linkedin": "", "country": "Germany"}; self.assertEqual(outreach.channel(p, "United Kingdom")[0], ""); self.assertEqual(outreach.channel({**p, "country": "United Kingdom"}, "Germany")[0], "Email")


class Stops(unittest.TestCase):
    def test_a_stop_that_was_none_is_taken_back_but_not_the_list_of_lemlist(self):
        d = db(); self.addCleanup(d.close); r = {"email": "Ida@Tarnhelm.example", "linkedin": "https://www.linkedin.com/in/ida-moe"}
        for v, s in (("ida@tarnhelm.example", "Answer in lemlist"), ("ida-moe", "Answer on LinkedIn, through Linked Helper")): d.execute("insert into blocks(kind, value, note, source) values ('x', ?, '', ?)", (v, s))
        self.assertEqual(lemlist.unstop(d, r), 2); d.execute("insert into blocks(kind, value, note, source) values ('email', 'ida@tarnhelm.example', '', ?)", (guard.SOURCE,)); self.assertEqual(lemlist.unstop(d, r), 0)


class OwnDrafts(unittest.TestCase):
    def test_people_in_our_own_old_draft_still_count(self):
        class Api:
            def get(self, path, **k): return ([{"_id": "ours", "name": "Ours", "status": "draft", "createdAt": "2026-01-01"}, {"_id": "old", "name": "Old", "status": "draft", "createdAt": "2026-01-01"}] if not k.get("offset") else []) if path == "campaigns" else [{"email": "a@b.example"}] if "export/leads" in path else []
        self.assertEqual([x["campaign"] for x in guard.lemlist(Api(), DAY, {"ours"})["leads"]], ["Ours"]); self.assertEqual(guard.lemlist(Api(), DAY)["leads"], [])


class Quiet(unittest.TestCase):
    def setUp(self): self.d = db(); self.addCleanup(self.d.close); self.d.execute("delete from runs")
    def run_of(self, agent, at, **n): self.d.execute("insert into runs(agent, started, ended, numbers) values (?, ?, ?, ?)", (agent, at, at, json.dumps(n)))

    def test_the_same_trouble_three_times_in_a_row(self):
        for h, n in ((8, {"added": 1}), (9, {"tries again": 1}), (10, {"tries again": 1})): self.run_of("sheet", f"2026-12-30 {h:02}:00:00", **n)
        self.assertEqual(alarm.quiet(self.d), []); self.run_of("sheet", "2026-12-30 11:00:00", **{"tries again": 1}); a = alarm.quiet(self.d); self.assertEqual((len(a), a[0]["new"]), (1, True))
        self.run_of("sheet", "2026-12-30 12:00:00", **{"tries again": 1}); self.assertFalse(alarm.quiet(self.d)[0]["new"]); self.run_of("sheet", "2026-12-30 13:00:00"); self.assertEqual(alarm.quiet(self.d), [])          # one mail, not one every hour

    def test_a_step_that_does_not_start_any_more(self):
        self.run_of("lemlist", "2026-12-30 08:00:00"); self.run_of("searcher", "2026-12-30 12:00:00"); self.assertEqual(alarm.quiet(self.d), []); self.run_of("searcher", "2026-12-30 17:00:00"); a = alarm.quiet(self.d); self.assertEqual((len(a), a[0]["new"]), (1, True))

    def test_a_step_that_never_ran_is_not_missed(self): self.run_of("searcher", "2026-12-30 17:00:00"); self.assertEqual(alarm.quiet(self.d), [])


if __name__ == "__main__":
    unittest.main()
