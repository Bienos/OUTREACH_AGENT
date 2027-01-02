import base64
import datetime as dt
import io
import pathlib
import tempfile
import threading
import time
import unittest
from unittest import mock

import requests
from PIL import Image

from agents import beside, faces, finder, logos, profiles, store
from agents.readers import Refused
from engine import company, example
from engine.text import slug

from web import app

from . import test_serve
from .test_company import DAY, empty

JPG = b"\xff\xd8\xff\xe0 a face"
NOW = dt.datetime.now(dt.timezone.utc)
def no(code=403): e = Refused(f"answered {code}"); e.code = code; return e
GREY = "https://static.licdn.com/aero-v1/sc/h/grey"


def link(who): return f"https://media.licdn.com/dms/image/v2/{who}/profile-displayphoto-shrink_200_200/0/1?e=2&t=x"


class People:
    """lemlist's people database, with invented people"""
    def __init__(self, rows=None, error=None): self.rows, self.error, self.asked = rows, error, []
    def search(self, what, filters, fields):
        self.asked.append(filters["leadLinkedInSlug"])
        if self.error: raise self.error
        return {"results": self.rows if self.rows is not None else [{"linkedin_short": s, "lead_logo_url": link(s), "headline": "I run the platform", "experiences": [{"title": "CTO", "company_name": "Northmoor", "order_in_profile": 1}]} for s in self.asked[-1]]}


class Server:
    def __init__(self, answer=JPG, ok=True): self.answer, self.ok, self.asked = answer, ok, []
    def allowed(self, url): return self.ok
    def get(self, url):
        self.asked.append(url)
        answer = self.answer.pop(0) if isinstance(self.answer, list) else self.answer
        if isinstance(answer, Exception): raise answer
        return answer, None


class Photos(unittest.TestCase):
    def setUp(self): self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY); self.who = company.seated(self.d, DAY)

    def go(self, api=None, web=None, **k): self.api, self.web = api or People(), web or Server(); return faces.run(self.d, self.api, self.web, DAY, **k)
    def rows(self): return {r[0]: r[1] for r in self.d.execute("select slug, state from faces")}

    def test_only_people_in_a_committee_and_each_only_once(self):
        everyone = {r[0] for r in self.d.execute("select linkedin from people where linkedin <> ''")}; self.assertTrue(0 < len(self.who) < len(everyone))
        n = self.go(); self.assertEqual((n["found"], set(self.rows())), (len(self.who), set(self.who))); self.assertEqual(company.face(self.d, self.who[0]), (JPG, "image/jpeg"))
        self.assertEqual(self.go(), {"faces": "nobody left to look for"}); self.assertEqual(self.api.asked, [])
        self.go(now=NOW + dt.timedelta(days=91)); self.assertEqual(sorted(sum(self.api.asked, [])), sorted(self.who))

    def test_everyone_on_campaigns_has_one_too_and_comes_first(self):
        """Their signal got old, so they sat in no committee any more, and the page Campaigns showed only their first letters."""
        free = [r for r in self.d.execute("select id, account_id, linkedin, email from people where linkedin like '%/in/%' and may_write = 'yes' order by id") if slug(r["linkedin"]) not in self.who][:3]; self.assertEqual(len(free), 3)
        for r in free: self.d.execute("insert into messages(account_id, person, state) values (?,?,'approved')", (r["account_id"], r["id"]))
        self.d.execute("update messages set state = 'old' where person = ?", (free[1]["id"],)); self.d.execute("insert into blocks(kind, value) values ('linkedin', ?)", (slug(free[2]["linkedin"]),)); self.d.commit()
        one = slug(free[0]["linkedin"]); self.assertEqual(company.written(self.d), [one])
        with mock.patch.dict(faces.CFG, per_run=1): self.go(); self.assertEqual(list(self.rows()), [one])
        self.go(); self.assertNotIn(one, sum(self.api.asked, []))
        self.assertEqual(set(self.rows()), {one, *self.who}); self.d.execute("update messages set state = 'old'"); self.d.commit(); self.go(); self.assertIn(one, self.rows())
        with mock.patch.dict(faces.CFG, everyone=False): self.go(); self.assertEqual(set(self.rows()), set(self.who))

    def test_who_may_not_be_written_to_has_no_photo_and_loses_it(self):
        self.go(); gone = self.who[0]; self.d.execute("insert into blocks(kind, value) values ('linkedin', ?)", (gone,)); self.d.commit()
        self.assertGreaterEqual(self.go()["taken away"], 1); self.assertNotIn(gone, self.rows()); self.assertIsNone(company.face(self.d, gone)); self.assertNotIn(gone, sum(self.api.asked, []))

    def test_the_profile_comes_with_the_same_search_and_goes_when_we_may_not_write(self):
        self.go(); read = lambda: {r[0]: r[1] for r in self.d.execute("select slug, headline from profiles")}; self.assertEqual(read(), dict.fromkeys(self.who, "I run the platform"))
        self.d.execute("insert into profiles(slug) values ('nobody-we-know')"); self.d.execute("insert into blocks(kind, value) select 'email', lower(email) from people where linkedin like ?", (f"%/{self.who[0]}",)); self.d.commit()
        self.go(); self.assertEqual(set(read()), set(self.who[1:]) | (set(read()) - set(self.who))); self.assertNotIn("nobody-we-know", read())

    def test_switched_off_takes_all_of_them_away(self):
        self.go()
        with mock.patch.dict(faces.CFG, on=False): self.assertEqual(self.go(), {"faces": "off", "taken away": len(self.who)})
        self.assertEqual(self.rows(), {})

    def test_only_the_profile_we_asked_for_and_no_grey_figure(self):
        rows = [{"linkedin_short": "somebody-else", "lead_logo_url": link("x")}, {"linkedin_short": self.who[0], "lead_logo_url": GREY}, {"linkedin_short": self.who[1], "lead_logo_url": "https://other.example/profile-displayphoto/1"}, {"linkedin_short": "new-name", "shorthand_name_list": ["new-name", self.who[2]], "lead_logo_url": link("y")}]
        self.go(People(rows)); self.assertEqual([s for s, state in self.rows().items() if state == "found"], [self.who[2]]); self.assertEqual(self.web.asked, [link("y")])
        self.assertEqual(list(profiles.by_profile(People([{"linkedin_short": "J%C3%B6rg-x"}]), ["jörg-x"])), ["jörg-x"])

    def test_a_refused_photo_never_stops_the_others(self):
        """On 30 December 2026 one 403 after 287 photos stopped all of them for a week."""
        n = self.go(web=Server([*[no()] * 6, *[JPG] * 99])); self.assertEqual((n["said no"], n["found"]), (6, len(self.who) - 6)); self.assertEqual(self.go(), {"faces": "nobody left to look for"})
        self.assertEqual(self.go(now=NOW + dt.timedelta(days=8))["found"], 6)

    def test_slow_down_and_robots_wait_only_for_the_next_run(self):
        for web in (Server([JPG, no(429)]), Server(ok=False)):
            for t in ("faces", "profiles"): self.d.execute(f"delete from {t}")
            self.d.commit(); n = self.go(web=web); self.assertEqual((n["photos wait for the next run"], n["profiles"]), (1, len(self.who))); self.assertEqual(len(web.asked), 2 if web.ok else 0)
            self.assertEqual(self.go()["found"], len(self.who) - (1 if web.ok else 0)); self.assertEqual(set(self.rows().values()), {"found"})

    def test_many_noes_do_not_close_the_door(self):
        web = faces.Pictures(); web._wait = lambda host: self.assertEqual(web.no, {}); web.s = mock.Mock(); web.s.request.return_value = mock.Mock(status_code=403); web.allowed = lambda url: True
        self.assertEqual([faces.fetch(web, link("x")) for _ in range(9)], [("said no", b"")] * 9)
        web.s.request.return_value.status_code = 429
        with self.assertRaises(Refused): faces.fetch(web, link("x"))

    def test_everyone_on_leads_follows_as_long_as_there_is_time_searches_and_room(self):
        all_ = company.reachable(self.d); never = {slug(r[0]) for r in self.d.execute("select linkedin from people where may_write = 'no' and linkedin <> ''")}; self.assertTrue(set(self.who) < set(all_)); self.assertFalse(never & set(all_))
        self.go(); rest = [s for s in all_ if s not in self.who]
        with mock.patch.dict(faces.CFG, per_search=2):
            n = self.go(more=lambda: len(self.rows()) < len(self.who) + 2); self.assertEqual((n["found"], n["still without"], set(self.rows())), (2, len(rest) - 2, {*self.who, *rest[:2]}))
            self.assertEqual(self.go(more=lambda: False)["waits: the time is over"], 1); self.assertEqual(self.api.asked, [])
            few = People(); few.search = lambda *a, ask=few.search: {**ask(*a), "limitation": 299}; self.assertEqual(self.go(few, more=lambda: True)["waits: few searches left today"], 1); self.assertEqual(len(few.asked), 1)
            with mock.patch.object(faces, "full", lambda db: True): self.assertEqual(self.go(more=lambda: True)["waits: the disk is nearly full"], 1)
            self.assertEqual(self.go(web=Server(no(429)), more=lambda: True)["waits: the picture server wants a break"], 1); self.assertEqual(len(self.web.asked), 1)
        self.go(more=lambda: True); self.assertEqual(set(self.rows()), set(all_)); self.assertNotIn("taken away", self.go()); self.assertEqual(self.d.execute("select count(*) from runs where ended is null").fetchone()[0], 0)

    def test_only_campaigns_holds_up_the_run_and_the_committees_follow(self):
        r = next(r for r in self.d.execute("select id, account_id, linkedin from people where linkedin like '%/in/%' and may_write = 'yes' order by id desc") if slug(r["linkedin"]) not in self.who); one = slug(r["linkedin"])
        self.d.execute("insert into messages(account_id, person, state) values (?,?,'approved')", (r["account_id"], r["id"])); self.d.commit()
        self.go(first=True); self.assertEqual(set(self.rows()), {one})
        with mock.patch.dict(faces.CFG, per_search=1): self.go(more=lambda: len(self.rows()) < 3); self.assertEqual(set(self.rows()), {one, *self.who[:2]}); self.assertNotIn("taken away", self.go(first=True))

    def test_the_others_come_beside_the_run_and_end_with_it(self):
        where = str(pathlib.Path(tempfile.mkdtemp()) / "a.db"); d = store.connect(where); self.addCleanup(d.close); example.fill(d, DAY)
        go = lambda api: beside.Beside('Faces', where, lambda db, more: faces.run(db, api, Server(), more=more)); b = go(People()); b.finish(time.monotonic() + 30); self.assertFalse(b.thread.is_alive()); self.assertEqual({r[0] for r in d.execute("select slug from faces where state = 'found'")}, set(company.reachable(d)))
        b = go(People(error=RuntimeError("429"))); b.finish(0); self.assertFalse(b.thread.is_alive())
        with mock.patch.dict(faces.CFG, everyone=False): self.assertEqual(faces.run(d, People(), Server(), more=lambda: True), {"faces": "nobody left to look for"})
        beside.Beside('Broken', where, lambda db, more: 1 / 0).finish(time.monotonic() + 9)

    def test_nothing_slow_stands_before_them_in_the_run(self):
        """treg took twenty minutes on 1 January 2027, and no photo and no logo came in that time."""
        text = (store.ROOT / "run.py").read_text(); at = [text.index(x) for x in ('step("Search"', 'Beside("Faces"', 'Beside("Logos"', 'step("Treg"', 'step("Sheet"', 'step("Writer"')]; self.assertEqual(at, sorted(at))

    def test_a_photo_is_kept_small(self):
        big = io.BytesIO(); Image.effect_noise((400, 300), 90).convert("RGB").save(big, "JPEG", quality=95); got = faces.small(big.getvalue()); self.assertLess(len(got), 4000)
        with Image.open(io.BytesIO(got)) as i: self.assertEqual((i.size, i.format), ((96, 72), "WEBP"))
        self.assertEqual(faces.small(JPG), JPG)
        self.d.execute("insert into faces(slug, state, kind, data, at) values (?, 'found', 'image/jpeg', ?, '2026-12-30 12:00:00')", (self.who[0], base64.b64encode(big.getvalue()).decode())); self.d.commit()
        with mock.patch.object(faces.company, "written", lambda db: []): self.assertEqual(self.go(now=dt.datetime(2026, 12, 31, tzinfo=dt.timezone.utc))["made small"], 1)
        self.assertEqual(company.face(self.d, self.who[0]), (got, "image/webp")); self.assertEqual(self.d.execute("select at from faces where slug = ?", (self.who[0],)).fetchone()[0], "2026-12-30 12:00:00"); self.assertNotIn("made small", self.go())

    def test_lemlist_or_a_picture_that_does_not_answer(self):
        self.assertEqual(self.go(People(error=RuntimeError("429"))), {"lemlist did not answer": 1}); self.assertEqual(self.rows(), {})
        self.go(web=Server(requests.ConnectionError())); self.assertEqual(set(self.rows().values()), {"no answer"})
        self.assertEqual(self.go(web=Server(b"<html>"), now=NOW + dt.timedelta(days=8))["none"], len(self.who))
        with mock.patch.dict("os.environ", clear=True): self.assertEqual(faces.run(self.d, None, None, DAY), {"faces": "no key for lemlist"})

    def test_the_search_only_searches(self):
        door = finder.Door("https://api.example/"); door.s = mock.Mock(); door.s.request.return_value = mock.Mock(status_code=200, json=lambda: {"results": [1]}); self.assertEqual(door.search("people", {"a": ["b"]}, []), {"results": [1]})
        self.assertEqual(door.s.request.call_args[0], ("POST", "https://api.example/database/people")); self.assertFalse(door.s.request.call_args[1]["allow_redirects"])
        size = lambda n: (door.search("people", {"leadLinkedInSlug": ["x"] * n}, []), door.s.request.call_args[1]["json"]["size"])[1]; self.assertEqual([size(n) for n in (1, 80, 130)], [finder.CFG["size"], 80, 100]); self.assertLessEqual(faces.CFG["per_search"], 100)
        door.s.request.return_value.status_code = 402
        with self.assertRaises(RuntimeError): door.search("people", {}, [])


class OnOpening(unittest.TestCase):
    """Somebody opens a company whose photos nobody has looked for."""
    def setUp(self): self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY)
    def late(self): return company.the_committee(self.d, "E01", {}, DAY)["late"]

    def test_its_photos_come_at_once_and_only_once(self):
        late = self.late(); self.assertGreater(len(late), 3); self.assertEqual(faces.now(self.d, late, People(), Server()), len(late)); self.assertEqual(self.late(), [])
        self.assertEqual(self.d.execute("select count(*) from runs").fetchone()[0], 0); self.assertTrue(company.the_committee(self.d, "E01", {}, DAY)["rows"][0]["people"][0]["face"])

    def test_a_refused_photo_is_not_asked_for_again_at_once_and_the_others_come(self):
        late = self.late(); self.assertEqual(faces.now(self.d, late, People(), Server([no(), *[JPG] * 99])), len(late) - 1); self.assertEqual(self.late(), [])

    def test_after_slow_down_the_rest_keeps_its_turn(self):
        late = self.late(); self.assertEqual(faces.now(self.d, late, People(), Server([JPG, no(429)])), 1); self.assertEqual(self.late(), late[1:])


class Shown(unittest.TestCase):
    ask = test_serve.Door.ask

    def test_the_photo_stands_in_the_committee_behind_the_password(self):
        test_serve.Companies.setUp(self); d = store.connect(self.file); who = company.seated(d); faces.run(d, People(), Server())
        page = self.ask("GET", "/companies/E01/committee", Cookie=self.ticket)[2]; self.assertIn('<img src="/companies/E01/photo?who=', page)
        path = page.split('<img src="/companies/E01/photo')[1].split('"')[0].replace("&amp;", "&"); path = "/companies/E01/photo" + path
        self.assertIn('name="password"', self.ask("GET", path)[2])
        self.site_bytes = JPG; code, headers = self.ask_raw(path); self.assertEqual((code, headers["Content-Type"], headers["Cache-Control"]), (200, "image/jpeg", "private, max-age=3600"))
        with d: d.execute("delete from faces")
        self.assertEqual(self.ask("GET", path, Cookie=self.ticket)[0], 404); self.assertNotIn("/photo?", self.ask("GET", "/companies/E01/committee", Cookie=self.ticket)[2]); d.close()

    def test_opening_a_company_brings_what_is_missing_behind_the_page(self):
        test_serve.Companies.setUp(self); got = threading.Event(); find = lambda web, site: (got.set(), ("none", "", b"", ""))[1]
        for fetch in (False, True):
            pages = app.make(self.file, online=True, fetch=fetch); self.site.companies = lambda *ask: app.answer(pages, *ask); got.clear()
            with mock.patch.object(finder, "door", People), mock.patch.object(faces, "Pictures", Server), mock.patch.object(logos, "find", find):
                page = self.ask("GET", "/companies/E01/committee", Cookie=self.ticket)[2]; self.assertEqual("data-late=" in page, fetch); self.assertEqual(got.wait(3 if fetch else .2), fetch)
                for t in threading.enumerate():
                    if fetch and t.name.endswith("(work)"): t.join(5)
        self.assertIn('/photo?who=invented-example-1&amp;v=', self.ask("GET", "/companies/E01/committee", Cookie=self.ticket)[2])

    def ask_raw(self, path):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5); c.request("GET", path, headers={"Cookie": self.ticket}); r = c.getresponse()
        self.assertEqual(r.read(), self.site_bytes); c.close(); return r.status, dict(r.getheaders())
