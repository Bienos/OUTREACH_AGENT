import hashlib
import http.client
import http.server
import json
import os
import re
import tempfile
import threading
import unittest
from unittest import mock

import serve
from agents import store
from engine import dashboard, example
from web import app


class Door(unittest.TestCase):
    def setUp(self):
        self.site = serve.Site("a long password", lambda: "secret numbers", lambda path, data, query: f"<p>{path} {query} {data}</p><script>let a = 1</script>")
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve.make(self.site))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        c.request(method, path, body, headers); r = c.getresponse()
        out = r.status, dict(r.getheaders()), r.read().decode(); c.close()
        return out

    def test_nobody_sees_numbers_without_the_password(self):
        for path in ("/", "/index.html", "/data/signals.db", "/../run.py", "/login"):
            self.assertNotIn("secret numbers", self.ask("GET", path)[2])
        for bad in ("ticket=x", "ticket=9999999999.abc", "ticket=", "ticket=é.é"):
            self.assertNotIn("secret numbers", self.ask("GET", "/", Cookie=bad.encode("latin-1"))[2])
        self.assertEqual(self.ask("POST", "/login", "password=wrong")[0], 401)

    def test_the_password_opens_it(self):
        code, headers, _ = self.ask("POST", "/login", "password=a+long+password")
        self.assertEqual(code, 303)
        for word in ("HttpOnly", "Secure", "SameSite=Lax"):
            self.assertIn(word, headers["Set-Cookie"])
        code, headers, html = self.ask("GET", "/", Cookie=headers["Set-Cookie"].split(";")[0])
        self.assertIn("secret numbers", html)
        self.assertIn("script-src 'sha256-", headers["Content-Security-Policy"]); self.assertEqual(headers["Cache-Control"], "no-store")

    def test_the_lead_database_comes_only_from_our_own_page_behind_the_password(self):
        got, ticket, ours = [], f"ticket={self.site.ticket()}", f"http://127.0.0.1:{self.server.server_port}"; self.site.leads = lambda data: got.append(data) or ("Not the right tab" if data == b"bad" else "")
        for k in ({"Origin": ours}, {"Cookie": ticket}, {"Cookie": ticket, "Origin": "https://other.example"}): self.assertIn(self.ask("POST", "/leads", b"x", **k)[0], (400, 401))
        self.assertEqual(got, []); self.assertEqual(self.ask("POST", "/leads", b"", Cookie=ticket, Origin=ours)[0], 413)
        self.assertEqual(json.loads(self.ask("POST", "/leads", b"file", Cookie=ticket, Origin=ours)[2]), {"ok": True}); self.assertEqual(json.loads(self.ask("POST", "/leads", b"bad", Cookie=ticket, Origin=ours)[2]), {"wrong": "Not the right tab"}); self.assertEqual(got, [b"file", b"bad"])
        key = {"x-leads-token": "a long token"}; self.assertEqual(self.ask("POST", "/leads", b"x", **key)[0], 401)                      # no token is set: shut
        self.site.leads_token = hashlib.sha256(b"a long token").hexdigest(); self.assertEqual(self.ask("POST", "/leads", b"x", **{"x-leads-token": "wrong"})[0], 401); self.assertEqual(self.ask("POST", "/leads", b"x")[0], 401)
        self.assertEqual(self.ask("POST", "/leads", b"third", **key)[0], 200); self.assertEqual(got[-1], b"third"); self.assertNotIn("secret numbers", self.ask("GET", "/leads", **key)[2])      # it opens nothing else

    def test_pages_have_their_own_address_and_the_logo_is_open(self):
        ticket = f"ticket={self.site.ticket()}"
        self.assertIn("/signals fits=yes secret numbers", self.ask("GET", "/signals?fits=yes", Cookie=ticket)[2])
        self.assertNotIn("secret numbers", self.ask("GET", "/signals?fits=yes")[2])
        self.assertEqual(self.ask("GET", "/nothing", Cookie=ticket)[0], 303)
        code, headers, _ = self.ask("GET", "/assets/logo-white.svg")
        self.assertEqual((code, headers["Content-Type"]), (200, "image/svg+xml"))
        self.assertNotEqual(self.ask("GET", "/assets/../../run.py")[0], 200)

    def test_the_icons_and_the_card_of_a_shared_link_are_open(self):
        with mock.patch.dict(os.environ, {"RENDER_EXTERNAL_URL": "https://site.example"}): login = self.ask("GET", "/signals")[2]
        picture = re.search(r'property="og:image" content="https://site\.example(/assets/share\.png\?\w+)"', login)[1]
        self.assertNotIn("<!--SITE", login); self.assertNotIn("secret numbers", login)
        for path, kind in ((picture, "image/png"), ("/favicon.ico", "image/x-icon"), ("/apple-touch-icon.png", "image/png"), *((p, None) for p in re.findall(r'<link rel="(?:icon|apple-touch-icon)" href="([^"]+)"', login))):
            code, headers, _ = self.ask("HEAD", path); self.assertEqual(code, 200, path); self.assertIn(headers["Content-Type"], [kind] if kind else ["image/x-icon", "image/svg+xml", "image/png"])
        size = (dashboard.HERE / "assets" / "share.png").read_bytes()[16:24]; self.assertEqual((int.from_bytes(size[:4]), int.from_bytes(size[4:])), (1200, 630))
        for page in (dashboard.HERE / "base.html", dashboard.HERE / "login.html", dashboard.HERE.parent / "web" / "templates" / "base.html"): self.assertEqual(page.read_text().count('rel="icon"'), 2, page)

    def test_a_decision_needs_the_password_and_our_own_page(self):
        got, ticket = [], f"ticket={self.site.ticket()}"
        self.site.decide = lambda *what: got.append(what) or what[0] == "A1"
        body = "account=A1&person=C1&decision=approve&note=ok&way=email&back=state%3DReady%26evil%3D1"
        self.assertEqual(self.ask("POST", "/decide", body)[0], 303); self.assertEqual(got, [])
        self.assertEqual(self.ask("POST", "/decide", body, Cookie=ticket, Origin="https://other.example")[0], 400); self.assertEqual(got, [])
        code, headers, _ = self.ask("POST", "/decide", body, Cookie=ticket)
        self.assertEqual((code, headers["Location"], got), (303, "/outreach?state=Ready#list", [("A1", "C1", "approve", "ok", "email")]))
        self.assertEqual(self.ask("POST", "/decide", body.replace("A1", "A2"), Cookie=ticket)[0], 409)

    def test_news_and_the_file_need_the_password(self):
        self.site.file = lambda: "profile_url\nsecret numbers"
        self.site.emails = lambda: "Contact ID\nsecret addresses"
        for path in ("/now", "/linked-helper.csv", "/find-emails.csv", "/company-sources.csv", "/lemlist.csv"):
            code, _, text = self.ask("GET", path); self.assertEqual((code, text), (401, ""))
        code, headers, text = self.ask("GET", "/linked-helper.csv", Cookie=f"ticket={self.site.ticket()}")
        self.assertIn("secret numbers", text); self.assertIn("attachment", headers["Content-Disposition"]); self.assertEqual(headers["Cache-Control"], "no-store")
        code, headers, text = self.ask("GET", "/find-emails.csv", Cookie=f"ticket={self.site.ticket()}"); self.assertIn("secret addresses", text); self.assertIn("find-emails-", headers["Content-Disposition"])
        self.site.sources = lambda: "all pages"; code, headers, text = self.ask("GET", "/company-sources.csv", Cookie=f"ticket={self.site.ticket()}"); self.assertIn("all pages", text); self.assertIn("company-sources-", headers["Content-Disposition"])
        self.assertEqual(self.ask("GET", "/now", Cookie=f"ticket={self.site.ticket()}")[0], 200)

    def test_guessing_stops(self):
        got = [self.site.enter("1.2.3.4", "guess", now=1000 + n) for n in range(serve.TRIES + 1)]
        self.assertEqual((got[0], got[-1]), ("wrong", "wait"))
        self.assertEqual(self.site.enter("1.2.3.4", "a long password", now=1010), "wait")
        self.assertEqual(self.site.enter("1.2.3.4", "a long password", now=1010 + serve.WINDOW), "in")

    def test_an_old_ticket_or_one_from_another_password_does_not_open_it(self):
        self.assertFalse(self.site.knows(self.site.ticket(now=1000)))
        self.assertFalse(self.site.knows(serve.Site("another password", str).ticket()))

    def test_no_password_no_site(self):
        with self.assertRaises(SystemExit): serve.Site("", str)


class Companies(unittest.TestCase):
    """The company pages behind the same door, with the invented companies."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.file = folder.name + "/example.db"
        db = store.connect(self.file); example.fill(db)
        self.account, self.signal = db.execute("select account_id, id from signals order by id").fetchone()
        db.close()
        pages = app.make(self.file, online=True)
        self.site = serve.Site("a long password", lambda: "numbers", lambda path, data, query: data, companies=lambda *ask: app.answer(pages, *ask))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve.make(self.site))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.ticket = f"ticket={self.site.ticket()}"

    ask = Door.ask

    def reviews(self):
        db = store.connect(self.file)
        try: return [tuple(r) for r in db.execute("select signal_id, answer from signal_reviews where signal_id = ?", (self.signal,))]
        finally: db.close()

    def test_every_company_page_needs_the_password(self):
        one = f"/companies/{self.account}"
        for path in ("/companies", "/people", one, one + "/committee", one + "/signals", "/static/app.css"):
            shut, open_ = self.ask("GET", path), self.ask("GET", path, Cookie=self.ticket)
            self.assertIn('name="password"', shut[2], path); self.assertEqual(open_[0], 200, path); self.assertNotIn('name="password"', open_[2], path)
        code, headers, html = self.ask("GET", "/companies?sort=name", Cookie=self.ticket)
        self.assertIn(f'href="{one}"', html); self.assertIn('href="/sequences"', html); self.assertIn(" UTC", html)
        self.assertEqual((headers["Cache-Control"], headers["X-Frame-Options"]), ("no-store", "DENY")); self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(self.ask("GET", "/companies/nobody", Cookie=self.ticket)[0], 404)
        self.assertEqual(self.ask("GET", "/companies/", Cookie=self.ticket)[0], 200)
        for path in ("/static/../app.py", "/static/%2e%2e/app.py", "/static/..%2f..%2fserve.py"):
            self.assertEqual(self.ask("GET", path, Cookie=self.ticket)[0], 404, path)

    def test_a_button_needs_the_password_and_our_own_page(self):
        path, form = f"/companies/{self.account}/signals/{self.signal}", {"Content-Type": "application/x-www-form-urlencoded"}
        self.ask("POST", path, "answer=", Cookie=self.ticket, **form); self.assertEqual(self.reviews(), [])
        self.assertEqual(self.ask("POST", path, "answer=right", **form)[1]["Location"], "/")
        self.assertEqual(self.ask("POST", path, "answer=right", Cookie=self.ticket, Origin="https://other.example", **form)[0], 400)
        self.assertEqual(self.ask("POST", path, "answer=right", Cookie=self.ticket, **form, **{"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.reviews(), [])
        code, headers, _ = self.ask("POST", path, "answer=right", Cookie=self.ticket, Origin=f"https://127.0.0.1:{self.server.server_port}", **form)
        self.assertEqual((code, headers["Location"]), (303, f"/companies/{self.account}/signals#s{self.signal}"))
        self.assertEqual(self.reviews(), [(self.signal, "right")])

    def test_a_broken_database_says_so(self):
        def broken(*ask): raise OSError("no database")
        self.site.companies = broken
        self.assertEqual(self.ask("GET", "/companies", Cookie=self.ticket)[0], 503)


if __name__ == "__main__":
    unittest.main()
