"""The company pages. python3 run.py web shows them on this computer only, without a login. On the server they stand behind the password of serve.py, which asks them through 'answer'.
They save two things, both in our own database: who Pat puts in the buying committee, and if a signal is right. Nothing is sent to anyone."""
import asyncio
import datetime as dt
import pathlib
import re
import threading
import urllib.parse as up
from contextlib import contextmanager

import jinja2
import markupsafe
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from agents import finder, people_db, store
from engine import company, dashboard

HERE = pathlib.Path(__file__).parent
FILTERS = ["q", "state", "country", "sector", "fits", "kind", "committee", "new", "sort", "page"]
FITS = {"yes": "Fits", "check": "Check first", "unknown": "Not known yet", "no": "Does not fit"}
SAID = {"new": "# new people found. Their photos come with the next hourly run.", "one": "One new person found. The photo comes with the next hourly run.", "nobody": "Nobody new. lemlist has no one else there whose job fits.", "none": "lemlist does not know this company, so nobody can be found there.",
        "unsure": "More than one company could be meant. Say which one it is, then the search goes on.", "trouble": "lemlist did not answer. Try again in a minute.", "key": "The search needs the lemlist key of the website."}      # what the button Find more people says afterwards
LOGOS = 300                                                                        # how many logos stay in memory
TONE = {"Ready": "good", "Tender": "look", "One step missing": "look", "Ask first": "look"}
SAFE = {"Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "X-Robots-Tag": "noindex, nofollow"}


def date(text: str, short: bool = False) -> str:
    d = company.day(text)
    return f"{d.day} {d:%b} {d.year}" if d and short else f"{d.day} {d:%B} {d.year}" if d else "No date"


def month(text: str) -> str:
    return f"{dt.date.fromisoformat(text + '-01'):%B %Y}" if text[:1].isdigit() else text


def moment(text, zone=None) -> str:
    """The database keeps UTC. The screen shows the time on this computer, or says UTC when the page comes from the server."""
    try:
        t = dt.datetime.fromisoformat(str(text)[:19]).replace(tzinfo=dt.timezone.utc).astimezone(zone)
    except ValueError:
        return "Not known yet"
    return f"{t.day} {t:%B} {t.year}, {t:%H:%M}" + (" UTC" if zone else "")


def make(where: str, today=dt.date.today, online: bool = False, lemlist=people_db.door) -> FastAPI:
    """where: a SQLite file or a Postgres address. today: a function, so that tests can choose the day.
    lemlist: gives the door to lemlist's people database, or None without a key. Then the buttons that search are not there.
    online: part of the website. The menu leads back to its pages, times are in UTC, and the engine works out the list, not the page."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])                              # a strange website can't reach this one through the browser
    app.mount("/static", StaticFiles(directory=HERE / "static"))
    files = dashboard.assets()                                                                                       # fonts, logo and brand.css, the same files as the dashboard
    pages = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"), autoescape=True, trim_blocks=True, lstrip_blocks=True, undefined=jinja2.StrictUndefined)
    pages.filters.update(date=date, month=month, moment=moment, number=lambda n: f"{n:,}", points=lambda p: f"{p:g}", initials=lambda n: "".join(w[0] for w in (n.split()[:1] + n.split()[1:][-1:])).upper(),
                         letters=lambda n: "".join(w[0] for w in re.findall(r"\w+", n)[:2]).upper())
    pages.globals.update(can_search=lambda: bool(lemlist()), site=online, look=dashboard.LOOK, **{f.__name__: lambda *a, f=f: markupsafe.Markup(f("/companies", *a)) for f in (dashboard.bar, dashboard.crumbs, dashboard.guide, dashboard.onward)})
    if online:
        pages.filters["moment"] = lambda text: moment(text, dt.timezone.utc)
    busy, drawing, searching, drawn = threading.Lock(), threading.Lock(), threading.Lock(), {}                                                    # drawn: logos that were shown lately, so that a list with 50 of them asks the database once or never

    @contextmanager
    def opened():
        db = store.connect(where)
        try:
            yield db
        finally:
            db.close()

    def show(page: str, code: int = 200, **values) -> HTMLResponse:
        return HTMLResponse(pages.get_template(page).render(**{"tone": TONE, "fits_words": FITS, **values}), code)

    def again() -> None:
        """Points go down with every day, so lines from yesterday are worked out once more, behind the page."""
        if busy.acquire(blocking=False):
            try:
                with opened() as db:
                    company.refresh(db, today=today())
            finally:
                busy.release()

    def old(at) -> bool:
        return str(at)[:10] < min(today(), dt.datetime.now(dt.timezone.utc).date()).isoformat()

    def given(request: Request, names: list[str]) -> dict:
        return {f: v for f in names for v in [request.query_params.get(f, "")[:200].strip()] if v}

    def address(path: str, q: dict, **change) -> str:
        new = {f: str(v) for f, v in {**q, **change}.items() if v}
        return path + ("?" + up.urlencode(new) if new else "")

    def ours(request: Request) -> bool:
        """Only a button on our own page may change something."""
        return request.headers.get("sec-fetch-site", "same-origin") == "same-origin" and request.headers.get("origin", f"http://{request.headers.get('host')}") == f"http://{request.headers.get('host')}"

    app.state.again, app.state.opened, app.state.old = again, opened, old

    @app.middleware("http")
    async def careful(request: Request, call):
        r = await call(request)
        for k, v in SAFE.items():
            r.headers[k] = v
        r.headers.setdefault("Cache-Control", "no-store")
        return r

    @app.get("/")
    def start():
        return RedirectResponse("/companies")

    @app.get("/assets/{name}")
    def asset(name: str):
        if f"/assets/{name}" not in files:
            return Response(status_code=404)
        data, kind = files[f"/assets/{name}"]
        return Response(data, media_type=kind, headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/companies")
    def companies(request: Request):
        q = given(request, FILTERS)
        with opened() as db:
            d = company.companies(db, q, today())
        if not online and d["at"] and old(d["at"]) and not busy.locked():
            threading.Thread(target=again, daemon=True).start()

        def to(**change) -> str:
            """The same list with other choices. A new choice starts at the first page again."""
            return address("/companies", q, **{"page": "", **change})
        return show("companies.html", d=d, q=q, to=to, filtered=any(f in q for f in FILTERS[:8]), roles=company.committee.ROLES, committee=company.COMMITTEE)

    @app.get("/companies/{account_id}")
    def one(account_id: str):
        with opened() as db:
            c = company.one(db, account_id, today())
        return show("company.html", c=c, tab="") if c else show("missing.html", 404)

    @app.get("/companies/{account_id}/logo")
    def logo(account_id: str, v: str = ""):
        with drawing:                                                                                                # one at a time: the browser asks for all of them at once, and the database is small
            if (account_id, v) not in drawn:
                with opened() as db:
                    got = company.logo(db, account_id)
                if not got:
                    return Response(status_code=404)
                while len(drawn) >= LOGOS:
                    drawn.pop(next(iter(drawn)))
                drawn[account_id, v] = got
            data, kind = drawn[account_id, v]
        return Response(data, media_type=kind, headers={"Cache-Control": "private, max-age=604800"})                   # a new logo has a new address

    @app.get("/companies/{account_id}/photo")
    def photo(account_id: str, who: str = ""):
        with drawing, opened() as db:                                                                                # not kept in memory: a photo that was deleted is gone at once
            got = company.face(db, who[:300])
        return Response(got[0], media_type=got[1], headers={"Cache-Control": "private, max-age=3600"}) if got else Response(status_code=404)

    @app.get("/companies/{account_id}/committee")
    def the_committee(account_id: str, request: Request):
        q = given(request, ["person", "q", "team", "page"])
        said = request.query_params.get("said", "")
        with opened() as db:
            c = company.the_committee(db, account_id, q, today())
        here = f"/companies/{up.quote(account_id, safe='')}/committee"
        return show("committee.html", c=c, q=q, here=here, said=SAID.get(said.rstrip("0123456789"), "").replace("#", re.sub(r"\D", "", said)[:3]), to=lambda **change: address(here, q, **change), tab="committee") if c else show("missing.html", 404)

    @app.post("/companies/{account_id}/committee")
    def choose(account_id: str, request: Request, person: str = Form(max_length=300), what: str = Form(max_length=10), role: str = Form("", max_length=20)):
        if not ours(request):
            return Response("Not from this page", 403)
        with opened() as db:
            done = company.choose(db, account_id, person, role, what, today())
        return RedirectResponse(address(f"/companies/{up.quote(account_id, safe='')}/committee", {"person": person}) + "#person", 303) if done else show("missing.html", 404)

    @app.post("/companies/{account_id}/people")
    def search(account_id: str, request: Request, firm: str | None = Form(None, max_length=40)):
        """Find more people. firm: which company in lemlist is ours, when Pat had to say it, or 'none' for none of them. Nothing is written to lemlist."""
        if not ours(request):
            return Response("Not from this page", 403)
        api, here = lemlist(), f"/companies/{up.quote(account_id, safe='')}/committee"
        if not api:
            return RedirectResponse(here + "?said=key", 303)
        with searching, opened() as db:                                                                              # one search at a time, so that two clicks don't search twice at once
            if not db.execute("select 1 from accounts where id = ?", (account_id,)).fetchone():
                return show("missing.html", 404)
            if firm is not None and not finder.choose(db, account_id, "" if firm == "none" else firm):
                return RedirectResponse(here, 303)
            try:
                r = finder.find(db, account_id, api, today()) if firm != "none" else {"state": "none", "added": 0}
            except finder.TROUBLE as e:
                print("people search failed:", type(e).__name__, str(e)[:200], flush=True)
                return RedirectResponse(here + "?said=trouble", 303)
        said = ("one" if r["added"] == 1 else f"new{r['added']}" if r["added"] else "nobody") if r["state"] == "found" else r["state"]
        return RedirectResponse(f"{here}?said={said}", 303)

    @app.get("/companies/{account_id}/people/{person_id}")
    def the_person(account_id: str, person_id: str):
        with opened() as db:
            c = company.the_person(db, account_id, person_id, today())
        return show("person.html", c=c, tab="committee") if c else show("missing.html", 404)

    @app.post("/companies/{account_id}/people/{person_id}")
    def read(account_id: str, person_id: str, request: Request):
        """Get the profile of one person. A free search for exactly this LinkedIn profile."""
        if not ours(request):
            return Response("Not from this page", 403)
        api = lemlist()
        with searching, opened() as db:
            c = company.the_person(db, account_id, person_id, today())
            if not c:
                return show("missing.html", 404)
            who = c["p"]["profile"]
            if api and who and not c["p"]["stop"]:
                try:
                    people_db.save_profile(db, who, people_db.by_profile(api, [who]).get(who))
                except finder.TROUBLE as e:
                    print("profile failed:", type(e).__name__, str(e)[:200], flush=True)
        return RedirectResponse(f"/companies/{up.quote(account_id, safe='')}/people/{up.quote(person_id, safe='')}", 303)

    @app.get("/companies/{account_id}/signals")
    def signals(account_id: str, request: Request):
        q = given(request, ["kind", "useful", "new"])
        with opened() as db:
            c = company.history(db, account_id, q, today())
        here = f"/companies/{up.quote(account_id, safe='')}/signals"
        return show("signals.html", c=c, q=q, here=here, query=address("", q), tab="signals") if c else show("missing.html", 404)

    @app.post("/companies/{account_id}/signals/{signal_id}")
    def review(account_id: str, signal_id: str, request: Request, answer: str = Form("", max_length=30)):
        if not ours(request):
            return Response("Not from this page", 403)
        with opened() as db:
            done = company.review(db, account_id, signal_id, answer, today())
        q = given(request, ["kind", "useful", "new"])
        return RedirectResponse(address(f"/companies/{up.quote(account_id, safe='')}/signals", q) + f"#s{signal_id}", 303) if done else show("missing.html", 404)

    return app


def answer(app: FastAPI, method: str, path: str, query: str = "", body: bytes = b"", headers: dict | None = None) -> tuple[int, dict, bytes]:
    """Asks the pages one question inside this program, without a port. Whoever calls this has checked the login and where a button was pressed."""
    out, sent = {"status": 500, "headers": {}, "body": b""}, []
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http", "path": up.unquote(path), "raw_path": path.encode(), "root_path": "", "query_string": query.encode(),
             "headers": [(k.lower().encode(), v.encode("latin-1")) for k, v in {**(headers or {}), "Host": "localhost", "Content-Length": str(len(body))}.items()], "client": ("127.0.0.1", 0), "server": ("localhost", 80)}

    async def receive():
        if sent:
            await asyncio.Event().wait()                                                                             # nothing more comes, and the visitor is still there
        sent.append(True)
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(m):
        if m["type"] == "http.response.start":
            out.update(status=m["status"], headers={k.decode().title(): v.decode("latin-1") for k, v in m["headers"]})
        elif m["type"] == "http.response.body":
            out["body"] += m.get("body", b"")

    asyncio.run(app(scope, receive, send))
    return out["status"], out["headers"], out["body"]


def serve(where: str, port: int = 8000) -> None:
    import uvicorn
    app = make(where)
    with app.state.opened() as db:
        at = db.execute("select min(at) from lines").fetchone()[0]
        lines, accounts = (db.execute(f"select count(*) from {t}").fetchone()[0] for t in ("lines", "accounts"))
    if lines < accounts or (at and app.state.old(at)):
        print("Working out the list of companies", flush=True)
        app.state.again()
    print(f"The companies are on http://127.0.0.1:{port}/companies. Stop with Ctrl+C.", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")                                               # only this computer, because this way has no login
