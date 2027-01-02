"""How many people a company has, what it does and where it sits, as lemlist's people database says it. Free, and no AI. The Finder gets these words with every answer already, and until now only the website was kept.
Only empty fields are filled, and each value keeps where it came from (table 'facts'). First what earlier answers say (table 'lookups'), then lemlist is asked for the companies with a signal and a gap, many in one question."""
import collections
import datetime as dt
import json
import os
import re

import requests

from engine import enrich, facts
from engine.text import domain

from . import finder, store

CFG = finder.CFG["firms"]
GAP = "(a.people is null or coalesce(a.sector, '') = '' or coalesce(a.country, '') = '')"
LISTED = "a.origin = 'found in a public register' and coalesce(a.website, '') = ''"                # a register says all that, but often no website, and without one the Watcher can't look for its jobs


class Given:
    """The rows of one question that was asked for many companies, for agents/finder.py (which). It asks nobody."""
    def __init__(self, sites=(), names=()): self.sites, self.names = list(sites), list(names)

    def search(self, what: str, filters: dict, includes) -> tuple[list[dict], int]:
        rows = self.sites if "currentCompanyWebsiteUrl" in filters else self.names
        land = filters.get("currentCompanyCountry")
        rows = [r for r in rows if not land or (r.get("company_headquarters_country") or "") in ("", *land)]
        return rows, len(rows)


def says(a: dict, firm: dict) -> dict:
    """-> {field: (value, the words, the link)} for what we don't know yet. The number counts people with a profile, so a company has at least so many. A small number says nothing: in a factory few people have one."""
    out, link, many = {}, firm.get("link") or "", firm.get("many") or 0
    if not a["people"] and many >= CFG["least"]:
        out["people"] = many, f"At least {many:,} people: so many have a profile at “{firm['name']}”, says lemlist", link
    line = facts.sector(a["name"]) or CFG["sectors"].get(firm.get("sector") or "", "")
    if not a["sector"] and line:
        out["sector"] = line, f"lemlist calls “{firm['name']}”: {firm.get('sector') or 'nothing'}", link
    if not a["country"] and firm.get("country"):
        out["country"] = firm["country"], f"The head office of “{firm['name']}” is there, says lemlist", link
    return out


def read(db) -> collections.Counter:
    """What the answers that we have already say about companies with a gap."""
    n, best = collections.Counter(), {}
    for r in db.execute(f"select a.id, a.name, a.people, a.sector, a.country, k.note from lookups k join accounts a on a.id = k.account_id where k.company_id <> '' and k.state = 'done' and {GAP} order by k.id").fetchall():
        best[r["id"]] = dict(r)                                                            # the newest one counts
    for i, r in best.items():
        firm = json.loads(r["note"]).get("firm")
        if firm and (found := says(r, firm)):
            facts.save(db, i, found)
            n.update({f"{k} known": 1 for k in found})
            n["companies"] += 1
    return n


def line(db, now: dt.datetime) -> list[dict]:
    """Companies with a signal and a gap that nobody has asked for, the newest first, and after them those from a public register whose website we don't know. Who is outside Europe or sells what we sell is left out."""
    ago = (now - dt.timedelta(days=CFG["again_days"])).strftime("%Y-%m-%d %H:%M:%S")
    rows = db.execute(f"""select a.id, a.name, a.aliases, a.country, a.sector, a.people, a.website from accounts a where ({GAP} and exists (select 1 from signals s where s.account_id = a.id) or {LISTED})
      and not exists (select 1 from lookups k where k.account_id = a.id and (k.company_id <> '' or k.what = 'firm' and k.at > ?)) order by case when {LISTED} then 1 else 0 end, a.id desc""", (ago,)).fetchall()
    out = []
    for r in rows:
        w = {**dict(r), "names": [r["name"], *json.loads(r["aliases"] or "[]")], "website": domain(r["website"] or ""), "seat": r["country"] or ""}
        if enrich.target(w)[0] != "no" and not enrich.institution(w["name"], w["sector"] or ""):
            out.append(w)
    return out


def groups(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    """-> [(what is asked for: 'site', or the country for names, '' when we don't know it, the companies)]"""
    out, sites, lands = [], [w for w in rows if w["website"]], collections.defaultdict(list)
    for w in rows:
        if not w["website"]:
            lands[w["seat"]].append(w)
    for what, ws, size in [("site", sites, CFG["sites"]), *((land, ws, CFG["names"]) for land, ws in lands.items())]:
        out += [(what, ws[i:i + size]) for i in range(0, len(ws), size)]
    return out


def ask(api, what: str, ws: list[dict]) -> dict[str, tuple[dict | None, list[dict]]]:
    """One question for many companies -> {our id: (the company in lemlist when we are sure, those that could be meant)}"""
    if what == "site":
        rows = api.search("companies", {"currentCompanyWebsiteUrl": [w["website"] for w in ws]}, finder.FIRM)[0]
        return {w["id"]: finder.which(w, Given(sites=rows)) for w in ws}
    names = list(dict.fromkeys(s for w in ws for n in w["names"][:2] for s in finder.spellings(n)[:CFG["spellings"]]))
    rows = api.search("companies", {"currentCompany": names, **({"currentCompanyCountry": [what]} if what else {})}, finder.FIRM)[0]
    if what:
        return {w["id"]: finder.which(w, Given(names=rows)) for w in ws}
    return {w["id"]: (far(w, more), more) for w in ws for more in [finder.which(w, Given(names=rows))[1]]}


def far(w: dict, found: list[dict]) -> dict | None:
    """A company of which we know only the name. When one entry with this name is far bigger than all others and sits outside Europe, it is that one, and the company is none for us. Inside Europe nothing is taken: there it could become a lead with the data of somebody else."""
    big = max(found, key=lambda c: c["many"], default=None)
    sure = big and big["country"] and big["country"] not in enrich.COUNTRIES and big["many"] >= finder.CFG["big"] and all(c["many"] * 20 <= big["many"] for c in found if c is not big)
    return big if sure else None


def run(db, api=None, env=os.environ, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    n = read(db)
    door = api or finder.door(env)
    if not CFG["on"] or not door:
        return dict(n) or {"firms": "nothing new"}
    api, todo = finder.Counted(door), line(db, now)
    for what, ws in groups(todo[:CFG["per_run"]]):
        if api.free is not None and api.free < CFG["leave_free"]:
            n["the rest of today is for the button and the photos"] = 1
            break
        before = api.n
        try:
            answers = ask(api, what, ws)
        except (RuntimeError, ValueError, KeyError, TypeError, requests.RequestException) as e:
            print("Firms   ", type(e).__name__, str(e)[:100], flush=True)
            n["did not work"] += 1
            break
        for k, w in enumerate(ws):
            firm, more = answers[w["id"]]
            numbers = {"searches": (api.n - before) if not k else 0, "auto": 1, **({"free": api.free} if api.free is not None else {})}
            with db:
                db.execute("insert into lookups(account_id, what, state, company_id, note, numbers, at) values (?, 'firm', ?, ?, ?, ?, ?)", (w["id"], "done" if firm else "choose" if more else "no company", firm["id"] if firm else "",
                           json.dumps({"firm": firm} if firm else {}, ensure_ascii=False), json.dumps(numbers), now.strftime("%Y-%m-%d %H:%M:%S")))
            n["asked for"] += 1
            n["found in lemlist"] += bool(firm)
    n += read(db)
    n["searches"], n["still in the line"] = api.n, len(line(db, now))
    return dict(n)
