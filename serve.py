"""The website: one page per question, behind one password. It reads the database, and writes only what someone decides on the pages Outreach, Messages, Conversations and Companies. One thing leaves from here: a reply that somebody sends on Conversations (agents/replier.py).
DASHBOARD_PASSWORD (12 characters or more) and DATABASE_URL (or SIGNAL_DB for a file) come from the server's own settings."""
import base64
import collections
import datetime as dt
import functools
import hashlib
import hmac
import html
import http.cookies
import http.server
import json
import os
import pathlib
import re
import threading
import time
import urllib.parse as up

from agents import closer, desk, emails, inbox, leads, lemlist, linkedhelper, picture, planner, replier, store, watcher
from engine import dashboard, linkedin, polish

DAYS, FRESH, TRIES, WINDOW = 7, 300, 8, 900                                    # stay logged in, seconds until the numbers are counted again where nobody can say that something changed, wrong passwords per address in 15 minutes
LOOK, REST = 15, 120                                                           # an open page asks for news: seconds between two looks into the database, and between two counts
FILES = dashboard.assets()
LOGIN = pathlib.Path(__file__).parent / "dashboard" / "login.html"
ROOT = {"/favicon.ico": "/assets/favicon.ico", "/apple-touch-icon.png": "/assets/apple-touch-icon.png", "/apple-touch-icon-precomposed.png": "/assets/apple-touch-icon.png"}      # browsers, phones and chat apps ask for these without reading the page


class Site:
    def __init__(self, password: str, build, draw=dashboard.page, decide=None, companies=None, act=None, reply=None, pulse=None, file=None, finds=None, finds_token="", picture=None, leads=None, leads_token="", linkedin=None, linkedin_token="", part=None, keep=None, kept=None, emails=None, sources=None, to_lemlist=None):
        if len(password) < 12:
            raise SystemExit("DASHBOARD_PASSWORD is missing or shorter than 12 characters. The site does not start without it.")
        self.password, self.build, self.draw, self.decide, self.companies, self.act, self.pulse, self.file = password.encode(), build, draw, decide, companies, act, pulse, file
        self.reply, self.picture, self.leads, self.part, self.keep, self.kept, self.emails, self.sources = reply, picture, leads, part, keep, kept, emails, sources
        self.to_lemlist = to_lemlist
        self.leads_token = leads_token.strip().lower()                                       # the same for the lead database. Empty: this way in is shut
        self.finds, self.finds_token = finds, finds_token.strip().lower()                    # the SHA-256 of the token, never the token
        self.linkedin, self.linkedin_token = linkedin, linkedin_token.strip().lower()        # the same for the answers from Linked Helper
        self.key = hashlib.sha256(b"signal engine session " + self.password).digest()       # a new password logs everyone out
        self.busy = threading.Lock()
        self.looked, self.beat, self.behind, self.saves = 0.0, {}, False, 0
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
        if self.data is None:
            with self.busy:                                                                  # only the very first visitor waits, the others wait for the same numbers
                if self.data is None and not self.wake():
                    self.count()
        elif not self.pulse and time.time() - self.at > FRESH:                               # else the open page asks right away (news), and it is counted only when something changed
            self.recount()                                                                   # counting takes the small server many seconds: show what we have, the open page takes the new numbers when they are there
        return self.draw(path, self.data, query)

    def wake(self) -> bool:
        """After a sleep or a new start: what was counted last. When something changed since, 'news' counts again behind the page."""
        try:
            data = self.kept and self.kept()
        except Exception as e:
            print("the saved numbers could not be read:", type(e).__name__, str(e)[:200], flush=True)
            data = None
        if data:
            self.data, self.at = data, time.time() - REST
        return bool(data)

    def save(self, data):
        try:
            self.keep(data)
        except Exception as e:                                                               # then it counts after the next start, as before
            print("the numbers could not be saved:", type(e).__name__, str(e)[:200], flush=True)

    def count(self):
        """Counts everything. When someone pressed a button in the meantime it counts again, or the page would show the choice as lost."""
        for _ in range(3):
            saves, data = self.saves, self.build()
            if saves == self.saves:
                break
        if isinstance(data, dict):
            old = self.data if isinstance(self.data, dict) else {}
            data["stamp"] = old["stamp"] if old.get("stamp") and dashboard.same(data, old) else f"{time.time():.3f}"      # an open page compares this with its own
        self.data, self.at = data, time.time()
        if self.keep:
            threading.Thread(target=self.save, args=(dict(data),), daemon=True).start()

    def news(self) -> dict:
        """What an open page asks every half minute: who is working, what waits, and which numbers are the newest. Only when something changed, new numbers are counted behind the scenes, and nobody waits for them."""
        with self.lock:
            look = self.pulse and time.time() - self.looked > LOOK
            if look:
                self.looked = time.time()
        if look:
            self.beat = self.pulse()
        data = self.data if isinstance(self.data, dict) else {}
        with self.lock:
            late = not data or (self.beat.get("mark", "") != data.get("mark", "") and time.time() - self.at > REST)
        if self.pulse and late:
            self.recount()
        return {"counting": self.behind, "stamp": data.get("stamp", ""), "counts": dashboard.counts(data) if data else {}, "signals": data["total"]["all"] if data else 0, "working": self.beat.get("working", ""), "last": self.beat.get("last", "")}

    def recount(self):
        """Counts behind the page, once at a time."""
        with self.lock:
            start, self.behind = not self.behind, True
        if start:
            threading.Thread(target=self.catch_up, args=(self.at,), daemon=True).start()

    def changed(self, account=""):
        """A button on a page that does not count here. The piece it changed is taken at once, so that the next page already shows it, and the rest is counted behind the page."""
        self.saves += 1
        if isinstance(self.data, dict) and self.part:
            try:
                self.data.update(self.part(self.data, account))
            except Exception as e:
                print("taking the change failed:", type(e).__name__, str(e)[:200], flush=True)
        if self.data is not None:
            self.recount()

    def catch_up(self, at):
        try:
            with self.busy:
                if self.at == at:                                                            # else somebody counted while this one waited
                    self.count()
        except Exception as e:
            print("counting again failed:", type(e).__name__, str(e)[:200], flush=True)
        finally:
            self.behind = False


def only_this_script(html: str) -> str:
    """The browser may run the scripts of this page and no others, not even one that slips in through a headline."""
    ours = " 'self'" if polish.TAG in html else ""                                            # the Polish words come as a file of our own
    marks = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in re.findall(r"<script>(.*?)</script>", html, re.S)) or "'none'"
    return f"default-src 'none'; script-src {marks}{ours}; style-src 'self' 'unsafe-inline'; img-src 'self'; font-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"


def of_companies(path: str) -> bool:
    return path in ("/companies", "/people", "/search") or path.startswith(("/companies/", "/static/"))


def make(site: Site):
    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 20
        server_version, sys_version = "site", ""

        def send(self, code: int, html: str | bytes = "", **headers):
            if html and isinstance(html, str) and self.polish():
                html = polish.dress(html)
            data = html if isinstance(html, bytes) else html.encode()
            html = "" if isinstance(html, bytes) else html
            self.send_response(code)
            for k, v in {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(data)), "Cache-Control": "no-store", "Content-Security-Policy": only_this_script(html), "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
                         "Referrer-Policy": "same-origin", "X-Robots-Tag": "noindex, nofollow", "Strict-Transport-Security": "max-age=31536000", **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
                self.send_header(k, v)
            try:
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):                                   # the visitor has already gone to another page
                self.close_connection = True

        def polish(self) -> bool:
            return polish.on(self.headers.get("Cookie", ""))

        def login(self, code=200, say=""):
            page = LOGIN.read_text().replace("<!--SAY-->", say).replace("<!--LANGUAGE-->", polish.SWITCH)
            self.send(code, (polish.door(page) if self.polish() else page).replace("<!--LOOK-->", dashboard.LOOK).replace("<!--SITE-->", html.escape(os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/"))).encode())      # the picture of a shared link needs a whole address, and Render says what ours is

        def inside(self) -> bool:
            try:
                c = http.cookies.SimpleCookie(self.headers.get("Cookie", "")).get("ticket")
            except http.cookies.CookieError:
                return False
            return bool(c) and site.knows(c.value)

        def do_GET(self):
            url = up.urlparse(self.path)
            path = ROOT.get(url.path, url.path)
            if path in FILES:                                                                # logo, fonts and the background, nothing about companies
                data, kind = FILES[path]
                return self.send(200, data, Content_Type=kind, Cache_Control="public, max-age=86400")
            if path == "/healthz":
                return self.send(200, "ok")
            if path == "/logout":
                return self.send(303, Location="/", Set_Cookie="ticket=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax")
            if path == "/language":
                return self.send(303, Location=polish.back(self.headers.get("Referer", ""), self.headers.get("Host", "")), Set_Cookie=polish.choice(url.query))
            if path == polish.ADDRESS:
                return self.send(200, polish.SCRIPT, Content_Type="text/javascript; charset=utf-8", Cache_Control="private, max-age=604800") if self.inside() else self.send(401)
            if path in ("/now", "/linked-helper.csv", "/find-emails.csv", "/company-sources.csv", "/lemlist.csv"):
                if not self.inside():
                    return self.send(401)
                try:
                    if path == "/now":
                        return self.send(200, json.dumps(site.news()).encode(), Content_Type="application/json")
                    data = {"/linked-helper.csv": site.file, "/find-emails.csv": site.emails, "/company-sources.csv": site.sources, "/lemlist.csv": lambda: site.to_lemlist(*(up.parse_qs(url.query).get(k, [d])[0] for k, d in (("box", ""), ("way", "email"))))}[path]()
                    return self.send(200, data.encode(), Content_Type="text/csv; charset=utf-8", Content_Disposition=f'attachment; filename="{path[1:-4]}-{dt.date.today()}.csv"')
                except Exception as e:
                    print(path, "failed:", type(e).__name__, str(e)[:200], flush=True)
                    return self.send(503, "<p>The database did not answer. Please try again in a minute.</p>")
            if path == "/picture":
                return self.pictured(*(up.parse_qs(url.query).get(k, [""])[0] for k in ("n", "of"))) if self.inside() else self.send(401)
            if site.companies and of_companies(path):
                return self.company(path, url.query) if self.inside() else self.login()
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
            url, origin = up.urlparse(self.path), self.headers.get("Origin", "")
            path = url.path
            if path == "/finds":
                return self.found(size)
            if path == "/leads":
                return self.brought(size, origin)
            if path.startswith("/linked-helper/"):
                return self.answered(size, path.removeprefix("/linked-helper/"))
            company = bool(site.companies) and path.startswith("/companies/")
            if not (path in ("/login", "/decide", "/do", "/reply") or company) or not size.isdigit() or int(size) > (120000 if path in ("/do", "/reply") else 8000) or (path != "/login" and origin and up.urlparse(origin).netloc != self.headers.get("Host")):      # another site may not press our buttons
                self.close_connection = True
                return self.send(400)
            if company:
                return self.company(path, url.query, self.rfile.read(int(size))) if self.inside() else self.send(303, Location="/")
            form = {k: v[0] for k, v in up.parse_qs(self.rfile.read(int(size)).decode("utf8", "replace"), keep_blank_values=True).items()}        # an emptied field has to arrive as empty
            if path == "/do":
                return self.acted(form) if self.inside() else self.send(303, Location="/")
            if path == "/reply":
                return self.replied(form) if self.inside() else self.send(401)
            if path == "/decide":
                return self.decided(form) if self.inside() else self.send(303, Location="/")
            given = form.get("password", "")
            who = self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For", "").split(",")[0].strip() or self.client_address[0]
            r = site.enter(who, given)
            if r == "in":
                return self.send(303, Location="/", Set_Cookie=f"ticket={site.ticket()}; Path=/; Max-Age={DAYS * 86400}; HttpOnly; Secure; SameSite=Lax")
            time.sleep(0.5)
            self.login(*((429, "Too many tries. Wait 15 minutes.") if r == "wait" else (401, "That password is not right.")))

        def brought(self, size: str, origin: str):
            """The lead database as one file: from the page Lead database, behind the password and only from our own page. Or from a program with its own token, which opens only this door."""
            say = lambda code, what: self.send(code, json.dumps(what).encode(), Content_Type="application/json; charset=utf-8")
            given = hashlib.sha256(self.headers.get("x-leads-token", "").encode()).hexdigest()
            token = len(site.leads_token) == 64 and hmac.compare_digest(given, site.leads_token)
            no = (401, "You are logged out. Log in again.") if not token and not self.inside() else (400, "Not from our own page.") if not site.leads or not token and up.urlparse(origin).netloc != self.headers.get("Host") else (413, "The file is too big or empty.") if not size.isdigit() or not 0 < int(size) <= leads.BIGGEST else None
            if no:
                self.close_connection = True
                return say(no[0], {"wrong": no[1]})
            try:
                self.connection.settimeout(120)
                data = self.rfile.read(int(size))
                wrong = site.leads(data) if len(data) == int(size) else "The file did not arrive whole. Try again."
            except Exception as e:
                print("lead database failed:", type(e).__name__, str(e)[:200], flush=True)
                return say(503, {"wrong": "Not saved. Try again in a minute."})
            if not wrong:
                site.changed()
            say(200, {"wrong": wrong} if wrong else {"ok": True})

        def found(self, size: str):
            """Finds of the hourly AI search, from tools/send_finds.py. Its token opens only this door, and only to bring something in."""
            given = hashlib.sha256(self.headers.get("x-finds-token", "").encode()).hexdigest()
            say = lambda code, what: self.send(code, json.dumps(what).encode(), Content_Type="application/json")
            if not site.finds or len(site.finds_token) != 64 or not hmac.compare_digest(given, site.finds_token) or not size.isdigit() or int(size) > 400000:
                self.close_connection = True
                time.sleep(0.5)
                return say(403, {"error": "no"})
            try:
                out = site.finds(json.loads(self.rfile.read(int(size))))
            except ValueError as e:
                return say(400, {"error": str(e)[:200]})
            except Exception as e:
                print("finds failed:", type(e).__name__, str(e)[:200], flush=True)
                return say(503, {"error": "The database did not answer"})
            print("Finds   ", {k: out[k] for k in ("new", "known", "refused")}, flush=True)
            say(200, out)

        def answered(self, size: str, token: str):
            """An answer on LinkedIn, brought by Linked Helper itself. It can only call an address, so the token is the end of the address. It opens only this door, and only to bring something in."""
            say = lambda code, what: self.send(code, json.dumps(what).encode(), Content_Type="application/json")
            if not site.linkedin or len(site.linkedin_token) != 64 or not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), site.linkedin_token) or not size.isdigit() or int(size) > 4_000_000:
                self.close_connection = True
                time.sleep(0.5)
                return say(403, {"error": "no"})
            try:
                self.connection.settimeout(60)
                out = site.linkedin(json.loads(self.rfile.read(int(size))))
            except ValueError as e:
                print("answer from Linked Helper refused:", type(e).__name__, flush=True)          # no words of it, they are private
                return say(400, {"error": "This is not an answer as we know it"})
            except Exception as e:
                print("answer from Linked Helper failed:", type(e).__name__, flush=True)
                return say(503, {"error": "The database did not answer"})
            if out.get("new"):
                site.at, site.saves = 0.0, site.saves + 1
            print("LinkedIn", out, flush=True)
            say(200, out)

        def company(self, path, query, body=b""):
            """The login and the origin were checked. The company pages answer, and their own headers count."""
            try:
                code, headers, data = site.companies("POST" if self.command == "POST" else "GET", path.rstrip("/"), query, body, {k: self.headers[k] for k in ("Content-Type", "Sec-Fetch-Site") if self.headers.get(k)})
            except Exception as e:
                print("company page failed:", type(e).__name__, str(e)[:200], flush=True)
                return self.send(503, "<p>The database did not answer. Please go back and try again in a minute.</p>")
            if self.command == "POST":
                site.changed(up.unquote(path.split("/")[2]))                                     # the other pages say the same
            headers.pop("Content-Length", None)
            if data and headers.get("Content-Type", "").startswith("text/html") and self.polish():
                data = polish.dress(data.decode()).encode()
            self.send(code, data, **headers)

        def acted(self, form):
            """A button on Messages or Conversations."""
            try:
                wrong, page, new = site.act(form)
            except Exception as e:
                print("button failed:", type(e).__name__, str(e)[:200], flush=True)
                return self.send(503, "<p>Not saved. The database did not answer. Please go back and try again.</p>")
            site.saves += 1
            if site.data:
                site.data.update(new)
            back = up.urlencode([(k, v) for k, v in up.parse_qsl(form.get("back", "")) if k in ("state", "page", "q", "kind", "country", "box", "tab", "way", "id", "group", "gave")])
            here = page + ("?" + back if back else "")
            if wrong:                                                                         # going back in the browser keeps what was typed
                return self.send(409, f"<p>{html.escape(wrong)}</p><p><a href=\"{html.escape(here)}\">Open the page again</a></p>")
            self.send(303, Location=here + "#list")

        def pictured(self, number, of):
            """A picture of the saved signature or footer, for Conversations and Messages."""
            try:
                got = site.picture and site.picture(number, of)
            except Exception as e:
                print("picture failed:", type(e).__name__, str(e)[:200], flush=True)
                got = None
            return self.send(200, got[0], Content_Type=got[1]) if got else self.send(404)

        def replied(self, form):
            """The reply box on Conversations, and the description on Your own campaign. It answers without a new page, so that a text is never lost."""
            try:
                out, new = site.reply(form)
            except Exception as e:
                print("reply failed:", type(e).__name__, str(e)[:200], flush=True)
                out, new = {"wrong": "Something went wrong. Look in lemlist before you send it again." if form.get("do") == "send" else "That did not work. Try again in a minute."}, None
            if new and site.data:
                site.saves += 1
                site.data.update(new)
            self.send(200, json.dumps(out, ensure_ascii=False).encode(), Content_Type="application/json; charset=utf-8")

        def decided(self, form):
            get = lambda k: form.get(k, "")
            try:
                ok = site.decide(get("account"), get("person"), get("decision"), get("note"), get("way"))
            except Exception as e:
                print("decision failed:", type(e).__name__, str(e)[:200], flush=True)
                return self.send(503, "<p>Not saved. The database did not answer. Please go back and try again.</p>")
            if not ok:
                site.changed(get("account"))                                                     # the line changed since the page was made: show the new one
                return self.send(409, '<p>Not saved. This line has changed in the meantime. <a href="/outreach">Open the list again</a></p>')
            site.saves += 1
            if isinstance(ok, dict) and site.data:                                                # another way changes the texts too
                site.data.update(ok)
            if site.data:
                site.data["decided"][get("account")] = {"account_id": get("account"), "person": get("person"), "decision": get("decision"), "note": get("note")}
            back = up.urlencode([(k, v) for k, v in up.parse_qsl(get("back")) if k in ("state", "q", "kind", "country", "decision", "page")])
            self.send(303, Location="/outreach" + ("?" + back if back else "") + "#list")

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


def decide(*what) -> dict | bool:
    return ask(lambda db: closer.decide(db, *what) and dashboard.work(db, dt.date.today()))


def act(form: dict):
    return ask(lambda db: (*desk.act(db, form), dashboard.places_now(db) if form.get("do") == "source" else dashboard.work(db, dt.date.today())))


def reply(form: dict):
    def work(db):
        out = planner.make(db, form) if form.get("do") == "idea" else replier.act(db, form)         # both ask the AI and answer without a new page
        return out, dashboard.work(db, dt.date.today()) if out.get("sent") or out.get("idea") else None
    return ask(work)


@functools.cache
def pool(where: str) -> store.Pool:
    return store.Pool(where)


def ask(what):
    """One small thing to do with the database."""
    with pool(os.environ.get("DATABASE_URL", "") or os.environ.get("SIGNAL_DB", "data/signals.db")).open() as db:
        return what(db)


def pictured(number: str, of: str = ""):
    sign = ask(dashboard.signatures)["footer" if of == "footer" else "signature"]        # the database is closed again before the picture is fetched
    return picture.show(sign, number)


def pulse(db) -> dict:
    newest = next(iter(dashboard.runs_of(db, "", 1)), None)
    at_work = dashboard._stage(newest, newest["id"], dt.datetime.now(dt.timezone.utc).replace(tzinfo=None))["tone"] == "now" if newest else False
    return {"mark": dashboard.mark(db), "working": newest["agent"] if at_work else "", "last": (newest["ended"] or newest["started"]) if newest else ""}


def companies():
    """The company pages, on the same database as the other pages."""
    from web import app
    pages = app.make(os.environ.get("DATABASE_URL", "") or os.environ.get("SIGNAL_DB", "data/signals.db"), online=True, fetch=True)
    return lambda *ask: app.answer(pages, *ask)


def first_look(site: Site):
    """Counts everything once at the start: the first visitor waits less, and the log shows whether the database answers."""
    t = time.time()
    try:
        print("The pages are ready:", len(site.show()) // 1000, "kB,", round(time.time() - t, 1), "seconds", flush=True)
    except Exception as e:
        print("The pages could not be made:", type(e).__name__, str(e)[:200], flush=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    site = Site(os.environ.get("DASHBOARD_PASSWORD", ""), build, decide=decide, companies=companies(), act=act, reply=reply, pulse=lambda: ask(pulse), file=lambda: ask(linkedin.file), emails=lambda: ask(emails.file), sources=lambda: ask(watcher.file), to_lemlist=lambda box, way: ask(lambda db: lemlist.file(db, box, way)), finds=lambda rows: ask(lambda db: inbox.take(db, rows)), finds_token=os.environ.get("FINDS_TOKEN_SHA256", ""), picture=pictured, leads=lambda data: ask(lambda db: leads.take(db, data)), leads_token=os.environ.get("LEADS_TOKEN_SHA256", ""),
                linkedin=lambda answer: ask(lambda db: linkedhelper.take(db, answer)), linkedin_token=os.environ.get("LINKEDHELPER_TOKEN_SHA256", ""),
                part=lambda data, account: ask(lambda db: dashboard.part(db, data, account)), keep=lambda data: ask(lambda db: dashboard.keep(db, data)), kept=lambda: ask(dashboard.kept))
    server = http.server.ThreadingHTTPServer(("0.0.0.0", port), make(site))
    print("The site is up on port", port, flush=True)
    threading.Thread(target=first_look, args=(site,), daemon=True).start()
    server.serve_forever()
