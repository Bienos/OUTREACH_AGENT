"""Who left the company, says their own profile. Nobody writes to them there any more. It does what the button Left the company does, and a person always wins: whom somebody put back stays.
Rules only, and only what the profile says: a job at this company with a last month, and no job there that goes on. Many companies stand on a profile under another name, so a job somewhere else alone says nothing.
The profiles are here already, the people search and the photos bring them for free (agents/profiles.py)."""
import collections
import datetime as dt
import json
import re

from engine.text import alike, slug

MONTHS = {m: n for n, m in enumerate("January February March April May June July August September October November December".split(), 1)}
ENDED = re.compile(r'"to": "[A-Z\d]')
BY, LEFT = "profile", "left"


def month(said: str) -> tuple[int, int] | None:
    """'October 2026' -> (2026, 10), '2020' -> (2020, 12), because only the end of that year is sure"""
    m = re.fullmatch(r"(?:([A-Z][a-z]+) )?((?:19|20)\d\d)", (said or "").strip())
    return (int(m[2]), MONTHS[m[1]] if m[1] else 12) if m and (not m[1] or m[1] in MONTHS) else None


def until(jobs: list[dict], firm: str, today: dt.date) -> str:
    """-> 'October 2026', the last month at this company. '' when they are there, or when the profile does not say"""
    here = [j for j in jobs if j.get("company") and alike(j["company"], firm)]
    ends = [(month(j.get("to")), j.get("to")) for j in here]
    if not ends or any(not at or at > (today.year, today.month) for at, _ in ends):
        return ""
    return max(ends)[1]


def run(db, today: dt.date | None = None) -> dict:
    today, n, gone = today or dt.date.today(), collections.Counter(), {}
    jobs = {r["slug"]: r["jobs"] for r in db.execute("select slug, jobs from profiles") if ENDED.search(r["jobs"] or "")}
    for p in db.execute("select p.id, p.account_id, p.linkedin, a.name from people p join accounts a on a.id = p.account_id where p.linkedin like '%/in/%'").fetchall():
        if (said := jobs.get(slug(p["linkedin"]))) and (end := until(json.loads(said), p["name"], today)):
            gone[p["account_id"], p["id"]] = end
    had = {(r["account_id"], r["person"]) for r in db.execute("select account_id, person from committee where chosen_by = ? and state = ?", (BY, LEFT))}
    mine = {(r["account_id"], r["person"]) for r in db.execute("select account_id, person from committee where chosen_by = 'Pat'")}
    with db:
        for a, i in had - set(gone):                                                       # the profile has a new job there
            db.execute("delete from committee where account_id = ? and person = ? and chosen_by = ?", (a, i, BY))
            n["back"] += 1
        for (a, i), end in gone.items():
            if (a, i) not in had | mine:
                n["left the company"] += db.execute("insert or ignore into committee(account_id, person, role, chosen_by, state, note) values (?,?,'',?,?,?)", (a, i, BY, LEFT, f"There until {end}, says the profile")).rowcount
    n["known"] = len(had & set(gone))
    return {k: v for k, v in n.items() if v} or {"leavers": "nobody new"}
