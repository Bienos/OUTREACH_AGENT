import http.server
import socket
import threading
import unittest
from unittest import mock

import requests

import serve
from agents import picture

from . import test_serve

PNG = b"\x89PNG\r\n\x1a\nrest"
SIGN = '<b>Pat Example</b><br><img src="https://codest.example/a.png?x=1&amp;y=2" alt="Logo" width="120"><img src="https://codest.example/b.png">'


class Answer:
    """What a site says"""
    def __init__(self, data=b"", code=200, to=""): self.data, self.status_code, self.is_redirect, self.headers = data, code, bool(to), {"Location": to}
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def iter_content(self, n): return (self.data[i:i + n] for i in range(0, len(self.data), n))


class Rules:
    def __init__(self, no=()): self.no = no
    def allowed(self, link): return link not in self.no


def at(*addresses): return mock.patch.object(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (x, 443)) for x in addresses])


class Pictures(unittest.TestCase):
    def setUp(self): picture.kept.clear(); self.addCleanup(picture.kept.clear)

    def test_only_the_pictures_of_the_signature_by_their_number(self):
        got = []; get = lambda link: got.append(link) or PNG
        self.assertEqual(picture.show(SIGN, "0", get), (PNG, "image/png")); self.assertEqual(got, ["https://codest.example/a.png?x=1&y=2"])
        picture.show(SIGN, "0", get); self.assertEqual(len(got), 1)                                       # kept, not fetched again
        for n in ("2", "-1", "", "x", "https://other.example/x.png", "٣"): self.assertIsNone(picture.show(SIGN, n, get), n)
        self.assertEqual(len(got), 1); self.assertIsNone(picture.show("", "0", get))

    def test_what_is_no_picture_is_not_shown_and_is_tried_again(self):
        for data in (b"", b"<html>log in</html>", b'<svg xmlns="x"><script>x()</script></svg>'): self.assertIsNone(picture.show(SIGN, "0", lambda link: data))
        def broken(link): raise requests.ConnectionError("no")
        self.assertIsNone(picture.show(SIGN, "0", broken)); self.assertEqual(picture.kept, {})
        self.assertEqual(picture.show(SIGN, "0", lambda link: PNG)[0], PNG)

    def test_no_address_inside_our_own_network(self):
        with at("93.184.215.14"):
            self.assertTrue(picture.outside("https://a.example/x.png"))
            for bad in ("http://a.example/x.png", "https://a.example:8080/x.png", "file:///etc/passwd", "https://"): self.assertFalse(picture.outside(bad), bad)
        for ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"):
            with at("93.184.215.14", ip): self.assertFalse(picture.outside("https://a.example/x.png"), ip)

    def test_each_step_of_a_redirect_is_checked(self):
        site = {"https://a.example/1": Answer(to="/2"), "https://a.example/2": Answer(PNG), "https://a.example/3": Answer(to="http://b.example/x"), "https://a.example/4": Answer(PNG, 404), "https://a.example/5": Answer(to="/5"), "https://a.example/6": Answer(PNG + b"0" * 3_000_000)}
        with at("93.184.215.14"), mock.patch.object(requests, "get", lambda link, **k: site[link]):
            self.assertEqual(picture.fetch("https://a.example/1", Rules()), PNG)
            for n in "3456": self.assertEqual(picture.fetch(f"https://a.example/{n}", Rules()), b"", n)
            self.assertEqual(picture.fetch("https://a.example/1", Rules(no=("https://a.example/2",))), b"")       # robots.txt counts for each step too


class Shown(unittest.TestCase):
    ask = test_serve.Door.ask

    def test_the_picture_needs_the_password(self):
        site = serve.Site("a long password", str, picture=lambda n, of: (b"GIF89a", "image/gif") if n == "0" and of in ("", "footer") else None)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve.make(site)); threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown); ticket = f"ticket={site.ticket()}"
        self.assertEqual(self.ask("GET", "/picture?n=0")[::2], (401, ""))
        code, headers, data = self.ask("GET", "/picture?n=0", Cookie=ticket); self.assertEqual((code, headers["Content-Type"], data), (200, "image/gif", "GIF89a"))
        self.assertEqual([self.ask("GET", p, Cookie=ticket)[0] for p in ("/picture?n=0&of=footer", "/picture?n=1", "/picture")], [200, 404, 404])
