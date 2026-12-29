"""Agent helper, the Guard. Once a day it reads Pipedrive and lemlist and writes down which companies must be left alone, and why, into the table 'blocks'.
It only reads: every request goes through 'get', and there is no other way out. Both services must answer in full, or nothing is changed and the old check runs out by itself.
Needs PIPEDRIVE_API_TOKEN and LEMLIST_API_KEY in the server's own settings. Both keys could also write, so they are used nowhere else."""
import collections
import datetime as dt
import json
import os
import time

import requests

from engine import score
from engine.match import Accounts
from engine.text import brand, domain, key, names, slug

from . import store

CFG = json.loads((store.ROOT / "config" / "guard.json").read_text())
PIPEDRIVE, LEMLIST = "https://api.pipedrive.com/api/v2/", "https://api.lemlist.com/api/"
ORDER = ["client", "left", "deal", "answered", "lemlist", "won", "group", "written"]            # the first one that is true is shown
STATE = {"client": "Not now", "left": "Not now", "deal": "Ask first", "answered": "Ask first", "lemlist": "In lemlist", "won": "Ask first", "group": "Ask first", "written": "Wait"}


class Api:
    """GET and nothing else."""
    def __init__(self, base: str, headers=None, auth=None):
        self.base, self.s = base, requests.Session()
        self.s.headers.update(headers or {})
        self.s.auth = auth

    def get(self, path: str, **params):
        for wait in (2, 10, 30, None):
            time.sleep(0.15)                                                                      # lemlist takes 20 questions in 2 seconds
            r = self.s.request("GET", self.base + path, params=params, timeout=90, allow_redirects=False)      # a redirect could carry the key to another site
            if r.status_code not in (429, 500, 502, 503, 504) or wait is None:
                break
            after = r.headers.get("Retry-After", "")
            time.sleep(min(int(after), 60) if after.isdigit() else wait)
        if r.status_code != 200:
            raise RuntimeError(f"{path.split('?')[0]} answered {r.status_code}")
        return r.json()


def pipedrive(api) -> dict:
    def every(path, **k):
        cursor, out = None, []
        while True:
            a = api.get(path, limit=500, **k, **({"cursor": cursor} if cursor else {}))
            if not a.get("success"):
                raise RuntimeError(f"{path} did not succeed")
            out += a["data"] or []
            cursor = (a.get("additional_data") or {}).get("next_cursor")
            if not cursor:
                return out

    orgs, deals = every("organizations", include_fields="won_deals_count"), every("deals", status="open")
    if not orgs:
        raise RuntimeError("Pipedrive shows no companies. The key may not see them.")
    alone, people = sorted({d["person_id"] for d in deals if not d.get("org_id") and d.get("person_id")}), {}
    for i in range(0, len(alone), 100):                                                           # a deal without a company still has a person
        for p in every("persons", ids=",".join(map(str, alone[i:i + 100]))):
            people[p["id"]] = p
    return {"orgs": orgs, "deals": deals, "people": people}


def lemlist(api, today: dt.date) -> dict:
    def every(path, **k):
        out, seen = [], set()
        while True:
            a = api.get(path, version="v2", limit=100, offset=len(out), **k)
            a = a.get("campaigns", []) if isinstance(a, dict) else a
            new = [x for x in a if x["_id"] not in seen]
            seen |= {x["_id"] for x in new}
            out += a
            if len(a) < 100 or not new:
                return out

    keep = (today - dt.timedelta(days=CFG["draft_days"])).isoformat()
    campaigns = every("campaigns")
    if not campaigns:
        raise RuntimeError("lemlist shows no campaigns. The key may not see them.")
    live = [c for c in campaigns if c.get("status") in CFG["live"] or (c.get("status") == "draft" and c["createdAt"][:10] >= keep)]
    leads = [{**{k: x.get(k) or "" for k in ("email", "linkedinUrl", "companyName", "companyDomain", "state")}, "campaign": c["name"]} for c in live for x in api.get(f"v2/campaigns/{c['_id']}/export/leads", state="all", format="json")]
    since = (today - dt.timedelta(days=score.CFG["contacted_wait_days"])).isoformat() + "T00:00:00Z"
    sent = [{"email": x.get("leadEmail") or "", "linkedinUrl": ((x.get("lead") or {}).get("variables") or {}).get("linkedinUrl") or "", "companyName": x.get("leadCompanyName") or "", "companyDomain": ((x.get("lead") or {}).get("variables") or {}).get("companyDomain") or "", "day": x["createdAt"][:10]}
            for kind in CFG["written"] for x in every("activities", type=kind, minDate=since)]
    return {"leads": leads, "sent": sent, "stopped": api.get("v2/unsubscribes/exports/variables", format="json")}


class Finder:
    """Which of our companies is meant. When in doubt all of them, because a wrong block costs less than a wrong message."""
    def __init__(self, db):
        self.all = [dict(r) for r in db.execute("select id, name, country, website, aliases from accounts")]
        self.idx = Accounts([{**a, "aliases": json.loads(a["aliases"] or "[]")} for a in self.all])
        self.mail, self.profile = {}, {}
        for p in db.execute("select account_id, email, linkedin from people"):
            if p["email"]:
                self.mail[p["email"].lower()] = p["account_id"]
            if slug(p["linkedin"]):
                self.profile[slug(p["linkedin"])] = p["account_id"]

    def find(self, name="", site="", email="", linkedin="") -> set[str]:
        out = {self.mail.get(email.lower()), self.profile.get(slug(linkedin))} - {None}
        out |= {a["id"] for k in names(name) if len(k) >= 3 for a in self.idx.by_name.get(k, [])}
        return out | {a["id"] for d in {domain(site), domain(email)} - {""} for a in self.idx.by_domain.get(d, [])}


def day(s: str) -> str:
    return f"{dt.date.fromisoformat(s):%-d %B %Y}"


def reasons(find: Finder, p: dict, l: dict) -> dict[str, dict[str, tuple]]:
    """-> {account: {kind of reason: (why, until)}}"""
    out = collections.defaultdict(dict)

    def add(ids, kind, why, until=""):
        for i in ids:
            if kind not in out[i] or until > out[i][kind][1]:
                out[i][kind] = (why, until)

    orgs = {o["id"]: o for o in p["orgs"]}
    where = lambda o: find.find(o["name"] or "", o.get("website") or "")
    for o in p["orgs"]:
        status = (o.get("custom_fields") or {}).get(CFG["client_field"])
        status = status.get("id") if isinstance(status, dict) else status
        if status == CFG["client_now"]:
            add(where(o), "client", "Already a client.")
        elif status == CFG["client_before"] or (o.get("won_deals_count") or 0) > 0 or set(o.get("label_ids") or []) & set(CFG["client_labels"]):
            add(where(o), "won", "We worked with them before, says Pipedrive. Ask who knows them.")
    groups = {}
    for d in p["deals"]:
        person = p["people"].get(d.get("person_id")) or {}
        o = orgs.get(d.get("org_id") or person.get("org_id"))
        ids = where(o) if o else set().union(find.find(d.get("title") or ""), *(find.find(email=e.get("value") or "") for e in person.get("emails") or []))
        kind = "client" if d.get("pipeline_id") in CFG["client_pipelines"] else "deal"
        add(ids, kind, "Already a client." if kind == "client" else "There is an open deal in Pipedrive.")
        if o and brand(o["name"] or ""):
            groups.setdefault(brand(o["name"]), o["name"])
    for a in find.all:
        g = groups.get(brand(a["name"]))
        if g and key(g) != key(a["name"]):
            add([a["id"]], "group", f"Maybe the same group as {g}, where we have an open deal.")
    for x in l["leads"]:
        ids = find.find(x["companyName"], x["companyDomain"], x["email"], x["linkedinUrl"])
        add(ids, "answered" if any(w in x["state"].lower() for w in CFG["answered"]) else "lemlist", f"Someone there answered in the campaign “{x['campaign']}”." if any(w in x["state"].lower() for w in CFG["answered"]) else f"Already in the campaign “{x['campaign']}”.")
    for x in l["sent"]:
        free = (dt.date.fromisoformat(x["day"]) + dt.timedelta(days=score.CFG["contacted_wait_days"])).isoformat()
        add(find.find(x["companyName"], x["companyDomain"], x["email"], x["linkedinUrl"]), "written", f"Someone there got a message from us on {day(x['day'])}. Free again on {day(free)}.", free)
    for x in l["stopped"]:
        if x["value"].startswith("@"):
            add({a["id"] for a in find.idx.by_domain.get(domain(x["value"][1:]), [])}, "left", "The whole company is on the block list in lemlist.")
    return out


def stop_people(db, stopped: list[dict]) -> collections.Counter:
    """Someone who asked us to stop is never picked again. An address that bounced is taken off, the person stays."""
    n = collections.Counter()
    for x in stopped:
        v = x["value"].strip().lower()
        if v.startswith("@") or not v:
            continue
        if x.get("source") == "bounced":
            n["addresses taken off"] += db.execute("update people set email = '', email_state = 'Bounced' where lower(email) = ?", (v,)).rowcount
        elif "@" in v:
            n["people who must not be contacted"] += db.execute("update people set suppressed = 1 where lower(email) = ? and suppressed = 0", (v,)).rowcount
        elif "linkedin.com/in/" in v:
            ids = [r["id"] for r in db.execute("select id, linkedin from people where suppressed = 0") if slug(r["linkedin"]) == slug(v)]
            n["people who must not be contacted"] += len(ids)
            db.executemany("update people set suppressed = 1 where id = ?", [(i,) for i in ids])
    return n


def due(db, now: dt.datetime) -> bool:
    last = db.execute("select max(started) from runs where agent = 'guard' and ended is not null").fetchone()[0]
    return not last or str(last)[:19] < (now - dt.timedelta(hours=CFG["every_hours"])).strftime("%Y-%m-%d %H:%M:%S")


def run(db, force=False, today=None, p=None, l=None, env=os.environ) -> dict:
    token, secret = env.get("PIPEDRIVE_API_TOKEN", "").strip(), env.get("LEMLIST_API_KEY", "").strip()
    missing = [n for n, v in (("PIPEDRIVE_API_TOKEN", token or p), ("LEMLIST_API_KEY", secret or l)) if not v]
    if missing:
        return {"guard": "off, missing: " + ", ".join(missing)}
    if not force and not due(db, dt.datetime.now(dt.timezone.utc)):
        return {"guard": "checked already today"}
    today, run_id = today or dt.date.today(), store.start(db, "guard")
    try:
        crm = pipedrive(p or Api(PIPEDRIVE, {"x-api-token": token}))
        mail = lemlist(l or Api(LEMLIST, auth=("", secret)), today)
    except Exception as e:                                                                        # the run stays open, so the next one tries again and the website shows it
        return {"guard": f"failed, the old check stays: {str(e)[:160] if isinstance(e, RuntimeError) else type(e).__name__}"}
    find, n = Finder(db), collections.Counter()
    why, rows = reasons(find, crm, mail), []
    for a in find.all:
        kind = next((k for k in ORDER if k in why.get(a["id"], {})), None)
        text, until = why[a["id"]][kind] if kind else ("", "")
        rows.append((a["id"], a["name"], STATE.get(kind, ""), text, until, today.isoformat()))
        n[STATE.get(kind, "free")] += 1
    with db:
        n.update(stop_people(db, mail["stopped"]))
        db.execute("delete from blocks")
        db.executemany("insert into blocks(account_id, company, state, why, until, checked_at) values (?,?,?,?,?,?)", rows)
    out = {"companies checked": len(rows), "open deals": len(crm["deals"]), "leads in campaigns": len(mail["leads"]), "messages sent": len(mail["sent"]), **n}
    store.finish(db, run_id, out)
    return out
