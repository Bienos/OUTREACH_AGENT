"""treg finds the addresses: who is looked for, that nobody is paid for twice, what counts as found, and that the money has an end. A pretend treg, all people are invented."""
import datetime as dt
import unittest
from unittest import mock

import requests

from agents import closer, leads, treg
from engine import alarm, import_people

from . import test_messages
from .test_agents import DAY

NOW = dt.datetime(2026, 12, 29, 12)
MAIL = "Anna.Reed@northmoor.example"


def found(mail=MAIL, verdict="valid", cost=9000): return 200, {"output": {"email": mail}, "_treg": {"verification": {"verdict": verdict}, "charged_micro": cost}}, {"X-Treg-Cost-Micro": str(cost)}
def says(status, code="", **head): return status, {"error": code}, head


class Pretend:
    def __init__(self, *answers): self.answers, self.asked = list(answers), []
    def find(self, who, once):
        self.asked.append((who, once)); a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception): raise a
        return a


class Treg(test_messages.Base):
    def setUp(self):
        test_messages.Base.setUp(self)
        self.d.execute("update people set email = '', email_state = 'Missing'"); self.d.execute("update accounts set website = 'https://www.northmoor.example' where id = 'A1'"); closer.run(self.d, DAY)

    def go(self, *answers, now=NOW): self.api = Pretend(*answers); return treg.run(self.d, self.api, {}, now, DAY)
    def rows(self): return [tuple(r) for r in self.d.execute("select person_id, state, cost from treg")]
    def p(self): return tuple(self.d.execute("select email, email_state from people where id = 'C1'").fetchone())

    def test_an_address_is_found_and_counts_at_once(self):
        self.assertEqual(self.go(found()), {"verified": 1}); who, once = self.api.asked[0]
        self.assertEqual(who, {"full_name": "Anna Reed", "domain": "northmoor.example", "linkedin_url": "https://www.linkedin.com/in/c1"}); self.assertNotIn("C1", once)
        self.assertEqual((self.p(), self.rows()), ((MAIL.lower(), "Verified"), [("C1", "verified", 9000)]))
        self.assertIn(MAIL.lower(), self.d.execute("select line from outreach where account_id = 'A1'").fetchone()[0])             # the line knows it in the same run
        self.assertEqual(self.go(found()), {"treg": "nobody to look for"}); self.assertEqual(self.api.asked, [])
        a = leads.about(self.d)["treg"]; self.assertEqual(a["state"], "good"); self.assertIn("1: verified. This month it cost 0.01 of 5.00 dollars.", a["say"])

    def test_who_has_a_checked_address_is_never_looked_for(self):
        self.d.execute("update people set email = 'a@northmoor.example', email_state = 'Verified'"); closer.run(self.d, DAY); self.go(found()); self.assertEqual(self.api.asked, [])

    def test_only_a_checked_address_of_this_company_counts(self):
        for a, state in ((found(verdict="catch_all"), "not sure"), ((200, {"output": {"email": MAIL}}, {}), "not sure"), (found("anna@oldfirm.example"), "at another company"), ((200, {"output": {"email": None}, "_treg": {}}, {}), "no address found"), (says(404), "no address found"), (says(451, "opted_out"), "does not want to be found"), (says(402, "route_max_cost"), "too expensive"), ((402, {"detail": {"error": "route_max_cost"}}, {}), "too expensive"), (says(422), "not taken")):
            self.d.execute("delete from treg"); self.assertEqual(self.go(a), {state: 1}); self.assertEqual((self.p()[0], self.rows()[0][1]), ("", state))
            self.go(found(), now=NOW + dt.timedelta(days=9)); self.assertEqual(self.api.asked, [], state)                                # nobody is asked for twice

    def test_which_addresses_are_of_the_company(self):
        for mail, there, yes in (("a@northmoor.com", ["northmoor.com"], 1), ("a@mail.northmoor.com", ["northmoor.com"], 1), ("a@northmoor.co.uk", ["northmoor.com"], 1), ("a@mail.other.com", ["mail.northmoor.com"], 0), ("a@abc.com", ["abc.pl"], 0), ("a@gmail.com", ["northmoor.com"], 0), ("a@notnorthmoor.com", ["northmoor.com"], 0)):
            self.assertEqual(treg.ours(mail, there), bool(yes), mail)
        self.d.execute("insert into people(id, account_id, first, last, email, email_state) values ('C2', 'A1', 'Bo', 'Lind', 'bo@nmgroup.example', 'Verified')"); self.assertEqual(treg.sites(self.d, "A1"), ["nmgroup.example", "northmoor.example"])      # how the people there really write comes first

    def test_a_bounced_address_or_a_blocked_one_is_not_taken(self):
        self.d.execute("insert into blocks(kind, value) values ('email', ?)", (MAIL.lower(),)); self.assertEqual(self.go(found()), {"must not be used": 1}); self.assertEqual(self.p()[0], "")

    def test_a_broken_connection_asks_the_same_question_again(self):
        self.assertEqual(self.go(requests.Timeout()), {"asking": 1}); once = self.api.asked[0][1]; self.assertEqual(self.rows(), [("C1", "asking", 50000)])      # it may have cost the most
        self.assertEqual(self.go((200, found()[1], {"X-Treg-Cost-Micro": "0", "X-Treg-Original-Cost-Micro": "9000"}), now=NOW + dt.timedelta(hours=1)), {"verified": 1}); self.assertEqual((self.api.asked[0][1], self.rows()), (once, [("C1", "verified", 9000)]))

    def test_after_a_day_without_an_answer_it_is_over(self):
        self.go(says(202)); self.go(found(), now=NOW + dt.timedelta(hours=25)); self.assertEqual((self.api.asked, self.rows()), ([], [("C1", "no answer", 50000)]))

    def test_a_busy_treg_costs_nothing_and_waits_a_day(self):
        self.assertEqual(self.go(says(503)), {"later": 1}); self.assertEqual(self.rows(), [("C1", "later", 0)]); self.go(found(), now=NOW + dt.timedelta(hours=2)); self.assertEqual(self.api.asked, [])
        self.assertEqual(self.go(found(), now=NOW + dt.timedelta(hours=25)), {"verified": 1})

    def test_no_money_or_a_wrong_key_stops_and_says_so(self):
        for status, word in ((401, "TREG_TOKEN"), (402, "money"), (403, "treg.to")):
            a = self.go(says(status, "x")); self.assertEqual(a["stopped"], 1); self.assertIn(word, a["why"]); self.assertEqual(self.rows(), []); self.assertEqual(treg.about(self.d)["state"], "look")
        self.assertIn("The search for email addresses did not work 3 times in a row", alarm.quiet(self.d)[0]["say"])

    def test_the_money_and_the_day_have_an_end(self):
        self.d.execute("insert into treg(person_id, state, cost, at) values ('x', 'verified', 4960000, '2026-12-02 08:00:00')"); self.assertEqual(self.go(found()), {"the money for this month is used": 1}); self.assertEqual(self.api.asked, [])
        self.d.execute("delete from treg"); self.d.executemany("insert into treg(person_id, state, at) values (?, 'verified', '2026-12-29 08:00:00')", [(f"x{i}",) for i in range(treg.CFG["per_day"])])
        self.assertEqual(self.go(found()), {"wait for tomorrow": 1}); self.assertEqual(self.go(found(), now=NOW + dt.timedelta(days=1)), {"verified": 1})

    def test_when_nothing_is_found_only_one_goes_each_day(self):
        self.d.executemany("insert into treg(person_id, state, at) values (?, 'no address found', '2026-12-28 08:00:00')", [(f"x{i}",) for i in range(treg.CFG["empty"])]); self.assertTrue(treg.dry(self.d))
        self.d.execute("insert into treg(person_id, state, at) values ('y', 'no address found', '2026-12-29 08:00:00')"); self.assertEqual(self.go(found()), {"wait for tomorrow": 1})

    def crowd(self, n):
        for i in range(n):
            self.d.execute("insert into accounts(id, name, website) values (?, ?, ?)", (f"B{i:02}", f"Firm {i}", f"firm{i:02}.example")); self.d.execute("insert into people(id, account_id, first, last, country, email_state) values (?, ?, 'Bo', ?, 'Sweden', 'Missing')", (f"Q{i:02}", f"B{i:02}", f"Lind{i:02}"))
        return mock.patch.object(treg.emails, "waiting", lambda db: [{"account_id": f"B{i:02}", "person": {"contact_id": f"Q{i:02}"}} for i in range(n)])

    def test_several_at_once_and_everyone_gets_their_own_answer(self):
        class Each(Pretend):
            def find(self, who, once): self.asked.append((who, once)); return found(f"{who['full_name'].split()[1]}@{who['domain']}")
        with self.crowd(12), mock.patch.dict(treg.CFG, per_day=11): a = treg.run(self.d, Each(), {}, NOW, DAY)
        self.assertEqual(a, {"verified": 11, "wait for tomorrow": 1}); self.assertEqual({tuple(r) for r in self.d.execute("select id, email from people where id like 'Q%' and email <> ''")}, {(f"Q{i:02}", f"lind{i:02}@firm{i:02}.example") for i in range(11)})

    def test_it_stops_in_the_middle_when_nothing_is_found(self):
        with self.crowd(30):
            self.assertEqual(self.go(says(404)), {"no address found": treg.CFG["empty"], "nothing found, so it stops": 1}); self.assertTrue(treg.dry(self.d)); self.assertEqual(self.go(found()), {"wait for tomorrow": 20})

    def test_the_money_ends_in_the_middle(self):
        with self.crowd(30), mock.patch.dict(treg.CFG, month_usd=0.12): a = self.go(found(None, cost=20000)); self.assertEqual(a["the money for this month is used"], 1); self.assertLessEqual(treg.spent(self.d, NOW), 0.12); self.assertEqual(self.d.execute("select count(*) from treg where state = 'asking'").fetchone()[0], 0)

    def test_who_is_left_out(self):
        self.d.execute("update people set country = 'Germany'"); closer.run(self.d, DAY); self.assertEqual(self.go(found()), {"treg": "nobody to look for"})                     # no email may go there
        self.d.execute("update people set country = 'United Kingdom'"); closer.run(self.d, DAY)
        self.d.execute("insert into clay(person_id, theirs, state) values ('C1', 'C1', 'sent')"); self.assertEqual(self.go(found()), {"treg": "nobody to look for"}); self.d.execute("delete from clay")
        self.d.execute("insert into ways(account_id, person, way) values ('A1', 'C1', 'linkedin')"); self.assertEqual(self.go(found()), {"treg": "nobody to look for"}); self.d.execute("delete from ways")
        self.d.execute("update accounts set website = ''"); self.assertEqual(self.go(found()), {"no website": 1}); self.assertEqual(self.api.asked, [])

    def test_off_without_the_key(self):
        self.assertIn("missing", treg.run(self.d, None, {})["treg"]); self.assertEqual(self.d.execute("select count(*) from runs where agent = 'treg'").fetchone()[0], 0)
        with mock.patch.dict(treg.CFG, on=False): self.assertEqual(self.go(found()), {"treg": "off"})

    def test_a_person_with_a_new_number_is_not_paid_for_again(self):
        self.go(found(verdict="risky")); import_people.follow(self.d, "C1", "C9"); self.assertEqual(self.rows()[0][0], "C9")

    def test_the_door_sends_the_limit_and_follows_nobody(self):
        with mock.patch.object(requests.Session, "post") as post:
            post.return_value = mock.Mock(status_code=200, headers={}, json=lambda: []); self.assertEqual(treg.door({"TREG_TOKEN": " t "}).find({"domain": "a.example"}, "k")[:2], (200, {}))
        k = post.call_args.kwargs; self.assertEqual((k["headers"], k["allow_redirects"]), ({"X-Treg-Route-Max-Cost": "0.05", "Idempotency-Key": "k"}, False))


if __name__ == "__main__":
    unittest.main()
