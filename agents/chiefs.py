"""A new head of technology is one of the best reasons to write, and the same person is the one to write to. Most of these changes stand in no paper, but on the profile of the person, and we have those profiles.
It works like the Searcher: rules only, no AI, and it only finds. It puts a line into 'finds', and the Matcher decides which company it is. Each change is told once.
Used: the job title, the company and the month of the start. What somebody writes about themselves is not read (agents/profiles.py). Who asked to be left alone is not looked at."""
import collections
import datetime as dt
import json
import re

from engine.text import alike, slug

from . import store

CFG = json.loads((store.ROOT / "config" / "chiefs.json").read_text())
SIGNALS = [(name, re.compile(rf"{CFG['first']}(?:{rx}){CFG['after']}", re.I)) for name, rx in CFG["signals"]]
NOT = re.compile(CFG["not"], re.I)
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def signal(title: str, firm: str, people: int | None = None) -> str:
    """'Group CIO at Farrow' -> 'New technology chief', 'Head of Digital Marketing' -> ''"""
    t = re.sub(r"\s+", " ", title or "").strip()
    if NOT.search(t):
        return ""
    t = re.sub(rf"\s*(?:\bat\b|@|,|\||-|–|\bbei\b|\bhos\b|\bpå\b)\s*{re.escape(firm)}\b.*$", "", t, flags=re.I).strip() if firm else t
    name = next((name for name, rx in SIGNALS if rx.fullmatch(t)), "")
    return "" if name in CFG["small"] and (people or 0) >= CFG["big"] else name


def window(today: dt.date) -> dict[str, dt.date]:
    """{'October 2026': its first day}: this month and some before it, as a profile writes them"""
    out, y, m = {}, today.year, today.month
    for _ in range(CFG["months"] + 1):
        out[f"{MONTHS[m - 1]} {y}"] = dt.date(y, m, 1)
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out


def now_at(jobs: list[dict], firm: str) -> tuple[dict | None, list[dict]]:
    """-> (the job that somebody has now at this company, the other jobs there). The names have to agree: an advisor of ten companies has ten jobs."""
    here = [j for j in jobs if j.get("company") and alike(j["company"], firm)]
    mine = next((j for j in here if not j.get("to")), None)
    return mine, [j for j in here if j is not mine]


def changes(db, today: dt.date) -> list[dict]:
    """Everyone who started as a head of technology in the last months, at the company where we have them or at another one."""
    months, rows, out = window(today), {}, {}
    like = " or ".join("f.jobs like ?" for _ in months)
    fresh = {r["slug"]: json.loads(r["jobs"] or "[]") for r in db.execute(f"select slug, jobs from profiles f where {like}", tuple(f'%"from": "{m}"%' for m in months))}
    for r in db.execute("select p.id, p.account_id, p.first, p.last, p.title, p.linkedin, p.since, a.name, a.country, a.people from people p join accounts a on a.id = p.account_id where p.linkedin like '%/in/%' and coalesce(p.may_write, '') <> 'no' order by p.id"):
        rows.setdefault(slug(r["linkedin"]), []).append(r)
    for who, mine in rows.items():
        for r in mine:
            job, before = now_at(fresh[who], r["name"]) if who in fresh else ({"title": r["title"], "company": r["name"], "from": r["since"]} if r["since"] in months else None, [])
            if not job or job["from"] not in months or not r["last"]:
                continue
            what = signal(job["title"], job["company"], r["people"])
            if not what or any(signal(j["title"], j["company"]) for j in before):          # another name for the same chair, or a bigger one: that person was there before
                continue
            out.setdefault((r["account_id"], who), {"item": f"{who}:{job['from']}:{r['account_id']}", "signal": what, "company": r["name"], "country": r["country"] or "", "day": months[job["from"]], "link": r["linkedin"],
                                                    "title": f"{r['first']} {r['last']} is {job['title']} at {r['name']} since {job['from']}", "words": f"{job['title']}, {job['company']}, {job['from']}"})
        if any(now_at(fresh.get(who, []), x["name"])[0] for x in mine):                    # still here, so a job somewhere else is one more on the side
            continue
        for j in fresh.get(who, ()):                                                       # somebody we knew at one company is the new chief of another one. Only the Matcher can say if we know that one
            r, what = mine[0], "" if j.get("to") or j["from"] not in months or not j.get("company") or any(alike(j["company"], x["name"]) for x in mine) else signal(j["title"], j["company"])
            if what and r["last"]:
                out.setdefault((j["company"], who), {"item": f"{who}:{j['from']}:{j['company']}"[:300], "signal": what, "company": j["company"], "country": "", "day": months[j["from"]], "link": r["linkedin"],
                                                     "title": f"{r['first']} {r['last']} is {j['title']} at {j['company']} since {j['from']}", "words": f"{j['title']}, {j['company']}, {j['from']}"})
    return list(out.values())


def run(db, today: dt.date | None = None) -> dict:
    if not CFG["on"]:
        return {"chiefs": "off"}
    n, s = collections.Counter(), CFG["source"]
    found = changes(db, today or dt.date.today())
    with db:
        db.execute("insert or ignore into sources(id, name, reader, address, kind, every_hours, active, last_state) values (?,?,'chiefs','',?,1,0,'read')", (s["id"], s["name"], s["kind"]))
        for x in found:
            new = db.execute("insert or ignore into finds(source_id, item, title, link, published, company, company_country, signal, proof) values (?,?,?,?,?,?,?,?,?)", (s["id"], x["item"], x["title"][:400], x["link"], x["day"].isoformat(), x["company"], x["country"], x["signal"], x["words"][:600])).rowcount
            n["new" if new > 0 else "known"] += 1
            n[x["signal"]] += new > 0
        if n["new"]:
            db.execute("update sources set last_at = ?, read_count = read_count + ?, find_count = find_count + ? where id = ?", (dt.datetime.now().isoformat(timespec="seconds"), n["new"], n["new"], s["id"]))
    return {k: v for k, v in n.items() if v} or {"chiefs": "nothing new"}
