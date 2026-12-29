"""One-time import: your lead database, signal sheet and block lists -> accounts, people, signals, blocks. Reads local copies, writes nothing back."""
import collections
import datetime as dt

from . import enrich
from .match import Accounts, match
from .text import day, domain, key, number, slug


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
