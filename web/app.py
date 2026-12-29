"""The company pages: python3 run.py web. They only read, and they only listen on this computer, because there is no login yet."""
import datetime as dt
import pathlib
import threading
import urllib.parse as up
from contextlib import contextmanager

import jinja2
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from agents import store
from engine import company, dashboard

HERE = pathlib.Path(__file__).parent
FILTERS = ["q", "state", "country", "sector", "fits", "kind", "committee", "new", "sort", "page"]
FITS = {"yes": "Fits", "check": "Check first", "unknown": "Not known yet", "no": "Does not fit"}
TONE = {"Ready": "good", "Tender": "look", "One step missing": "look", "Ask first": "look"}
SAFE = {"Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow"}


def date(text: str, short: bool = False) -> str:
    d = company.day(text)
    return f"{d.day} {d:%b} {d.year}" if d and short else f"{d.day} {d:%B} {d.year}" if d else "No date"


def moment(text) -> str:
    """The database keeps UTC. The screen shows the time on this computer."""
    try:
        t = dt.datetime.fromisoformat(str(text)[:19]).replace(tzinfo=dt.timezone.utc).astimezone()
    except ValueError:
        return "Not known yet"
    return f"{t.day} {t:%B} {t.year}, {t:%H:%M}"


def make(where: str, today=dt.date.today) -> FastAPI:
    """where: a SQLite file or a Postgres address. today: a function, so that tests can choose the day."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])                              # a strange website can't reach this one through the browser
    app.mount("/static", StaticFiles(directory=HERE / "static"))
    files = dashboard.assets()                                                                                       # fonts, logo and brand.css, the same files as the dashboard
    pages = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"), autoescape=True, trim_blocks=True, lstrip_blocks=True, undefined=jinja2.StrictUndefined)
    pages.filters.update(date=date, moment=moment, number=lambda n: f"{n:,}", points=lambda p: f"{p:g}")
    busy = threading.Lock()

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
        q = {f: request.query_params.get(f, "")[:200].strip() for f in FILTERS}
        q = {f: v for f, v in q.items() if v}
        with opened() as db:
            d = company.companies(db, q, today())
        if d["at"] and old(d["at"]) and not busy.locked():
            threading.Thread(target=again, daemon=True).start()

        def to(**change) -> str:
            """The same list with other choices. A new choice starts at the first page again."""
            new = {f: v for f, v in {**q, "page": "", **change}.items() if v}
            return "/companies" + ("?" + up.urlencode(new) if new else "")
        return show("companies.html", d=d, q=q, to=to, filtered=any(f in q for f in FILTERS[:8]), roles=company.committee.ROLES, committee=company.COMMITTEE, menu="companies")

    @app.get("/companies/{account_id}")
    def one(account_id: str):
        with opened() as db:
            c = company.one(db, account_id, today())
        return show("company.html", c=c, menu="company") if c else show("missing.html", 404, menu="")

    return app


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
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")                                               # only this computer, until there is a login
