import datetime as dt
import json
import re
import unittest
from unittest import mock

from agents import reader_ai
from engine import dashboard

from .test_agents import DAY, db, feed, go


class Page(unittest.TestCase):
    def setUp(self):
        self.d = db()
        go(self.d, feed("Northmoor Bank replaces its core banking system", "Quillfeather replaces its core banking system"), feed("We are moving to the cloud with a new cloud migration programme </script><b>"))

    def sheet(self, account="A1", signal="Replacing an old system", day="2026-12-20", link="https://paper.example/x", title="From the sheet"):
        return self.d.execute("insert into signals(account_id, signal, title, published, link) values (?,?,?,?,?) returning id", (account, signal, title, day, link)).fetchone()[0]

    def test_numbers_come_from_the_database(self):
        n = dashboard.collect(self.d, DAY, {})
        saved = self.d.execute("select count(*) from signals where source_id is not null").fetchone()[0]
        self.assertGreater(saved, 0)
        self.assertEqual((n["total"]["all"], n["trust"]["link"]), (saved, saved))
        self.assertEqual((n["finds"]["reader"], n["sources"]["read"], n["trust"]["reviewed"]), (1, 2, 0))

    def test_signals_from_the_sheet_are_in_the_list(self):
        before = dashboard.collect(self.d, DAY, {})["total"]["all"]
        self.sheet()
        d = dashboard.collect(self.d, DAY, {})
        self.assertEqual(d["total"]["all"], before + 1)
        got = dashboard.view("signals", d, {"trust": "waiting"})["list"]["rows"]
        self.assertEqual([(r["title"], r["fits"], r["trust"]) for r in got], [("From the sheet", "yes", "waiting")])
        self.assertGreater(got[0]["points"], 0)

    def test_every_signal_carries_the_time_it_was_added(self):
        self.sheet(); self.d.execute("update signals set saved_at = '2026-12-29 14:05:09'")
        d = dashboard.collect(self.d, DAY, {})
        self.assertEqual({r["saved"] for r in dashboard.view("signals", d, {"group": "all"})["list"]["rows"]} | {r["saved"] for r in dashboard.view("overview", d, {})["fresh"]}, {"2026-12-29 14:05:09"})

    def test_every_signal_is_trusted_by_the_same_words(self):
        self.assertEqual([dashboard.trust(*a) for a in ((True, "certain", ""), (True, "likely", ""), (False, "certain", "named"), (False, "certain", "not named"), (False, "certain", "waiting"), (False, "certain", "said no"))], ["ok", "read", "ok", "read", "waiting", "closed"])

    def test_filters_pages_and_nonsense_in_the_address(self):
        for n in range(120):
            self.sheet(title=f"Item {n}", day=f"2026-11-{n % 28 + 1:02d}")
        d = dashboard.collect(self.d, DAY, {})
        see = lambda **q: dashboard.view("signals", d, q)["list"]
        self.assertEqual((see(**{"trust": "waiting"})["found"], see(**{"trust": "waiting"})["pages"], len(see(**{"trust": "waiting"}, page="3")["rows"])), (120, 3, 20))
        self.assertEqual([see(page=p)["page"] for p in ("0", "-1", "x", "²", "999999")], [1, 1, 1, 1, 3])
        self.assertEqual((see(q="item 119")["found"], see(country="Atlantis")["found"]), (1, 0))
        days = [r["date"] for r in see(sort="new")["rows"]]
        self.assertEqual(days, sorted(days, reverse=True))

    def test_a_decision_is_never_cut_off(self):
        """In a browser with bigger letters the last letter of Approved was gone, so open and approved looked the same."""
        html = dashboard.page("/outreach", dashboard.collect(self.d, DAY, {}), "")
        columns = re.search(r"\.list \.act\{display:grid;grid-template-columns:([^}]*)\}", html)[1]
        self.assertEqual((columns.count("minmax("), columns.count("minmax(max-content,")), (3, 3))              # no button gets narrower than its word
        self.assertIn(".list .on::before", html)                                                                # and a decided one has a tick, not only another colour

    def test_the_pink_outline_belongs_to_the_search_only(self):
        """Ask them on a company page has the class ask too, and the outline of the search went around the whole window."""
        look = (dashboard.HERE / "assets" / "brand.css").read_text()
        self.assertEqual({who.strip() for who, what in re.findall(r"([^{}]*\.ask[^{}]*)\{([^{}]*)\}", look) if "var(--pink)" in what}, {".filters .ask", ".filters .ask:focus-within"})

    def test_no_page_takes_the_word_for_working_now(self):
        """The line on top says .live.now while an agent works. Start had a grid with the name .now, and the grid pulled that line apart."""
        for f in dashboard.HERE.glob("*.html"):
            self.assertNotRegex("".join(re.findall(r"<style>(.*?)</style>", f.read_text(), re.S)), r"(?<![\w.])\.now\b", f.name)

    def test_the_search_keeps_its_own_border(self):
        """The outline was a box behind the search, and its white covered the dark border on the right and at the bottom. A shadow is only drawn outside the border."""
        look = (dashboard.HERE / "assets" / "brand.css").read_text()
        self.assertNotRegex(look, r"\.ask[^{},]*::(before|after)")
        self.assertRegex(look, r"\.filters \.ask\{[^}]*border:2px solid var\(--navy\);box-shadow:")

    def test_every_page_can_be_written_also_when_empty(self):
        self.sheet()
        for d in (dashboard.collect(self.d, DAY, {}), dashboard.collect(db(), DAY, {})):
            for path in dashboard.PAGES:
                html = dashboard.page(path, d, "q=%3C/script%3E&page=2&need=data&by=country&who=all")
                json.loads(re.search(r'id="data">(.*?)</script>', html, re.S)[1])
                self.assertNotRegex(html, "<!--[A-Z]+-->")

    def test_every_page_stands_on_the_path_and_leads_to_the_next_step(self):
        steps = dashboard.FLOW["steps"]
        placed = [p for s in [*steps, dashboard.FLOW["book"], dashboard.FLOW["room"]] for p, _ in s["pages"]]
        self.assertEqual(sorted(placed), sorted([*(set(dashboard.PAGES) - {"/"}), "/companies", "/people"]))          # no page is lost, none stands twice
        for n, s in enumerate(steps):
            for path, _ in s["pages"]:
                self.assertEqual(dashboard.menu(path).count("aria-current=step"), 1)
                self.assertIn(f"Step {n + 1} of 3: {s['name']}", dashboard.crumbs(path))
                self.assertIn(f'href="{steps[(n + 1) % 3]["pages"][0][0]}"', dashboard.onward(path))
        self.assertEqual((dashboard.crumbs("/"), dashboard.guide("/checks"), dashboard.onward("/checks")), ("", "", ""))

    def test_choosing_and_writing_are_no_steps_and_companies_and_leads_are_always_in_the_menu(self):
        self.assertEqual([s["name"] for s in dashboard.FLOW["steps"]], ["Find", "Send", "Talk"])
        for path in [*dashboard.PAGES, "/companies", "/people"]:
            self.assertEqual([dashboard.menu(path).count(f'href="{p}"') for p in ("/companies", "/people")], [1, 1], path); self.assertEqual(dashboard.menu(path).count("aria-current="), 1, path)
        for path, on in (("/companies", "/companies"), ("/people", "/people"), ("/leads", "/people")): self.assertIn(f'href="{on}" aria-current=page', dashboard.menu(path))
        self.assertEqual({a[0] for s in dashboard.FLOW["steps"] for a in s["agents"]} >= {"closer", "writer", "guard"}, True)          # the start page still shows what they did

    def test_the_picture_on_how_to_has_words_for_every_stage_and_keeps_to_the_rules(self):
        html, story = dashboard.page("/how-to", dashboard.collect(db(), DAY, {})), {s["id"]: s for s in dashboard.FLOW["story"]}
        self.assertEqual(json.loads(re.search(r'id="data">(.*?)</script>', html, re.S)[1])["story"], dashboard.FLOW["story"])
        art = html.split("ART = {", 1)[1].split("$('six')", 1)[0]
        for i, s in story.items():
            used = set(re.findall(r"\bw\.(\w+)", next(x for x in art.split("\n") if x.strip().startswith(i + ":"))))
            self.assertEqual(used, set(s) - {"id", "name", "busy", "done", "does", "yours", "page"}, i)        # nothing missing in the picture, nothing written for nobody
            self.assertIn(s["page"][0], dashboard.PAGES)
        self.assertEqual([story["find"]["quote"].count("[["), sum(t.count("[[") for t in story["write"]["text"])], [1, 1])        # the reason is marked in the news and in the email
        # what it shows is how the engine really works: the most points, the roles and the days
        self.assertEqual([p[2] for p in story["assess"]["points"]], [50, 20])
        roles = {r["name"] for r in json.loads((dashboard.HERE.parent / "config" / "committee.json").read_text())["roles"]}
        self.assertLessEqual({job for _, job in story["people"]["people"][1:]}, roles)
        plan = json.loads((dashboard.HERE.parent / "config" / "campaigns.json").read_text())["plans"]["both"]
        self.assertEqual(story["write"]["days"][1:-1], [when.removeprefix("Day ") for when, _, by in plan if by == "lemlist"])
        self.assertIn(story["write"]["campaign"], [c["name"] for c in dashboard.BOXES.values()])

    def test_every_page_has_the_same_bar_with_the_steps_and_the_search(self):
        d = dashboard.collect(self.d, DAY, {})
        for path in dashboard.PAGES:
            html = dashboard.page(path, d); self.assertEqual((html.count('class="bar"'), html.count('class="find"') * html.count('class="waves"'), dashboard.bar(path).count("aria-current=")), (1, 1, 1), path)
        self.assertEqual(dashboard.menu("/").count('class="icon"'), 4)                     # on a phone Start, Companies, Leads and the engine room have a sign and no number

    def test_the_start_page_counts_what_waits(self):
        d = dashboard.collect(self.d, DAY, {})
        d["lines"] = [{"account_id": a, "state": s, "person": {"contact_id": "C" + a}} for a, s in (("1", "Ready"), ("2", "Ready"), ("3", "Wait"))]
        d["decided"] = {"1": {"account_id": "1", "person": "C1", "decision": "approve", "note": ""}}
        d["messages"], d["replies"], d["talks"] = [{"state": "needs pat", "problems": ["x"]}, {"state": "draft", "problems": []}, {"state": "approved", "route": "email", "waits": True}, *({"state": "approved", "route": "linkedin", "open_step": True, "linkedin": x} for x in ("", "written", "helper", "invited"))], [{"state": "open"}, {"state": "done"}], [{"due": True}, {"due": False, "quiet": True}]
        n = dashboard.view("overview", d, {})["count"]
        self.assertEqual((n["choose"], n["write"], n["talk"], n["due"], n["quiet"], n["send"], n["hand"]), (1, 1, 1, 1, 1, 1, 2))          # with Linked Helper, or invited and no yes yet: nothing to do

    def test_only_texts_that_need_a_person_are_held_back(self):
        """'114 sets of texts need a look', but 77 had passed every check and only waited for the end of the run."""
        for want, m in ((False, {"state": "draft"}), (True, {"state": "draft", "changed": True}), (True, {"state": "draft", "note": "Took it back"}), (True, {"state": "needs pat", "problems": ["x"]}), (True, {"state": "sending"}), (False, {"state": "approved"})):
            self.assertEqual(dashboard.held(m), want, m)
        with mock.patch.dict(dashboard.APPROVE, {"texts": False}): self.assertTrue(dashboard.held({"state": "draft"}))       # without the engine every text waits for a person

    def test_every_company_stands_at_one_stage_and_the_furthest_one_counts(self):
        self.sheet("A1"); self.sheet("A2"); d = dashboard.collect(self.d, DAY, {})
        put = lambda state, messages=(), replies=(): d.update(lines=[{"account_id": "A1", "state": state, "steps": ["Find someone in Norway"]}], messages=[{"account_id": "A1", "state": s} for s in messages], replies=[{"account_id": "A1", "kind": k} for k in replies])
        for want, *has in (("ready", "Ready"), ("texts", "Ready", ["draft"]), ("sent", "In lemlist", ["in lemlist"]), ("no", "Not now", ["draft"]), ("rest", "Wait"), ("missing", "One step missing"), ("sent", "In lemlist", ["in lemlist"], ["away"]), ("talk", "Wait", ["in lemlist"], ["no"])):
            put(*has); self.assertEqual(dashboard.stages(d)["A1"], want, has)
        put("One step missing"); v = dashboard.view("signals", d, {"stage": "missing"})
        self.assertNotIn("Where these companies stand", dashboard.page("/signals", d))                       # that count stands on Start only
        self.assertEqual({r["account_id"] for r in v["list"]["rows"]}, {"A1"}); self.assertEqual(dashboard.view("overview", d, {})["lack"], [("Find someone in the right country", 1)])
        self.assertEqual(sum(s["n"] for s in v["stages"]), len({r["account_id"] for r in d["rows"]}))

    def test_signals_and_campaign_boxes_have_the_same_categories(self):
        ids = [t["id"] for t in dashboard.view("signals", dashboard.collect(self.d, DAY, {}), {})["tabs"]]
        self.assertEqual(ids, ["best", *dashboard.BOXES, "tender"])
        for path in dashboard.PAGES:
            if path != "/": self.assertIn(dashboard.FLOW["tabs"][path], dashboard.crumbs(path))

    def test_the_plan_reads_each_source_once_and_keeps_the_batch_size(self):
        now = dt.datetime(2026, 12, 29, 12, 30)
        s = [dict(id=str(n), address="https://a.example", reader="rss", group="News", active=n > 0, every_hours=24, next_at="2026-12-29T10:00:00") for n in range(901)]
        s.append(dict(s[1], id="late", next_at="2026-12-30T05:00:00"))
        p = dashboard.plan(s, now)
        self.assertEqual((p[0]["at"], [x["n"] for x in p[:4]], sum(x["n"] for x in p)), ("2026-12-29 13:10:00", [400, 400, 100, 0], 901))

    def test_the_reader_shows_what_it_did(self):
        say = lambda: dashboard.collect(self.d, DAY, {})["stages"]["reader"]["say"]
        self.assertEqual(say(), "Has not run yet")
        reader_ai.run(self.d, limit=0, key="test")
        self.assertEqual(say(), "Has not run yet")
        reader_ai.run(self.d, ask=lambda t, k: dict(useful=False, company="", country="", signal="None", exact_words=""), key="test")
        self.assertEqual(say(), "Finished its last run")

    def test_what_compact_hides_stands_in_the_open_row(self):
        """The compact list leaves things out, on a phone also the date and the trust. Nothing may be lost: Read it here shows all of it."""
        html = dashboard.page("/signals", dashboard.collect(self.d, DAY, {}))
        self.assertIn("dense('bar2', 'signals', 'signals')", html); self.assertIn('id="bar2"', html); self.assertIn('id="signals"', html)
        facts = re.search(r"const facts = s => (.*)", html)[1]
        for name in ("Date of the signal", "Added", "Size", "Sector", "Is it the right company", "Does it fit us"):
            self.assertIn(f"['{name}'", facts)

    def test_compact_outreach_keeps_the_decision_and_loses_nothing(self):
        html = dashboard.page("/outreach", dashboard.collect(self.d, DAY, {}), "")
        self.assertIn("dense('bar2', 'leads', 'outreach')", html); self.assertIn('id="bar2"', html); self.assertIn('id="leads"', html)
        self.assertRegex(html, r"pair\('The company', \[x\.company, x\.sector, x\.country, x\.people")          # what Compact hides stands in the open row
        hidden = [rule for rule in re.findall(r"([^{}]*)\{display:none(?:!important)?\}", html) if ".tight" in rule]
        self.assertTrue(hidden); self.assertFalse([rule for rule in hidden if re.search(r"\.(act|ways|only)\b", rule)])

    def test_a_headline_cannot_break_the_page(self):
        self.d.execute("update signals set title = '</script><script>alert(1)</script>'")
        d = dashboard.collect(self.d, DAY, {})
        html = dashboard.page("/signals", d)
        self.assertEqual(html.count("</script>"), dashboard.page("/signals", dashboard.collect(db(), DAY, {})).count("</script>"))
        self.assertIn("alert(1)", json.loads(re.search(r'id="data">(.*?)</script>', html, re.S)[1])["list"]["rows"][0]["title"])

    def test_which_reason_comes_first(self):
        self.d.execute("delete from signals")
        for n in range(20):
            self.d.execute("insert into accounts(id, name, country, sector, people) values (?,?,'Norway','Banking',9000)", (f"B{n}", f"Bank {n}"))
            self.sheet(f"B{n}", "New technology chief", "2026-11-10"); self.sheet(f"B{n}", "Replacing an old system", "2026-12-10"); self.sheet(f"B{n}", "Replacing an old system", "2026-12-12"); self.sheet(f"B{n}", "One open job", "2026-10-20")
        self.assertEqual(dashboard.order(self.d, DAY)["order"], [{"first": "leader", "then": "system", "share": 100, "n": 20, "days": 30}])          # one open job is too weak to count

    def test_patterns_and_signals_lead_to_each_other(self):
        self.sheet("A1", "Several open jobs", "2026-12-20", title="Looks for two Java developers and a data engineer"); self.sheet("A2", "Open tender", "2026-12-20", title="Fjordkraft buys a new data platform"); self.sheet("A2", "Open tender", "2026-01-20", title="A data platform, long ago")
        d = dashboard.collect(self.d, DAY, {}); see = lambda **q: {r["title"] for r in dashboard.view("signals", d, q)["list"]["rows"]}
        self.assertEqual((see(need="data"), see(topic="data.platform"), see(tech="Java"), see(role="Data engineer")), ({"Looks for two Java developers and a data engineer", "Fjordkraft buys a new data platform"}, {"Fjordkraft buys a new data platform"}, *[{"Looks for two Java developers and a data engineer"}] * 2))
        self.assertIn(("data", 2), dashboard.view("signals", d, {"group": "all"})["choices"]["need"]); self.assertEqual(see(need="nonsense"), set())
        one = dashboard.view("patterns", d, {"need": "data"})["demand"]["one"]
        self.assertEqual((one["n"], one["how"], {x["title"] for x in one["examples"]}), (2, {"outside": 1, "hires": 1, "plans": 0, "does": 0}, see(need="data")))

    def test_why_a_source_was_not_read(self):
        for state, want in {"read": "read", "said no: robots.txt says no": "no", "said no: news.example asked us to slow down": "no", "failed: HTTPError 404 Client Error": "failed"}.items():
            self.assertEqual(dashboard.source_state(state, "2026-12-29")[0], want)
        self.assertEqual(dashboard.source_state("", None)[0], "never")


if __name__ == "__main__":
    unittest.main()
