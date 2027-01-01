"""Agent helper, the photos and profiles of everyone on Leads who may be written to. Pat asked for them on 30 December 2026, and for everyone on Leads on 1 January 2027. Who is on Campaigns or in a buying committee comes first. It asks lemlist's people database for the link to the photo, by the LinkedIn profile that we already have, and keeps a small copy in the table 'faces'.
It never opens LinkedIn pages. A photo counts only when lemlist answers with exactly the profile we asked for. A photo is personal data: nobody who may not be written to has one,
and what is not needed any more is deleted in each run. The search changes nothing in lemlist and costs no credits. Needs LEMLIST_API_KEY."""
import base64
import collections
import datetime as dt
import io
import json
import threading
import time
import urllib.parse as up

import requests
from PIL import Image

from engine import company, limits
from engine.text import slug

from . import finder, picture, profiles, store
from .readers import Refused, Web

CFG = json.loads((store.ROOT / "config" / "faces.json").read_text())


class Pictures(Web):
    """A refused photo says nothing about the next one, so the noes are not counted here as they are for other sites."""
    def get(self, url, **kw):
        try:
            return super().get(url, **kw)
        finally:
            self.no.clear()


class Counted:
    """The same search. free: how many lemlist itself says are left today, None when it does not say."""
    def __init__(self, api): self.api, self.free = api, None

    def search(self, *a) -> dict:
        got = self.api.search(*a)
        if type(got.get("limitation")) is int:
            self.free = got["limitation"]
        return got


def small(data: bytes) -> bytes:
    """The photo with as few bytes as possible. One that can't be read stays as it is."""
    try:
        with Image.open(io.BytesIO(data)) as i:
            out, side = io.BytesIO(), CFG["side"]
            i = i.convert("RGB")
            i.thumbnail((side, side))
            i.save(out, "WEBP", quality=CFG["quality"], method=6)
        return out.getvalue()
    except Exception:
        return data


def photo(row: dict) -> str:
    """The link to the photo. The grey figure for people without one comes from another server and is left out."""
    link = row.get("lead_logo_url") or ""
    u = up.urlsplit(link)
    return link if u.scheme == "https" and u.netloc == CFG["host"] and "/profile-" in u.path else ""


def fetch(web, link: str) -> tuple[str, bytes]:
    """-> (found | none | said no | no answer, the picture). A photo that is refused is left out and the others go on, as many as there are: Pat chose this on 1 January 2027.
    Refused goes up only for slow down or a no in robots.txt: the rest waits for the next run."""
    if not web.allowed(link):
        raise Refused("robots.txt says no")
    try:
        data = web.get(link)[0]
    except Refused as e:
        if e.code == 403:
            return "said no", b""
        raise
    except requests.RequestException:
        return "no answer", b""
    return ("found", small(data)) if picture.kind(data) and len(data) <= CFG["biggest_kb"] * 1000 else ("none", b"")


def _save(db, who: str, state: str, data: bytes = b"") -> None:
    with db:
        db.execute("insert into faces(slug, state, kind, data) values (?,?,?,?) on conflict (slug) do update set state = excluded.state, kind = excluded.kind, data = excluded.data, at = current_timestamp", (who, state, picture.kind(data), base64.b64encode(data).decode()))


def shrink(db) -> int:
    """Photos from before they were made small. When they came stays, so that they are asked for again in time."""
    n = 0
    for r in db.execute("select slug, data from faces where state = 'found' and kind <> 'image/webp'").fetchall():
        data = small(base64.b64decode(r[1]))
        if picture.kind(data) == "image/webp":
            with db:
                n += db.execute("update faces set kind = 'image/webp', data = ? where slug = ?", (base64.b64encode(data).decode(), r[0])).rowcount
    return n


def clean(db, needed: list[str]) -> int:
    """needed: who may have a photo. Profiles also for others whom we may write to, but not for longer than again_days."""
    old = f"datetime('now', '-{int(CFG['again_days']) * 1440} minutes')"
    keep, no = set(needed), {r[0] for r in db.execute("select value from blocks")}
    may = {slug(r[0]) for r in db.execute("select linkedin, lower(email) from people where may_write = 'yes' and linkedin <> ''") if r[1] not in no} - no
    late = {r[0] for r in db.execute(f"select slug from profiles where at < {old}")}
    faces_, read = ({r[0] for r in db.execute(f"select slug from {t}")} for t in ("faces", "profiles"))
    gone = {"faces": (faces_ - keep) if CFG["on"] else faces_, "profiles": {s for s in read - keep if s not in may or s in late}}
    for t, slugs in gone.items():
        if slugs:
            with db:
                db.executemany(f"delete from {t} where slug = ?", [(s,) for s in sorted(slugs)])
    return len(gone["faces"] | gone["profiles"])


def now(db, slugs: list[str], api=None, web=None) -> int:
    """The photos of one company, when somebody opens its page and we have not looked for them yet. -> how many came. It writes nothing into 'runs', because it works in the website."""
    api = CFG["on"] and (api or finder.door())
    if not api or not slugs:
        return 0
    n, web, rows = 0, web or Pictures(), profiles.by_profile(api, slugs[:CFG["per_search"]])
    for s in slugs[:CFG["per_search"]]:
        profiles.save(db, s, rows.get(s))
        link = photo(rows.get(s) or {})
        try:
            state, data = fetch(web, link) if link else ("none", b"")
        except Refused:
            break
        _save(db, s, state, data)
        n += state == "found"
    return n


def full(db) -> bool:
    """The disk of the database has little room left."""
    return hasattr(db, "pg") and db.execute("select pg_database_size(current_database())").fetchone()[0] > CFG["most_mb"] * 1_000_000


def run(db, api=None, web=None, today=None, now=None, more=None) -> dict:
    """Who is on Campaigns or in a committee. With more: everyone else on Leads, as long as more() says yes."""
    n, needed = collections.Counter(), company.reachable(db) if more else list(dict.fromkeys([*company.written(db), *company.seated(db, today)]))             # who stands on Campaigns comes first
    if not more and (gone := clean(db, needed + (company.reachable(db) if CFG["everyone"] else []))):
        n["taken away"] = gone
    if not more and CFG["on"] and (made := shrink(db)):
        n["made small"] = made
    if not CFG["on"]:
        return {"faces": "off", **n}
    api = Counted(api) if api else (d := finder.door()) and Counted(d)
    if not api:
        return {"faces": "no key for lemlist", **n}
    have = {r[0]: (r[1], str(r[2])[:19]) for r in db.execute("select slug, state, at from faces")}
    read = {r[0]: str(r[1])[:19] for r in db.execute("select slug, at from profiles")}
    ago = lambda days: ((now or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    rest, old = ago(CFG["rest_days"]), ago(CFG["again_days"])
    face = {s for s in needed if s not in have or have[s][1] < (old if have[s][0] in ("found", "none") else rest)}
    todo = [s for s in needed if s in face or read.get(s, "") < old][:None if more else limits.most(CFG["per_run"])]
    if not todo:
        return {"faces": "nobody left to look for", **n}
    web, run_id = web or Pictures(), None if more else store.start(db, "faces")                  # the long one is written down at its end, or the website would say that it broke off
    try:
        for i in range(0, len(todo), CFG["per_search"]):
            some = todo[i:i + CFG["per_search"]]
            if more and (why := "the time is over" if not more() else "few searches left today" if api.free is not None and api.free < CFG["leave_searches"] else "the disk is nearly full" if full(db) else "the picture server wants a break" if n["photos wait for the next run"] else ""):
                n["still without"], n[f"waits: {why}"] = len(todo) - i, 1
                break
            rows = profiles.by_profile(api, some)
            for s in some:
                n["people looked for"] += 1
                n["profiles"] += s in rows
                profiles.save(db, s, rows.get(s))
                link = photo(rows.get(s) or {})
                if s not in face:
                    continue
                try:
                    state, data = fetch(web, link) if link else ("none", b"")
                except Refused as e:
                    face, n["photos wait for the next run"] = set(), 1                       # the profiles go on, and whoever has no photo yet keeps the turn
                    print("Faces   ", str(e)[:120], flush=True)
                    continue
                _save(db, s, state, data)
                n[state] += 1
    except (RuntimeError, ValueError, AttributeError, requests.RequestException) as e:
        n["lemlist did not answer"] = 1                                                  # the others keep their turn for the next run
        print("Faces   ", type(e).__name__, str(e)[:120], flush=True)
    store.finish(db, run_id or store.start(db, "faces"), dict(n))
    return dict(n)


class Beside:
    """Everyone else on Leads, while the engine does its other steps. It has its own line to the database. When it breaks, the run goes on."""
    def __init__(self, where: str, api=None, web=None):
        self.over = threading.Event()
        self.work = threading.Thread(target=self._go, args=(where, api, web), daemon=True)
        if CFG["on"] and CFG["everyone"]:
            self.work.start()

    def _go(self, where, api, web):
        try:
            db = store.connect(where)
            try:
                print("Faces   ", "Leads", run(db, api, web, more=lambda: not self.over.is_set()), flush=True)
            finally:
                db.close()
        except Exception as e:
            print("Faces   ", "Leads failed:", type(e).__name__, str(e)[:200], flush=True)

    def finish(self, until: float):
        """until: a moment of time.monotonic(). Then it ends with the group of people that it has in hand."""
        if self.work.ident:
            self.work.join(max(0, until - time.monotonic()))
            self.over.set()
            self.work.join()
