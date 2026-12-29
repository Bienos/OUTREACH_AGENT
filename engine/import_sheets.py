"""One-time import: your lead database, signal sheet and block lists -> accounts, people, signals, blocks. Reads local copies, writes nothing back."""
import collections
import datetime as dt
import re

from . import enrich, people, score
from .match import Accounts, match
from .text import day, domain, first_link, key, number, slug


def signal(row: list) -> dict:
    r = row + [""] * (35 - len(row))
    return {"id": r[29], "priority": r[2], "company": r[3], "what": r[4], "sector": r[5], "people": number(r[6]), "country": r[7], "category": r[9], "short": r[10], "text": r[11], "means": r[12],
            "date": r[13] if day(r[13]) else "", "person": r[14], "title": r[15], "sure": r[16], "why": r[17], "linkedin": r[18], "email": r[19], "second": r[20], "second_linkedin": r[21], "ask": r[22], "offer": r[23],
            "watch": r[24], "fits": r[25], "proof": r[27], "link": r[28], "account_id": r[30], "use": r[31]}


def person_from_signal(s: dict) -> dict | None:
    if not s["person"] or s["title"].startswith("Look for") or " " not in s["person"].strip():
        return None
    first, last = s["person"].strip().split(" ", 1)
    return {"first": first, "last": last, "title": s["title"], "linkedin": s["linkedin"], "email": s["email"], "email_state": "Verified" if s["email"] else "", "why": s["why"], "from_signal": s["sure"], "for": s["id"], "country": ""}


def merge_people(from_signals: list[dict], known: list[dict]) -> list[dict]:
    """The person named in the signal, completed with what the lead database knows about the same person."""
    index = {}
    for p in known:
        if p.get("linkedin"):
            index[("l", slug(p["linkedin"]))] = p
        index.setdefault(("n", key(p["first"] + p["last"])), p)
    out, used = [], set()
    for p in from_signals:
        k = index.get(("l", slug(p["linkedin"]))) if p["linkedin"] else None
        k = k or index.get(("n", key(p["first"] + p["last"])))
        if k:
            used.add(id(k))
            p = {**k, **{a: b for a, b in p.items() if b}}
            if k.get("email"):
                p["email"], p["email_state"] = k["email"], k["email_state"]
            p["country"] = k.get("country", "")
        out.append(p)
    return out + [p for p in known if id(p) not in used]


def attach(signals: list[dict], accounts: list[dict], providers: list, people_known: dict) -> tuple[Accounts, dict, list[dict]]:
    """Put every signal on an account. Companies we don't have become new accounts and go through enrichment."""
    for a in accounts:
        a["people_known"] = people_known.get(a["id"], 0)
    idx, by_account, log, n = Accounts(accounts), collections.defaultdict(list), [], 0
    for s in signals:
        m = match(s, idx)
        a = m["account"]
        if a is None:
            n += 1
            a = idx.add({"id": f"N{n:05d}", "name": s["company"], "new": True, "aliases": []})
            m = {**m, "account": a}
        src = f"Signal {s['id']}"
        for f, v in (("country", s["country"]), ("sector", s["sector"]), ("people", s["people"]), ("what", s["what"])):
            enrich.put(a, f, v, src)
        rank = {"certain": 0, "likely": 1, "new": 1, "check": 2}
        a["match_sure"] = min(a.get("match_sure", m["sure"]), m["sure"], key=lambda x: rank[x])
        by_account[a["id"]].append(s)
        log.append({"signal": s["id"], "company": s["company"], "account": a["id"], "name": a["name"], "how": m["how"], "sure": m["sure"], "note": m["note"]})
    for a in idx.by_id.values():
        if a.get("new"):
            enrich.fill(a, providers)
    return idx, by_account, log


def lead(row: dict) -> dict | None:
    """One row of the tab LEADS -> a person, or None when we would never write to them. An address that may not be used is left out, the person stays."""
    get = lambda name: next((str(v).strip() for k, v in row.items() if k.startswith(name)), "")
    if not get("Contact ID") or not get("Account ID") or get("Employer check").startswith("Check employer"):
        return None
    p = {"id": get("Contact ID"), "account_id": get("Account ID"), "first": get("First name"), "last": get("Last name"), "title": get("Job title"), "team": get("Persona"), "level": get("Seniority"), "country": get("Contact country"),
         "linkedin": get("LinkedIn URL"), "email": get("Work email"), "email_state": get("Email status"), "from_signal": "", "for_link": "", "why": "", "suppressed": 0}
    if p["email_state"] == "Invalid" or get("Email verification").startswith("Clay:"):
        p["email"], p["email_state"] = "", ""
    return p if any(people.rate(p, k, "", None) for k in score.CFG["kinds"]) else None


def people_rows(leads: list[dict], table: list[list]) -> list[dict]:
    """The leads, and the people named in the signal table with what the lead database knows about them. Each person belongs to one company."""
    known, named = collections.defaultdict(list), collections.defaultdict(list)
    for p in filter(None, map(lead, leads)):
        known[p["account_id"]].append(p)
    for s in map(signal, table):
        p = person_from_signal(s)
        if p and s["account_id"] and s["sure"] != "Weak match, check first":
            named[s["account_id"]].append({**p, "id": "S" + s["id"], "account_id": s["account_id"], "for_link": first_link(s["link"])})
    blank, out = dict.fromkeys(PERSON, ""), {}
    for a in known.keys() | named.keys():
        for p in known[a]:
            out[p["id"]] = p
        for p in named[a]:
            same = next((k for k in known[a] if (p["linkedin"] and slug(p["linkedin"]) == slug(k["linkedin"])) or key(p["first"] + p["last"]) == key(k["first"] + k["last"])), {})
            p = {**blank, **same, **{k: v for k, v in p.items() if v}, "suppressed": 0}
            if same:                                                      # the lead database knows if the address may be used
                p["email"], p["email_state"] = same["email"], same["email_state"]
            out[p["id"]] = {k: p[k] for k in PERSON}
    return list(out.values())


PERSON = ["id", "account_id", "first", "last", "title", "team", "level", "country", "linkedin", "email", "email_state", "from_signal", "for_link", "why", "suppressed"]


def block(line: dict, checked_at: str) -> dict | None:
    """What an earlier check in Pipedrive and lemlist said about one company. None when that check did not get so far."""
    state, why, until = line["state"], line.get("state_why", ""), ""
    if state == "Not now" and why != "Already a client.":
        return None
    if state in ("Ready", "One step missing", "Tender"):
        state = why = ""
    if state == "Wait":
        m = re.search(r"Free again on (\d+ \w+ \d{4})", why)
        until = dt.datetime.strptime(m[1], "%d %B %Y").date().isoformat() if m else "9999-12-31"
    return {"account_id": line["account_id"], "company": line["company"], "state": state, "why": why, "until": until, "checked_at": checked_at}
