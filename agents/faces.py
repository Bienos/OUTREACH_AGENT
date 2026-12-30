"""Agent helper, the photos of the people in the buying committees. Pat asked for them on 30 December 2026. It asks lemlist's people database for the link to the photo, by the LinkedIn profile that we already have, and keeps a small copy in the table 'faces'.
It never opens LinkedIn pages. A photo counts only when lemlist answers with exactly the profile we asked for. A photo is personal data: only people who sit in a committee now have one, nobody who may not be written to,
and what is not needed any more is deleted in each run. The search changes nothing in lemlist and costs no credits. Needs LEMLIST_API_KEY."""
import base64
import collections
import datetime as dt
import json
import os
import urllib.parse as up

import requests

from engine import company

from . import guard, picture, store
from .readers import Refused, Web

CFG = json.loads((store.ROOT / "config" / "faces.json").read_text())
FIELDS = ["linkedin_short", "canonical_shorthand_name", "shorthand_name_list", "lead_logo_url"]


class Door(guard.Api):
    def search(self, slugs: list[str]) -> list[dict]:
        """One free search in the people database. It has to be a POST, but nothing is saved or changed there."""
        r = self.s.request("POST", self.base + "database/people", json={"filters": [{"filterId": "leadLinkedInSlug", "in": slugs, "out": []}], "page": 1, "size": 100, "includes": FIELDS}, timeout=90, allow_redirects=False)
        if r.status_code != 200:
            raise RuntimeError(f"lemlist answered {r.status_code}")
        return r.json().get("results") or []


def same(slug: str) -> str:
    """One way to write a profile: 'j%C3%B6rg-x' and 'jörg-x' are the same."""
    return up.unquote(slug or "").lower()


def photos(rows: list[dict]) -> dict[str, str]:
    """{profile: the link to its photo}. The grey figure for people without a photo comes from another server and is left out."""
    out = {}
    for r in rows:
        link = r.get("lead_logo_url") or ""
        u = up.urlsplit(link)
        if u.scheme == "https" and u.netloc == CFG["host"] and "/profile-" in u.path:
            for s in {same(x) for x in [r.get("linkedin_short"), r.get("canonical_shorthand_name"), *(r.get("shorthand_name_list") or [])] if x}:
                out.setdefault(s, link)
    return out


def fetch(web, link: str) -> tuple[str, bytes]:
    """-> (found | none | no answer, the picture). Refused goes up: then the run stops."""
    if not web.allowed(link):
        raise Refused("robots.txt says no")
    try:
        data = web.get(link)[0]
    except requests.RequestException:
        return "no answer", b""
    return ("found", data) if picture.kind(data) and len(data) <= CFG["biggest_kb"] * 1000 else ("none", b"")


def _save(db, slug: str, state: str, data: bytes = b"") -> None:
    with db:
        db.execute("insert into faces(slug, state, kind, data) values (?,?,?,?) on conflict (slug) do update set state = excluded.state, kind = excluded.kind, data = excluded.data, at = current_timestamp", (slug, state, picture.kind(data), base64.b64encode(data).decode()))


def run(db, api=None, web=None, today=None, now=None) -> dict:
    have, n = {r[0]: (r[1], str(r[2])[:19]) for r in db.execute("select slug, state, at from faces")}, collections.Counter()
    needed = company.seated(db, today) if CFG["on"] else []
    gone = sorted(set(have) - set(needed))
    if gone:
        with db:
            db.executemany("delete from faces where slug = ?", [(s,) for s in gone])
        n["taken away"] = len(gone)
    if not CFG["on"]:
        return {"faces": "off", **n}
    if not api and not os.environ.get("LEMLIST_API_KEY"):
        return {"faces": "no key for lemlist", **n}
    ago = lambda days: ((now or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    rest, old = ago(CFG["rest_days"]), ago(CFG["again_days"])
    if any(state == "said no" and at > rest for state, at in have.values()):
        return {"faces": "the picture server said no, so nobody is asked for a while", **n}
    todo = [s for s in needed if s not in have or have[s][1] < (old if have[s][0] in ("found", "none") else rest)][:CFG["per_run"]]
    if not todo:
        return {"faces": "nobody left to look for", **n}
    api, web, run_id = api or Door(guard.LEMLIST, auth=("", os.environ["LEMLIST_API_KEY"])), web or Web(), store.start(db, "faces")
    try:
        for i in range(0, len(todo), CFG["per_search"]):
            some = todo[i:i + CFG["per_search"]]
            links = photos(api.search(sorted({x for s in some for x in (s, same(s))})))
            for s in some:
                n["people looked for"] += 1
                try:
                    state, data = fetch(web, links[same(s)]) if same(s) in links else ("none", b"")
                except Refused as e:
                    _save(db, s, "said no")
                    n["stopped"], stop = 1, str(e)[:120]
                    store.finish(db, run_id, dict(n))
                    return {**n, "why": stop}
                _save(db, s, state, data)
                n[state] += 1
    except (RuntimeError, ValueError, AttributeError, requests.RequestException) as e:
        n["lemlist did not answer"] = 1                                                  # the others keep their turn for the next run
        print("Faces   ", type(e).__name__, str(e)[:120], flush=True)
    store.finish(db, run_id, dict(n))
    return dict(n)
