import base64
import io
import struct
import types
import unittest
from unittest import mock

import requests
from PIL import Image

from agents import logos, store
from agents.readers import Refused, Web
from engine import company, example

from . import test_serve
from .test_company import DAY, empty


def png(side=180): return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", side, side) + b"rest"


ICO = b"\x00\x00\x01\x00\x02\x00" + bytes([16, 16]) + bytes(14) + bytes([48, 48]) + bytes(14)
SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>'
HOME = "https://northmoor.example/"


class Site:
    """The websites of invented companies. (content, where it ended up) or an error"""
    def __init__(self, pages, no=(), stores=()): self.pages, self.no, self.stores, self.asked = pages, (*no, *stores), stores, []
    def no_rules(self, url): return any(x in url for x in self.stores)
    def allowed(self, url): return not any(x in url for x in self.no)
    def get(self, url):
        self.asked.append(url); x = self.pages.get(url)
        if x is None: raise requests.HTTPError("404", response=types.SimpleNamespace(status_code=404))
        if isinstance(x, Exception): raise x
        data, end = x if isinstance(x, tuple) else (x, url)
        return data, types.SimpleNamespace(url=end)


class Finding(unittest.TestCase):
    def test_the_sign_for_phones_comes_first_then_the_biggest(self):
        page = """<link rel="icon" sizes="16x16" href="/s.png"><link rel='icon' sizes='96x96' href='/b.png'><link href=/p.png rel=apple-touch-icon><link rel="stylesheet" href="/x.css"><link rel="icon" href="http://northmoor.example/plain.png"><link rel="shortcut icon" href="/v.svg?a=1&amp;b=2">"""
        self.assertEqual([x.removeprefix(HOME) for x in logos.signs(page, HOME)], ["p.png", "v.svg?a=1&b=2", "b.png", "s.png", "apple-touch-icon.png", "favicon.ico"])

    def test_what_counts_as_a_picture(self):
        for data, want in ((png(), "image/png"), (png(16), ""), (ICO, "image/x-icon"), (ICO[:22], ""), (SVG, "image/svg+xml"), (b"<html><svg></svg></html>", ""), (b"", ""), (b"\x00\x00\x01\x00", "")): self.assertEqual(logos.kind(data), want, data[:30])
        for bad in (b"<script>x()</script>", b'<g onload="x()"/>', b"<foreignObject/>", b'<a href="javascript:x()"/>'): self.assertEqual(logos.kind(SVG.replace(b"<path", bad + b"<path")), "", bad)

    def test_the_logo_of_the_right_company_or_none(self):
        page = b'<link rel="apple-touch-icon" href="/p.png">'
        ask = lambda pages, no=(), site="northmoor.example": logos.find(Site(pages, no), site)
        self.assertEqual(ask({HOME: page, HOME + "p.png": png()}), ("found", HOME + "p.png", png(), "image/png"))
        self.assertEqual(ask({HOME: ConnectionError(), "https://www.northmoor.example/": page, "https://www.northmoor.example/p.png": png()})[0], "found")
        self.assertEqual(ask({HOME: (page, "https://www.northmoor.co.uk/en/"), "https://www.northmoor.co.uk/p.png": png()})[0], "found")
        for end in ("https://quarry.example/", "https://www.linkedin.com/company/northmoor"): self.assertEqual(ask({HOME: (page, end), up(end): png()})[0], "none", end)
        self.assertEqual(ask({HOME: page, HOME + "p.png": b"<html>not here</html>"})[0], "none"); self.assertEqual(ask({HOME: page, HOME + "p.png": png() + b"0" * 200_000})[0], "none")
        self.assertEqual(ask({}, site="linkedin.com/company/northmoor")[0], "none")

    def test_a_store_without_rules_gives_the_sign_that_the_page_names(self):
        page, link = b'<link rel="apple-touch-icon" href="https://store.example/p.png">', "https://store.example/p.png"
        self.assertEqual(logos.find(Site({HOME: page, link: png()}, stores=("store",)), "northmoor.example")[:2], ("found", link))
        self.assertEqual(logos.find(Site({HOME: page, link: Refused("answered 403")}, stores=("store",)), "northmoor.example")[0], "said no")
        web = Site({HOME: page, link: png()}, stores=("store",))
        with mock.patch.dict(logos.CFG, stores_without_rules=False): self.assertEqual(logos.find(web, "northmoor.example")[0], "none")
        self.assertNotIn(link, web.asked)

    def test_only_a_missing_file_counts_as_no_rules(self):
        gone = b'<?xml version="1.0" encoding="UTF-8"?>\n<Error><Code>AccessDenied</Code><Message>Access Denied</Message></Error>'
        for code, body, want in ((403, gone, True), (403, gone.replace(b"AccessDenied", b"MissingKey"), True), (403, b"<html>Forbidden</html>", False), (401, gone, False), (429, gone, False), (200, b"User-agent: *\nDisallow: /", False)):
            web = Web(); web.s = mock.Mock(); web.s.request.return_value = mock.Mock(status_code=code, iter_content=lambda n, b=body: iter([b]))
            self.assertEqual((web.no_rules("https://store.example/p.png"), web.allowed("https://store.example/p.png")), (want, False), (code, body))      # for everybody but the logos it stays a no

    def test_a_site_that_says_no_is_left_alone(self):
        page = b'<link rel="icon" href="https://pictures.example/p.png">'
        web = Site({HOME: page}, no=("northmoor",)); self.assertEqual(logos.find(web, "northmoor.example")[0], "said no"); self.assertEqual(web.asked, [])
        web = Site({HOME: Refused("answered 403")}); self.assertEqual(logos.find(web, "northmoor.example")[0], "said no"); self.assertEqual(web.asked, [HOME])
        web = Site({HOME: page, "https://pictures.example/p.png": png()}, no=("pictures",)); self.assertEqual(logos.find(web, "northmoor.example")[0], "none"); self.assertNotIn("https://pictures.example/p.png", web.asked)


def up(end): return "/".join(end.split("/")[:3]) + "/p.png"


class Kept(unittest.TestCase):
    def setUp(self): self.d = empty(); self.addCleanup(self.d.close); example.fill(self.d, DAY)

    def see(self, a="E01"): return self.d.execute("select state, tries, site from logos where account_id = ?", (a,)).fetchone()

    def test_each_company_is_asked_once_until_its_website_changes(self):
        web = Site({HOME: b"", HOME + "favicon.ico": ICO}); n = logos.run(self.d, web=web); self.assertEqual((n["found"], self.see()[0]), (1, "found")); self.assertEqual(company.logo(self.d, "E01"), (ICO, "image/x-icon"))
        self.assertNotIn("E01", dict(logos.todo(self.d, 99))); self.assertEqual(logos.run(self.d, web=web), {"logos": "nothing left to look for"})
        self.d.execute("update logos set at = '2020-01-01 00:00:00'"); self.d.execute("update logos set state = 'said no' where account_id = 'E02'"); left = dict(logos.todo(self.d, 99))
        self.assertNotIn("E01", left); self.assertNotIn("E02", left); self.assertIn("E03", left)
        for _ in range(3): logos.run(self.d, web=web); self.d.execute("update logos set at = '2020-01-01 00:00:00'")
        self.assertEqual(self.see("E03")[1], 3); self.assertEqual(logos.todo(self.d, 99), [])
        self.d.execute("update accounts set website = 'northmoor.example/new' where id = 'E01'"); self.assertEqual(dict(logos.todo(self.d, 99)), {"E01": "northmoor.example/new"})

    def test_only_as_many_as_the_limit_says(self):
        self.assertEqual(logos.run(self.d, limit=0), {"logos": "off"}); self.assertEqual(logos.run(self.d, limit=2, web=Site({}))["websites opened"], 2)
        self.d.execute("update logos set state = 'none', note = 'No sign that we can show', site = 'quarry.example', tries = 3 where account_id = 'E02'"); self.d.execute("update accounts set website = 'quarry.example' where id = 'E02'"); self.assertIn("E02", dict(logos.todo(self.d, 99)))      # left out by the rule before 30 December 2026

    def test_companies_with_a_signal_come_first_and_then_all_the_others(self):
        all_ = [a for a, _ in logos.todo(self.d, 99)]; best = all_[0]; self.d.execute("update lines set signals = 0 where account_id = ?", (best,)); self.d.execute("delete from lines where account_id = ?", (all_[1],)); self.d.commit()
        has = {r[0] for r in self.d.execute("select account_id from lines where signals > 0")}; now = [a in has for a, _ in logos.todo(self.d, 99)]; self.assertEqual((len(now), now), (len(all_), sorted(now, reverse=True))); self.assertGreaterEqual(now.count(False), 2)
        with mock.patch.dict(logos.CFG, group=2):
            self.assertEqual(logos.run(self.d, web=Site({}), more=lambda: self.d.execute("select count(*) from logos").fetchone()[0] < 3)["websites opened"], 4)
            self.assertEqual(logos.run(self.d, web=Site({}))["websites opened"], len(all_) - 4)

    def test_logos_are_kept_small_and_old_ones_become_small_once(self):
        big = lambda form: (b := io.BytesIO(), Image.effect_noise((180, 180), 60).convert("RGBA" if form != "JPEG" else "RGB").save(b, form))[0].getvalue()
        page = b'<link rel="icon" href="/a.png">'; state, _, got, k = logos.find(Site({HOME: page, HOME + "a.png": big("PNG")}), "northmoor.example"); self.assertEqual((state, k), ("found", "image/webp"))
        with Image.open(io.BytesIO(got)) as i: self.assertEqual(i.size, (72, 72))
        for a, data in (("E01", big("PNG")), ("E02", big("ICO")), ("E03", SVG), ("E04", png())): logos.keep(self.d, a, "x.example", ("found", "", data, logos.kind(data)))
        self.assertEqual(logos.shrink(self.d), 2); self.assertEqual(logos.shrink(self.d), 0)
        self.assertEqual({r[0]: r[1] for r in self.d.execute("select account_id, kind from logos")}, {"E01": "image/webp", "E02": "image/webp", "E03": "image/svg+xml", "E04": "image/png"}); self.assertEqual(company.logo(self.d, "E03")[0], SVG)
        self.assertLess(len(company.logo(self.d, "E01")[0]), 4000); self.assertEqual(self.d.execute("select max(tries) from logos").fetchone()[0], self.d.execute("select min(tries) from logos").fetchone()[0])

    def test_the_pages_know_who_has_one(self):
        logos.run(self.d, web=Site({HOME: b"", HOME + "favicon.ico": ICO})); rows = {r["account_id"]: r["logo"] for r in company.companies(self.d, {}, DAY)["rows"]}
        self.assertTrue(rows["E01"].isdigit()); self.assertEqual(rows["E02"], ""); self.assertEqual(company.one(self.d, "E01", DAY)["logo"], rows["E01"]); self.assertIsNone(company.logo(self.d, "E02")); self.assertIsNone(company.logo(self.d, "nobody"))


class Shown(unittest.TestCase):
    ask = test_serve.Door.ask

    def test_the_logo_stands_on_the_pages_and_needs_the_password(self):
        test_serve.Companies.setUp(self); d = store.connect(self.file); logos.run(d, web=Site({HOME: b"", HOME + "favicon.ico": SVG})); d.close()
        self.assertIn('name="password"', self.ask("GET", "/companies/E01/logo")[2])
        for path in ("/companies", "/companies/E01", "/companies/E01/committee", "/companies/E01/signals"): self.assertIn('src="/companies/E01/logo?v=', self.ask("GET", path, Cookie=self.ticket)[2], path)
        self.assertNotIn("<img src=\"/companies/E02", self.ask("GET", "/companies/E02", Cookie=self.ticket)[2])
        code, headers, data = self.ask("GET", "/companies/E01/logo?v=1", Cookie=self.ticket); self.assertEqual((code, headers["Content-Type"], data), (200, "image/svg+xml", SVG.decode()))
        self.assertIn("private", headers["Cache-Control"]); self.assertIn("default-src 'none'", headers["Content-Security-Policy"]); self.assertEqual(self.ask("GET", "/companies/E02/logo", Cookie=self.ticket)[0], 404)
