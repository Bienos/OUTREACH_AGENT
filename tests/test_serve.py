import http.client
import http.server
import threading
import unittest

import serve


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

    def test_pages_have_their_own_address_and_the_logo_is_open(self):
        ticket = f"ticket={self.site.ticket()}"
        self.assertIn("/signals fits=yes secret numbers", self.ask("GET", "/signals?fits=yes", Cookie=ticket)[2])
        self.assertNotIn("secret numbers", self.ask("GET", "/signals?fits=yes")[2])
        self.assertEqual(self.ask("GET", "/nothing", Cookie=ticket)[0], 303)
        code, headers, _ = self.ask("GET", "/assets/logo-white.svg")
        self.assertEqual((code, headers["Content-Type"]), (200, "image/svg+xml"))
        self.assertNotEqual(self.ask("GET", "/assets/../../run.py")[0], 200)

    def test_a_decision_needs_the_password_and_our_own_page(self):
        got, ticket = [], f"ticket={self.site.ticket()}"
        self.site.decide = lambda *what: got.append(what) or what[0] == "A1"
        body = "account=A1&person=C1&decision=approve&note=ok&back=state%3DReady%26evil%3D1"
        self.assertEqual(self.ask("POST", "/decide", body)[0], 303); self.assertEqual(got, [])
        self.assertEqual(self.ask("POST", "/decide", body, Cookie=ticket, Origin="https://other.example")[0], 400); self.assertEqual(got, [])
        code, headers, _ = self.ask("POST", "/decide", body, Cookie=ticket)
        self.assertEqual((code, headers["Location"], got), (303, "/outreach?state=Ready#list", [("A1", "C1", "approve", "ok")]))
        self.assertEqual(self.ask("POST", "/decide", body.replace("A1", "A2"), Cookie=ticket)[0], 409)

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


if __name__ == "__main__":
    unittest.main()
