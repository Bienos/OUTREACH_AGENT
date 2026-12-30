"""Agent helper, the Finder. When nobody is known at a company, it looks for the people who fit the signal: first which company in lemlist's people database is ours, then who has one of the job titles that the signal and the buying committee need.
Rules only, no AI, no credits, and nothing is written to lemlist. Somebody counts only when their main job today is at exactly that company. When two companies could be meant, Pat decides. Settings are in config/finder.json.
The same search stands behind the button Find more people. Emails are not looked up here: they cost credits, so Pat decides that first."""
import collections
import datetime as dt
import json
import re

import requests

from engine import committee, company, score
from engine import people as rules
from engine.text import domain, key, names, plain, slug

from . import people_db, store

CFG = json.loads((store.ROOT / "config" / "finder.json").read_text())
MARK = company.FOUND
TROUBLE = (RuntimeError, ValueError, AttributeError, requests.RequestException)


def firm(c: dict) -> dict:
    """What Pat sees when he has to choose"""
    site = domain(c.get("company_website_url") or "") or domain(c.get("company_domain") or "")
    return {"id": str(c.get("company_id") or ""), "name": str(c.get("company_name") or "")[:200], "site": "" if site in CFG["short_links"] else site, "country": str(c.get("company_headquarters_country") or ""), "size": str(c.get("company_size") or ""), "linkedin": str(c.get("company_linkedin_url") or "")}


def which(account: dict, found: list[dict]) -> tuple[str, list[dict], str]:
    """-> (found | unsure | none, the companies, how we know). The website decides. The same name counts only in the same country and when no other website speaks against it."""
    ones = list({c["id"]: c for c in map(firm, found) if c["id"]}.values())
    site, home = domain(account["website"] or ""), account["country"] or ""
    ours = {k for n in [account["name"], *json.loads(account["aliases"] or "[]")] for k in names(n)}
    called = [c for c in ones if ours & set(names(c["name"]))]
    there = [c for c in ones if site and c["site"] == site]
    if len(there) > 1:                                                                   # a group and its daughters often share one website
        there = [c for c in there if c in called] or there
    if len(there) == 1:
        return "found", there, "The same website"
    if there:
        return "unsure", there, "More than one company there uses this website"
    here = [c for c in called if home and c["country"] == home]
    if len(here) == 1 and not (site and here[0]["site"]):
        return "found", here, "The same name and country"
    return ("unsure", called, "The name fits, but the country or the website does not say that it is this one") if called else ("none", [], "lemlist does not know this company by its website or name")


def link(db, api, account: dict) -> dict:
    """The company in lemlist that is ours. What Pat chose stays."""
    old = db.execute("select * from company_links where account_id = ?", (account["id"],)).fetchone()
    if old and (old["by_who"] == "Pat" or old["state"] == "found"):
        return dict(old)
    site, bare = domain(account["website"] or ""), re.sub(r"\s*\([^)]*\)", "", account["name"]).strip()
    found = api.ask("companies", {"currentCompany": list(dict.fromkeys(x for x in [account["name"], bare, *json.loads(account["aliases"] or "[]")] if x))[:8]}, people_db.FIRM, size=25)
    if site:
        found += api.ask("companies", {"currentCompanyWebsiteUrl": [p + site for p in ("https://www.", "http://www.", "https://", "http://", "www.", "")]}, people_db.FIRM, size=25)
    state, ones, how = which(account, found)
    row = {"account_id": account["id"], "state": state, "lemlist_id": ones[0]["id"] if state == "found" else "", "name": ones[0]["name"] if state == "found" else "", "how": how, "choices": json.dumps(ones[:6] if state == "unsure" else [], ensure_ascii=False), "by_who": "rules"}
    _link(db, row)
    return row


def _link(db, row: dict) -> None:
    f = list(row)
    with db:
        db.execute(f"insert into company_links({', '.join(f)}) values ({', '.join('?' * len(f))}) on conflict (account_id) do update set {', '.join(f'{x} = excluded.{x}' for x in f[1:])}, at = current_timestamp", tuple(row.values()))


def choose(db, account_id: str, lemlist_id: str) -> bool:
    """Pat says which company is ours, or '' for none of them."""
    old = db.execute("select * from company_links where account_id = ? and state = 'unsure'", (account_id,)).fetchone()
    one = next((c for c in json.loads(old["choices"]) if c["id"] == lemlist_id), None) if old else None
    if not old or (lemlist_id and not one):
        return False
    _link(db, {"account_id": account_id, "state": "found" if one else "none", "lemlist_id": lemlist_id, "name": one["name"] if one else "", "how": "Set by Pat", "choices": "[]", "by_who": "Pat"})
    return True


def titles(kind: str) -> list[str]:
    """The teams that count most for this signal come first. Then the titles that every buying committee needs."""
    points = rules.CFG["team_points"].get(kind, {})
    teams = sorted((t for t in points if t in CFG["titles"]), key=lambda t: -points[t])[:CFG["teams"]]
    return list(dict.fromkeys([x for t in teams for x in CFG["titles"][t]] + CFG["always"]))


def person(row: dict, lemlist_id: str) -> dict | None:
    """None when the main job of today is somewhere else, or when the profile gives no full name, title or address."""
    now = next((e for e in row.get("experiences") or [] if str(e.get("order_in_profile")) == "1" and not e.get("date_to") and str(e.get("company_id") or "") == lemlist_id and e.get("title")), None)
    full = re.sub(r"\(.*?\)|,.*$", "", row.get("full_name") or "").split()
    while len(full) > 2 and re.match(rules.CFG["credentials"], full[-1].strip("."), re.I):
        full.pop()
    address = row.get("lead_linkedin_url") or ""
    if not now or len(full) < 2 or not row.get("lead_id") or not re.match(r"https://([a-z]+\.)?linkedin\.com/in/[^/?#\s]+", address, re.I):
        return None
    title = people_db._text(now["title"], 200)
    return {"id": f"{MARK}{row['lead_id']}", "first": full[0][:80], "last": " ".join(full[1:])[:120], "title": title, "team": rules.team(title), "level": rules.level(title), "country": str(row.get("country") or "")[:80], "linkedin": address[:300], "since": people_db._text(now.get("date_from"), 30)}


def fits(p: dict, w: dict, kind: str, country: str) -> float | None:
    """How useful this person is here, by the same rules as for everybody else. None: neither for the signal nor for the committee."""
    a, best = w["account"], w["best"] or {}
    r = rules.rate(p, kind, country, a["people"]) if kind in rules.CFG["team_points"] else None
    if r:
        ok, extra = rules.fits_topic(p["title"], p["team"], a["sector"] or "", " ".join(best.get(x) or "" for x in ("short", "text", "offer")), kind)
        r = r if ok else None
    seats = committee.fits(p, a["sector"] or "")
    empty = {s["id"] for s in w["seats"] if not s["people"]}
    if not r and not seats:
        return None
    return (r["points"] + extra if r else 0) + (8 if set(seats) & empty else 3 if seats else 0)


def find(db, account_id: str, api, today: dt.date | None = None) -> dict:
    """One company. -> {state: found | unsure | none, added, known}"""
    today = today or dt.date.today()
    w = company._open(db, account_id, today)
    if not w:
        return {"state": "none", "added": 0}
    mine = link(db, api, w["account"])
    if mine["state"] != "found":
        return {"state": mine["state"], "added": 0}
    home = w["same"][0] if w["same"] else account_id                                     # the same company stands in the list twice: its people live at the entry that has them
    kind = w["kind"]
    country = (w["best"] or {}).get("country") or w["account"]["country"] or ""
    known = {people_db.same(company.profile(p)) for p in w["everyone"]} | {key(p["first"] + p["last"]) for p in w["everyone"]}
    no = {r[0] for r in db.execute("select value from blocks where kind = 'linkedin'")} | {r[0] for r in db.execute("select id from people where id like ?", (MARK + "%",))}
    good = {}
    for page in range(1, CFG["pages"] + 1):
        rows = api.ask("people", {"currentCompanyByIds": [mine["lemlist_id"]], "currentTitle": titles(kind)}, people_db.WHO + people_db.WORK, page=page)
        for row in rows:
            p = person(row, mine["lemlist_id"])
            if not p or p["id"] in no or people_db.called(row) & (known | no) or key(p["first"] + p["last"]) in known:
                continue
            points = fits(p, w, kind, country)
            if points is not None:
                good.setdefault(p["id"], (points, p, row))
        if len(rows) < 50 or len(good) >= CFG["keep"]:
            break
    best = sorted(good.values(), key=lambda x: (-x[0], x[1]["id"]))[:CFG["keep"]]
    with db:
        for _, p, _ in best:
            db.execute("insert or ignore into people(id, account_id, first, last, title, team, level, country, linkedin, since, search) values (?,?,?,?,?,?,?,?,?,?,?)", (p["id"], home, *(p[f] for f in ("first", "last", "title", "team", "level", "country", "linkedin", "since")), plain(f"{p['first']} {p['last']}")))
        db.execute("update company_links set people = people + ?, at = current_timestamp where account_id = ?", (len(best), account_id))
    for _, p, row in best:
        people_db.save_profile(db, slug(p["linkedin"]), row)
    for i in dict.fromkeys([home, account_id]) if best else ():
        company.refresh(db, i, today)
    return {"state": "found", "added": len(best)}


def todo(db, limit: int) -> list[str]:
    """Companies that wait for a person and for nothing before that, the highest score first. Nobody is searched twice in a row, and what Pat has to decide waits for Pat."""
    rows = db.execute(f"""select o.account_id, o.line from outreach o left join company_links c on c.account_id = o.account_id where o.state = 'One step missing' and o.person = ''
      and (c.account_id is null or (c.state <> 'unsure' and c.at < datetime('now', '-{int(CFG['again_days']) * 1440} minutes'))) order by o.score desc, o.account_id""")
    return [r[0] for r in rows if "Find the person" in json.loads(r[1])["steps"]][:limit]


def run(db, api=None, limit=None, today=None) -> dict:
    limit = CFG["per_run"] if limit is None else limit
    api = api or people_db.door()
    if limit < 1 or not api:
        return {"finder": "off" if api else "no key for lemlist"}
    ones = todo(db, limit)
    if not ones:
        return {"finder": "every company has somebody or was searched"}
    run_id, n = store.start(db, "finder"), collections.Counter()
    for a in ones:
        try:
            r = find(db, a, api, today)
        except TROUBLE as e:
            print("Finder  ", type(e).__name__, str(e)[:120], flush=True)
            n["lemlist did not answer"] += 1
            break                                                                        # the others keep their turn for the next run
        n["companies searched"] += 1
        n["people found"] += r["added"]
        n[{"found": "with somebody new" if r["added"] else "nobody fits", "unsure": "Pat has to say which company", "none": "not in lemlist"}[r["state"]]] += 1
    store.finish(db, run_id, dict(n))
    return dict(n)
