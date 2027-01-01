"""The file with the people for lemlist, the engine that sees who was imported there, and the switch by_hand that takes the buttons away. And a source that lets no program in is no reason to drop a signal. All names are invented."""
import csv
import datetime as dt
import io
import json
from unittest import mock

from agents import closer, desk, lemlist, pusher, store
from engine import company, outreach, score

from . import test_messages
from .test_agents import DAY


class ByHand(test_messages.Base):
    def setUp(self):
        super().setUp(); self.write(); self.act("approve")
        for k, v in (("by_hand", True), ("on", True)): p = mock.patch.dict(lemlist.CFG, {k: v}); p.start(); self.addCleanup(p.stop)

    def rows(self, **k): return list(csv.DictReader(io.StringIO(lemlist.file(self.d, today=DAY, **k).lstrip("\ufeff"))))
    def go(self): self.api = test_messages.Fake(); return lemlist.run(self.d, DAY, self.api, test_messages.Adding.ENV)

    def test_today_send_works_and_only_his_press_sends(self):
        c = json.loads((store.ROOT / "config" / "lemlist.json").read_text()); self.assertEqual((c["by_hand"], c["wait_for_click"]), (False, True))
        with mock.patch.dict(lemlist.CFG, by_hand=False):
            self.d.execute("update messages set note = ?", (lemlist.WAITS,)); self.assertEqual(self.go()["added"], 0); self.assertEqual(len(self.rows()), 1)      # nobody pressed, so nobody goes, and the file is there
            self.assertEqual(desk.push(self.d, {"id": str(self.m()["id"]), "until": "9999", "made_at": str(self.m()["made_at"]), "state": "approved"}, DAY), ""); self.assertEqual(self.go()["added"], 1); self.assertEqual(self.rows(), [])

    def test_nothing_goes_in_and_no_button_works(self):
        self.d.execute("update messages set note = ''"); self.d.execute("insert into launches(message_id, approved_at) select id, approved_at from messages")
        self.assertIn("imports them himself", self.go()["adding people"]); self.assertEqual((self.api.added, self.api.launched, self.m()["state"]), ([], [], "approved"))
        self.assertIn("Download the file", desk.push(self.d, {"all": "1"}, DAY)); self.assertIn("switched off", pusher.ask(self.d, "modernise", ""))
        self.d.execute("insert into pushed(box, plan) values ('modernise', '{}')")
        with mock.patch.object(pusher, "work") as work: lemlist.run(self.d, DAY, test_messages.Fake(), {**test_messages.Adding.ENV, "LEMLIST_API_KEY": "x"})
        work.assert_not_called()

    def test_the_file_has_the_person_and_the_texts(self):
        r, = self.rows(); self.assertEqual((r["email"], r["firstName"], r["campaign"], r["signalId"]), ("c1@northmoor.example", "Anna", "Replaces or builds a system", str(self.m()["signal_id"])))
        self.assertTrue(r["sigSubject"] and r["sigBody1"] and r["liMessage"]); self.assertEqual((len(self.rows(box="modernise")), self.rows(box="ai"), self.rows(way="linkedin")), (1, [], []))
        closer.decide(self.d, "A1", "C1", "skip", ""); self.assertEqual(self.rows(), [])

    def test_people_without_email_have_a_file_of_their_own(self):
        self.d.execute("delete from messages"); self.d.execute("update people set country = 'Germany'"); closer.run(self.d, DAY); self.write(); self.d.execute("update messages set state = 'approved', approved_at = '2026-12-29 10:00:00'"); self.assertEqual(self.m()["route"], "linkedin")      # the pretend AI writes emails too, and the file leaves them out
        r, = self.rows(way="linkedin"); self.assertTrue(r["liMessage"] and r["linkedinUrl"]); self.assertNotIn("email", r); self.assertNotIn("sigBody1", r); self.assertEqual(self.rows(), [])

    def test_who_is_blocked_or_has_no_address_is_not_in_it(self):
        self.d.execute("insert into blocks(kind, value) values ('email', 'c1@northmoor.example')"); self.assertEqual(self.rows(), [])
        self.d.execute("delete from blocks"); self.d.execute("update people set email_state = 'Unverified'"); self.assertEqual(self.rows(), [])

    def test_who_was_imported_is_found_again(self):
        put = lambda c, made: (self.d.execute("insert into campaigns(id, name, status, created_at) values (?, ?, 'running', ?)", (c, c, made)), self.d.execute("insert into campaign_people(campaign_id, lead_id, email) values (?, ?, 'C1@northmoor.example')", (c, "lea_" + c)))
        put("cam_old", "2026-11-01"); self.assertEqual(lemlist.taken(self.d, DAY, {"cam_1"}), 0); self.assertEqual(self.m()["state"], "approved")        # an older campaign of Pat, from before these texts
        put("cam_new", str(dt.date.today() + dt.timedelta(days=1))); self.assertEqual(lemlist.taken(self.d, DAY, {"cam_1"}), 1); m = self.m(); self.assertEqual((m["state"], m["lead_id"], m["sent_at"]), ("in lemlist", "lea_cam_new", DAY.isoformat()))
        self.assertEqual((self.rows(), lemlist.taken(self.d, DAY, {"cam_1"})), ([], 0))


class NotOpened(test_messages.Base):
    def line(self, state, **k):
        self.d.execute("delete from checks"); self.d.execute("insert into checks(signal_id, state, tries) select id, ?, 1 from signals", (state,)); self.d.execute("update signals set source_id = null, sure = 'certain'")
        for f, v in k.items(): self.d.execute(f"update signals set {f} = ?", (v,))
        closer.run(self.d, DAY); return json.loads(self.d.execute("select line from outreach where account_id = 'A1'").fetchone()[0])

    def test_a_site_that_lets_no_program_in_holds_nobody_back(self):
        day = dt.date.today() - dt.timedelta(days=5)
        for state in ("said no", "no answer"):
            x = self.line(state, published=day.isoformat()); self.assertEqual(x["proof"], company.UNSEEN, state); self.assertNotIn(outreach.OPEN + ".", x["state_why"]); self.assertIn(outreach.UNSEEN, x["watch"])
        for state in ("not named", "gone"): self.assertEqual(self.line(state, published=day.isoformat())["proof"], "Not opened yet", state)
        old = (dt.date.today() - dt.timedelta(days=score.CFG["unseen_days"] + 1)).isoformat(); self.assertEqual(self.line("said no", published=old)["proof"], "Not opened yet")
