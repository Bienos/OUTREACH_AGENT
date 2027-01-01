"""The company pages. python3 run.py web shows them on this computer only, without a login. On the server they stand behind the password of serve.py, which asks them through 'answer'.
They save three things, all in our own database: who Pat puts in the buying committee, if a signal is right, and the people that the button Find people brings (agents/finder.py). Nothing is sent to anyone."""
import asyncio
import datetime as dt
import pathlib
import re
import threading
import urllib.parse as up

import jinja2
import markupsafe
import requests
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from agents import faces, finder, letters, logos, profiles, store
from agents.readers import Web
from engine import company, dashboard, persons, search, timeline

HERE = pathlib.Path(__file__).parent
FILTERS = ["q", "signal", "state", "country", "sector", "fits", "kind", "committee", "new", "sort", "page", "rows"]
LEADS = ["q", "at", "email", "level", "team", "country", "state", "sort", "page", "rows"]
KIND = {"company": "Company", "person": "Person", "answer": "Answer", "signal": "Signal", "text": "Our text", "sent": "Message sent"}
FITS = {"yes": "Fits", "check": "Check first", "low": "Lead, not our main group", "unknown": "Not known yet", "no": "Does not fit"}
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


def make(where: str, today=dt.date.today, online: bool = False, fetch: bool = False) -> FastAPI:
    """where: a SQLite file or a Postgres address. today: a function, so that tests can choose the day.
    online: part of the website. The menu leads back to its pages, times are in UTC, and the engine works out the list, not the page. fetch: opening a company brings the logo and the photos that nobody looked for yet."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])                              # a strange website can't reach this one through the browser
    app.mount("/static", StaticFiles(directory=HERE / "static"))
    files = dashboard.assets()                                                                                       # fonts, logo and brand.css, the same files as the dashboard
    pages = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"), autoescape=True, trim_blocks=True, lstrip_blocks=True, undefined=jinja2.StrictUndefined)
    pages.filters.update(date=date, month=month, moment=moment, number=lambda n: f"{n:,}", points=lambda p: f"{p:g}", initials=lambda n: "".join(w[0] for w in (n.split()[:1] + n.split()[1:][-1:])).upper(),
                         letters=lambda n: "".join(w[0] for w in re.findall(r"\w+", n)[:2]).upper())
    pages.globals.update(numbers=company.numbers, sizes=sorted(company.PER_PAGE), orders=company.ORDER, lead_orders=company.LEAD_ORDER, other="Other / Review", site=online, look=dashboard.LOOK, **{f.__name__: lambda *a, f=f: markupsafe.Markup(f(*a)) for f in (dashboard.bar, dashboard.crumbs, dashboard.guide, dashboard.onward)})
    if online:
        pages.filters["moment"] = lambda text: moment(text, dt.timezone.utc)
    busy, drawing, drawn = threading.Lock(), threading.Lock(), {}                                                    # drawn: logos that were shown lately, so that a list with 50 of them asks the database once or never

    opened = store.Pool(where).open

    def show(page: str, code: int = 200, **values) -> HTMLResponse:
        return HTMLResponse(pages.get_template(page).render(**{"tone": TONE, "fits_words": FITS, "here": "/companies", **values}), code)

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

    looking = threading.Lock()

    def pictures(account_id: str, late: list[str]) -> bool:
        """The logo and the photos that we never looked for, behind the page, one company at a time. -> False when nothing is on its way"""
        with opened() as db:
            site = logos.due(db, account_id) if fetch else ""
        late = late if fetch and finder.door() and faces.CFG["on"] else []
        if not (site or late) or not looking.acquire(blocking=False):
            return False

        def work():
            try:
                with opened() as db:
                    if late:
                        faces.now(db, late)
                    if site:
                        logos.keep(db, account_id, site, logos.find(Web(), site))
            except Exception as e:
                print("pictures failed:", type(e).__name__, str(e)[:200], flush=True)
            finally:
                looking.release()
        threading.Thread(target=work, daemon=True).start()
        return True

    reading = threading.Lock()

    def texts(ids: list[str]) -> bool:
        """What our emails to this company said, read from lemlist behind the page. -> False when nothing is on its way"""
        if not (fetch and finder.door()):
            return False
        with opened() as db:
            if not letters.due(db, ids):
                return False
        if not reading.acquire(blocking=False):                                                                      # it is being read right now, or the next look at the page starts it
            return True

        def work():
            try:
                with opened() as db:
                    letters.now(db, ids)
            except Exception as e:
                print("texts failed:", type(e).__name__, str(e)[:200], flush=True)
            finally:
                reading.release()
        threading.Thread(target=work, daemon=True).start()
        return True

    app.state.texts = texts
    app.state.again, app.state.opened, app.state.old = again, opened, old
    app.state.pictures = pictures

    @app.middleware("http")
    async def careful(request: Request, call):
        r = await call(request)
        for k, v in SAFE.items():
            r.headers[k] = v
        if request.url.path.startswith("/static/") and request.url.query and r.status_code == 200:                    # the address changes with the file
            r.headers["Cache-Control"] = "private, max-age=604800"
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
        return show("companies.html", d=d, q=q, to=to, filtered=any(f in q for f in FILTERS[:9]), roles=company.committee.ROLES, committee=company.COMMITTEE)

    @app.get("/people")
    def everyone(request: Request):
        q = given(request, LEADS)
        with opened() as db:
            d = company.leads(db, q)

        def to(**change) -> str:
            return address("/people", q, **{"page": "", **change})
        return show("people.html", d=d, q=q, to=to, filtered=any(f in q for f in LEADS[:-3]), here="/people")

    @app.get("/search")
    def everything(request: Request):
        q = given(request, ["q", "kind", "page"])
        with opened() as db:
            d = search.find(db, q)
        return show("search.html", d=d, q=q, to=lambda **change: address("/search", q, **{"page": "", **change}), kinds=search.CFG["kinds"], one=KIND, here="/search")

    @app.get("/companies/{account_id}")
    def one(account_id: str, forgotten: str = ""):
        with opened() as db:
            c = company.one(db, account_id, today())
        return show("company.html", c=c, coming=texts(c["reading"]), tab="", forgotten=forgotten == "1") if c else show("missing.html", 404)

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
        with opened() as db:
            c = company.the_committee(db, account_id, q, today())
            seek = {**finder.can(db), "last": finder.last(db, account_id)} if c else None
        coming = bool(c) and pictures(account_id, c["late"])
        here = f"/companies/{up.quote(account_id, safe='')}/committee"
        return show("committee.html", c=c, q=q, here=here, seek=seek, coming=coming, to=lambda **change: address(here, q, **change), tab="committee") if c else show("missing.html", 404)

    @app.post("/companies/{account_id}/committee")
    def choose(account_id: str, request: Request, person: str = Form(max_length=300), what: str = Form(max_length=10), role: str = Form("", max_length=20)):
        if not ours(request):
            return Response("Not from this page", 403)
        with opened() as db:
            done = company.choose(db, account_id, person, role, what, today())
        return RedirectResponse(address(f"/companies/{up.quote(account_id, safe='')}/committee", {"person": person}) + "#person", 303) if done else show("missing.html", 404)

    @app.post("/companies/{account_id}/people")
    def find(account_id: str, request: Request, what: str = Form(max_length=10), firm: str = Form("", max_length=30)):
        """The button Find people. It takes a few seconds, the search with AI up to a minute."""
        if not ours(request):
            return Response("Not from this page", 403)
        with opened() as db:
            done = finder.run(db, account_id, what, firm)
        return RedirectResponse(f"/companies/{up.quote(account_id, safe='')}/committee#seek", 303) if done else show("missing.html", 404)

    @app.get("/companies/{account_id}/people/{person_id}")
    def the_person(account_id: str, person_id: str):
        with opened() as db:
            c, can = company.the_person(db, account_id, person_id, today()), finder.can(db)["people"]
        return show("person.html", c=c, can=can, tab="committee") if c else show("missing.html", 404)

    @app.post("/companies/{account_id}/people/{person_id}")
    def read(account_id: str, person_id: str, request: Request):
        """Get the profile of one person: a free search in lemlist for exactly this LinkedIn profile."""
        if not ours(request):
            return Response("Not from this page", 403)
        with opened() as db:
            c = company.the_person(db, account_id, person_id, today())
            if not c:
                return show("missing.html", 404)
            who, api = c["p"]["profile"], finder.door()
            if api and who and not c["p"]["stop"] and finder.can(db)["people"]:
                try:
                    profiles.save(db, who, profiles.by_profile(api, [who]).get(who))
                except (RuntimeError, ValueError, AttributeError, requests.RequestException) as e:
                    print("profile failed:", type(e).__name__, str(e)[:200], flush=True)
        return RedirectResponse(f"/companies/{up.quote(account_id, safe='')}/people/{up.quote(person_id, safe='')}", 303)

    @app.post("/companies/{account_id}/people/{person_id}/forget")
    def forget(account_id: str, person_id: str, request: Request, sure: str = Form("", max_length=3)):
        """Takes one person out of every table. It can't be undone, so the page asks for a tick first."""
        if not ours(request):
            return Response("Not from this page", 403)
        back = f"/companies/{up.quote(account_id, safe='')}"
        if sure != "yes":
            return RedirectResponse(f"{back}/people/{up.quote(person_id, safe='')}#forget", 303)
        with opened() as db:
            done = persons.forget(db, person_id, account_id)
            for a in done["accounts"] if done else []:
                company.refresh(db, a, today())
        return RedirectResponse(back + "?forgotten=1", 303) if done else show("missing.html", 404)

    @app.get("/companies/{account_id}/signals")
    def signals(account_id: str, request: Request):
        q = given(request, ["kind", "useful", "new"])
        with opened() as db:
            c = company.history(db, account_id, q, today())
        here = f"/companies/{up.quote(account_id, safe='')}/signals"
        return show("signals.html", c=c, q=q, here=here, query=address("", q), tab="signals") if c else show("missing.html", 404)

    @app.get("/companies/{account_id}/history")
    def history(account_id: str, request: Request):
        q = given(request, ["show"])
        with opened() as db:
            c = timeline.build(db, account_id, q, today())
        return show("timeline.html", c=c, q=q, here=f"/companies/{up.quote(account_id, safe='')}/history", tab="history") if c else show("missing.html", 404)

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
        at = company.worked_out(db)
        lines, accounts = (db.execute(f"select count(*) from {t}").fetchone()[0] for t in ("lines", "accounts"))
    if lines < accounts or (at and app.state.old(at)):
        print("Working out the list of companies", flush=True)
        app.state.again()
    print(f"The companies are on http://127.0.0.1:{port}/companies. Stop with Ctrl+C.", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")                                               # only this computer, because this way has no login
