"""Agent helper, the Guard. Once a day it reads Pipedrive and lemlist and writes down which companies must be left alone, and why, into the tables 'contacts', 'wrote', 'blocks' and 'company_checks'.
It only reads: every request goes through 'get', and there is no other way out. Every service it uses must answer in full, or nothing is changed and the old check runs out by itself.
Needs LEMLIST_API_KEY in the server's own settings, and PIPEDRIVE_API_TOKEN when "pipedrive" is true in config/guard.json. Both keys could also write, so they are used nowhere else."""
import collections
import datetime as dt
import hashlib
import json
import os
import re
import time

import requests

from engine import score
from engine.match import Accounts
from engine.old_tables import SOURCE as FIRST_CHECK
from engine.text import brand, domain, key, names, slug

from . import store

CFG = json.loads((store.ROOT / "config" / "guard.json").read_text())
PIPEDRIVE, LEMLIST = "https://api.pipedrive.com/api/v2/", "https://api.lemlist.com/api/"
SOURCE = "Daily check"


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


def idle(c) -> bool:
    """A paused campaign or a draft that blocks nobody, by Pat's choice."""
    if c["status"] == "draft":
        return c["name"] in CFG["idle_drafts"]
    return bool(CFG["idle"]) and c["status"] == "paused" and bool(re.search(CFG["idle"], c["name"] or ""))


def rules() -> str:
    """Changes when config/guard.json changes. Then the check runs again at once and not only tomorrow."""
    return hashlib.sha256(json.dumps(CFG, sort_keys=True).encode()).hexdigest()[:12]


def _message(kind: str, x: dict) -> dict:
    """One message that went out, with who wrote it and to whom. What lemlist does not say stays empty."""
    v = (x.get("lead") or {}).get("variables") or {}
    return {"id": x["_id"], "email": x.get("leadEmail") or "", "linkedinUrl": v.get("linkedinUrl") or "", "companyName": x.get("leadCompanyName") or "", "companyDomain": v.get("companyDomain") or "", "day": x["createdAt"][:10],
            "name": f"{x.get('leadFirstName') or v.get('firstName') or ''} {x.get('leadLastName') or v.get('lastName') or ''}".strip(), "title": v.get("jobTitle") or "", "sender": x.get("sendUserName") or "",
            "way": "LinkedIn" if kind.startswith("linkedin") else "Email", "subject": x.get("subject") or "", "campaign": x.get("campaignName") or "",
            "contact": x.get("contactId") or "", "campaign_id": x.get("campaignId") or "", "lead": x.get("leadId") or "", "step": x.get("stepId") or "", "paused": int(bool((x.get("lead") or {}).get("isPaused")))}


def lemlist(api, today: dt.date, ours: set[str] = frozenset()) -> dict:
    """ours: campaigns into which the engine puts people. They count at any age, also as a draft."""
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
    live = [c for c in campaigns if not idle(c) and (c.get("status") in CFG["live"] or (c.get("status") == "draft" and (c["createdAt"][:10] >= keep or c["_id"] in ours)))]
    leads = [{**{k: x.get(k) or "" for k in ("email", "linkedinUrl", "companyName", "companyDomain", "state")}, "campaign": c["name"]} for c in live for x in api.get(f"v2/campaigns/{c['_id']}/export/leads", state="all", format="json")]
    since = (today - dt.timedelta(days=score.CFG["contacted_wait_days"])).isoformat() + "T00:00:00Z"
    sent = [_message(kind, x) for kind in CFG["written"] for x in every("activities", type=kind, minDate=since)]
    return {"leads": leads, "sent": sent, "stopped": api.get("v2/unsubscribes/exports/variables", format="json"), "idle": [c["name"] for c in campaigns if idle(c)]}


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


def facts(find: Finder, p: dict, l: dict) -> set[tuple]:
    """-> {(account, person, kind, date, what)}, the rows of the table 'contacts'"""
    out = set()

    def add(ids, kind, what="", person="", date=""):
        out.update((i, person, kind, date, what) for i in ids)

    orgs = {o["id"]: o for o in p["orgs"]}
    where = lambda o: find.find(o["name"] or "", o.get("website") or "")
    for o in p["orgs"]:
        status = (o.get("custom_fields") or {}).get(CFG["client_field"])
        status = status.get("id") if isinstance(status, dict) else status
        if status == CFG["client_now"]:
            add(where(o), "client", o["name"])
        elif status == CFG["client_before"] or (o.get("won_deals_count") or 0) > 0 or set(o.get("label_ids") or []) & set(CFG["client_labels"]):
            add(where(o), "ask first", "We worked with them before, says Pipedrive. Ask who knows them.")
    groups = {}
    for d in p["deals"]:
        person = p["people"].get(d.get("person_id")) or {}
        o = orgs.get(d.get("org_id") or person.get("org_id"))
        ids = where(o) if o else set().union(find.find(d.get("title") or ""), *(find.find(email=e.get("value") or "") for e in person.get("emails") or []))
        add(ids, "client" if d.get("pipeline_id") in CFG["client_pipelines"] else "open deal", d.get("title") or "")
        if o and brand(o["name"] or ""):
            groups.setdefault(brand(o["name"]), o["name"])
    for a in find.all:                                                                            # also when the group itself is not one of our companies
        g = groups.get(brand(a["name"]))
        if g and key(g) != key(a["name"]):
            add([a["id"]], "ask first", f"Maybe the same group as {g}, where we have an open deal.")
    for x in l["leads"]:
        ids = find.find(x["companyName"], x["companyDomain"], x["email"], x["linkedinUrl"])
        add(ids, "campaign", x["campaign"], x["email"].lower())
        if any(w in x["state"].lower() for w in CFG["answered"]):
            add(ids, "ask first", f"Someone there answered in the campaign “{x['campaign']}”.")
    for x in l["sent"]:
        add(find.find(x["companyName"], x["companyDomain"], x["email"], x["linkedinUrl"]), "written", "", x["email"].lower(), x["day"])
    for x in l["stopped"]:
        if x["value"].startswith("@"):
            add({a["id"] for a in find.idx.by_domain.get(domain(x["value"][1:]), [])}, "ask first", "The whole company is on the block list in lemlist.")
    return out


def wrote(find: Finder, sent: list[dict]) -> list[tuple]:
    """The rows of the table 'wrote': the same messages as in 'contacts', with everything that the page tells about them."""
    return sorted({(x["id"], i): (x["id"], i, x["email"].lower(), x["name"], x["title"], x["sender"], x["way"], x["subject"], x["campaign"], x["day"])
                   for x in sent for i in find.find(x["companyName"], x["companyDomain"], x["email"], x["linkedinUrl"])}.values())


def stop_people(db, stopped: list[dict]) -> collections.Counter:
    """Someone who asked us to stop is never picked again, also when a later import brings them back. An address that bounced is taken off, the person stays."""
    n = collections.Counter()
    for x in stopped:
        v = x["value"].strip().lower()
        if x.get("source") == "bounced":
            db.execute("delete from found_emails where email = ?", (v,))
            n["addresses taken off"] += db.execute("update people set email = '', email_state = 'Bounced' where email <> '' and lower(email) = ?", (v,)).rowcount
        elif "linkedin.com/in/" in v or ("@" in v and not v.startswith("@")):
            kind, value = ("linkedin", slug(v)) if "linkedin.com/in/" in v else ("email", v)
            n["new on the block list"] += db.execute("insert or ignore into blocks(kind, value, note, source) values (?,?,?,?)", (kind, value, "On the block list in lemlist", SOURCE)).rowcount
    return n


def due(db, now: dt.datetime) -> bool:
    r = db.execute("select started, numbers from runs where agent = 'guard' and ended is not null order by id desc limit 1").fetchone()
    last = r and r["started"]
    return not last or json.loads(r["numbers"] or "{}").get("rules") != rules() or str(last)[:19] < (now - dt.timedelta(hours=CFG["every_hours"])).strftime("%Y-%m-%d %H:%M:%S")


def run(db, force=False, today=None, p=None, l=None, env=os.environ) -> dict:
    token, secret = env.get("PIPEDRIVE_API_TOKEN", "").strip(), env.get("LEMLIST_API_KEY", "").strip()
    both = CFG["pipedrive"]
    missing = [n for n, v in (("PIPEDRIVE_API_TOKEN", token or p or not both), ("LEMLIST_API_KEY", secret or l)) if not v]
    if missing:
        return {"guard": "off, missing: " + ", ".join(missing)}
    if not force and not due(db, dt.datetime.now(dt.timezone.utc)):
        return {"guard": "checked already today"}
    today, run_id = today or dt.date.today(), store.start(db, "guard")
    try:
        crm = pipedrive(p or Api(PIPEDRIVE, {"x-api-token": token})) if both else {"orgs": [], "deals": [], "people": {}}
        ours = {r[0] for r in db.execute("select campaign_id from pushed where campaign_id <> '' union select campaign_id from placed")}
        mail = lemlist(l or Api(LEMLIST, auth=("", secret)), today, ours)
    except Exception as e:                                                                        # the run stays open, so the next one tries again and the website shows it
        return {"guard": f"failed, the old check stays: {str(e)[:160] if isinstance(e, RuntimeError) else type(e).__name__}"}
    find = Finder(db)
    rows, n = facts(find, crm, mail), collections.Counter()
    for kind in ("client", "open deal", "campaign", "written", "ask first"):
        n[kind] = len({r[0] for r in rows if r[2] == kind})
    with db:
        n.update(stop_people(db, mail["stopped"]))
        if both:                                                                                  # only our own rows, what came from a file stays
            db.execute("delete from contacts where source in (?, ?)", (SOURCE, FIRST_CHECK))
        else:                                                                                     # what Pipedrive said the last time stays: a client does not stop being one
            db.execute("delete from contacts where (source in (?, ?) and kind in ('campaign', 'written')) or (source = ? and kind = 'ask first')", (SOURCE, FIRST_CHECK, SOURCE))
        db.executemany("delete from contacts where kind = 'campaign' and what = ?", [(x,) for x in mail.get("idle", [])])      # also the rows that an older file brought
        db.executemany("insert or ignore into contacts(account_id, person, kind, date, what, source) values (?,?,?,?,?,?)", [(*r, SOURCE) for r in sorted(rows)])
        db.execute("delete from wrote")
        db.execute("delete from touches")
        db.executemany("insert or ignore into touches(id, contact_id, campaign_id, lead_id, step, paused) values (?,?,?,?,?,?)", [(x["id"], x["contact"], x["campaign_id"], x["lead"], x["step"], x["paused"]) for x in mail["sent"]])
        db.execute("delete from letters where id not in (select id from touches)")                # nobody can see them any more
        db.executemany("insert into wrote(id, account_id, person, name, title, sender, way, subject, campaign, date) values (?,?,?,?,?,?,?,?,?,?)", wrote(find, mail["sent"]))
        db.execute("delete from company_checks")
        db.executemany("insert into company_checks(account_id, checked_at) values (?,?)", [(a["id"], today.isoformat()) for a in find.all])
    out = {"services": "Pipedrive and lemlist" if both else "lemlist", "companies checked": len(find.all), "open deals": len(crm["deals"]), "leads in campaigns": len(mail["leads"]), "messages sent": len(mail["sent"]), "campaigns that block nobody": len(mail.get("idle", [])), "rules": rules(), **n}
    store.finish(db, run_id, out)
    return out
