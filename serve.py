"""The website: one page per question, behind one password. It only reads the database.
DASHBOARD_PASSWORD (12 characters or more) and DATABASE_URL (or SIGNAL_DB for a file) come from the server's own settings."""
import base64
import collections
import hashlib
import hmac
import http.cookies
import http.server
import os
import pathlib
import re
import threading
import time
import urllib.parse as up

from agents import store
from engine import dashboard

DAYS, FRESH, TRIES, WINDOW = 7, 300, 8, 900                                    # stay logged in, seconds a page is kept, wrong passwords per address in 15 minutes
FILES = dashboard.assets()
LOGIN = pathlib.Path(__file__).parent / "dashboard" / "login.html"


class Site:
    def __init__(self, password: str, build, draw=dashboard.page):
        if len(password) < 12:
            raise SystemExit("DASHBOARD_PASSWORD is missing or shorter than 12 characters. The site does not start without it.")
        self.password, self.build, self.draw = password.encode(), build, draw
        self.key = hashlib.sha256(b"signal engine session " + self.password).digest()       # a new password logs everyone out
        self.busy = threading.Lock()
        self.lock, self.data, self.at, self.wrong = threading.Lock(), None, 0.0, collections.defaultdict(list)

    def ticket(self, now=None) -> str:
        end = str(int((now or time.time()) + DAYS * 86400))
        return f"{end}.{hmac.new(self.key, end.encode(), 'sha256').hexdigest()}"

    def knows(self, ticket: str, now=None) -> bool:
        end, _, sign = (ticket or "").partition(".")
        good = hmac.new(self.key, end.encode(), "sha256").hexdigest()
        return hmac.compare_digest(sign.encode(), good.encode()) and end.isdigit() and int(end) > (now or time.time())

    def enter(self, who: str, password: str, now=None) -> str:
        """-> in | wrong | wait"""
        now = now or time.time()
        with self.lock:
            if len(self.wrong) > 5000:
                self.wrong.clear()
            self.wrong[who] = [t for t in self.wrong[who] if t > now - WINDOW]
            if len(self.wrong[who]) >= TRIES:
                return "wait"
            if hmac.compare_digest(password.encode(), self.password):
                self.wrong.pop(who, None)
                return "in"
            self.wrong[who].append(now)
            return "wrong"

    def show(self, path="/", query="") -> str:
        with self.busy:                                                                      # one visitor counts, the others wait for the same numbers
            if self.data is None or time.time() - self.at > FRESH:
                self.data, self.at = self.build(), time.time()
            data = self.data
        return self.draw(path, data, query)


def only_this_script(html: str) -> str:
    """The browser may run the scripts of this page and no others, not even one that slips in through a headline."""
    marks = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in re.findall(r"<script>(.*?)</script>", html, re.S)) or "'none'"
    return f"default-src 'none'; script-src {marks}; style-src 'self' 'unsafe-inline'; img-src 'self'; font-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"


def make(site: Site):
    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 20
        server_version, sys_version = "site", ""

        def send(self, code: int, html: str | bytes = "", **headers):
            data = html if isinstance(html, bytes) else html.encode()
            html = "" if isinstance(html, bytes) else html
            self.send_response(code)
            for k, v in {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(data)), "Cache-Control": "no-store", "Content-Security-Policy": only_this_script(html), "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
                         "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow", "Strict-Transport-Security": "max-age=31536000", **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def login(self, code=200, say=""):
            self.send(code, LOGIN.read_text().replace("<!--SAY-->", say))

        def inside(self) -> bool:
            try:
                c = http.cookies.SimpleCookie(self.headers.get("Cookie", "")).get("ticket")
            except http.cookies.CookieError:
                return False
            return bool(c) and site.knows(c.value)

        def do_GET(self):
            url = up.urlparse(self.path)
            path = url.path
            if path in FILES:                                                                # logo, fonts and the background, nothing about companies
                data, kind = FILES[path]
                return self.send(200, data, Content_Type=kind, Cache_Control="public, max-age=86400")
            if path == "/healthz":
                return self.send(200, "ok")
            if path == "/logout":
                return self.send(303, Location="/", Set_Cookie="ticket=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax")
            if path not in dashboard.PAGES:
                return self.send(303, Location="/")
            if not self.inside():
                return self.login()
            try:
                self.send(200, site.show(path, url.query))
            except Exception as e:
                print("page failed:", type(e).__name__, str(e)[:200], flush=True)
                self.send(503, "<p>The database did not answer. Please try again in a minute.</p>")

        do_HEAD = do_GET

        def do_POST(self):
            size = self.headers.get("Content-Length", "")
            if up.urlparse(self.path).path != "/login" or not size.isdigit() or int(size) > 2000:
                self.close_connection = True
                return self.send(400)
            given = up.parse_qs(self.rfile.read(int(size)).decode("utf8", "replace")).get("password", [""])[0]
            who = self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For", "").split(",")[0].strip() or self.client_address[0]
            r = site.enter(who, given)
            if r == "in":
                return self.send(303, Location="/", Set_Cookie=f"ticket={site.ticket()}; Path=/; Max-Age={DAYS * 86400}; HttpOnly; Secure; SameSite=Lax")
            time.sleep(0.5)
            self.login(*((429, "Too many tries. Wait 15 minutes.") if r == "wait" else (401, "That password is not right.")))

        def log_message(self, *a): pass
    return Handler


def build() -> dict:
    server = os.environ.get("DATABASE_URL", "")
    db = store.connect(server or os.environ.get("SIGNAL_DB", "data/signals.db"))
    try:
        db.execute("set default_transaction_read_only = on" if server else "pragma query_only = on")
        return dashboard.collect(db)
    finally:
        db.close()


def first_look(site: Site):
    """Counts everything once at the start: the first visitor waits less, and the log shows whether the database answers."""
    t = time.time()
    try:
        print("The pages are ready:", len(site.show()) // 1000, "kB,", round(time.time() - t, 1), "seconds", flush=True)
    except Exception as e:
        print("The pages could not be made:", type(e).__name__, str(e)[:200], flush=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    site = Site(os.environ.get("DASHBOARD_PASSWORD", ""), build)
    server = http.server.ThreadingHTTPServer(("0.0.0.0", port), make(site))
    print("The site is up on port", port, flush=True)
    threading.Thread(target=first_look, args=(site,), daemon=True).start()
    server.serve_forever()
