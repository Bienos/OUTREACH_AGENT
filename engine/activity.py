"""What the engine did, hour by hour, for the page Activity. Only counts of what is saved anyway, no names. The hours are UTC: the browser puts them into the days of the reader."""
import collections
import datetime as dt
import json
import pathlib

from . import limits

ROOT = pathlib.Path(__file__).parent.parent
CFG = json.loads((ROOT / "config" / "activity.json").read_text())
FIND = json.loads((ROOT / "config" / "find_people.json").read_text())
WHAT = ("places", "web", "people_searches", "reasons", "unknown", "known", "people")          # the order of the numbers in each hour


def by_hour(db, today: dt.date) -> dict:
    """places: sources read. web, people_searches: questions to the web and to the people database. reasons: signals the engine saved.
    unknown, known: companies that got their first reason in this hour, found by the Searcher or already in the lead database. people: found by the engine, not brought in with a file."""
    since, hours = (today - dt.timedelta(days=CFG["days"])).isoformat(), collections.defaultdict(collections.Counter)      # one day more than the page shows, because a day begins earlier or later where the reader is

    def add(at, what: str, n: int) -> None:
        if n:
            hours[str(at)[:13].replace("T", " ")][what] += n

    for r in db.execute(f"select agent, started, numbers from runs where agent in ({', '.join('?' * (len(CFG['web']) + 1))}) and started >= ?", ("searcher", *CFG["web"], since)):
        n = json.loads(r["numbers"] or "{}")
        add(r["started"], *(("places", n.get("sources read", 0)) if r["agent"] == "searcher" else ("web", n.get("searches", 0))))
    for r in db.execute("select at, numbers from lookups where at >= ?", (since,)):
        add(r["at"], "people_searches", json.loads(r["numbers"] or "{}").get("searches", 0))
    for r in db.execute("select saved_at from signals where source_id is not null and saved_at >= ?", (since,)):
        add(r["saved_at"], "reasons", 1)
    # a company that had a signal from the sheet was there before, so it is not added
    for r in db.execute("""select a.origin, f.first_at from (select account_id, min(saved_at) as first_at from signals group by account_id having sum(case when source_id is null then 1 else 0 end) = 0) f
                           join accounts a on a.id = f.account_id where f.first_at >= ?""", (since,)):
        add(r["first_at"], "unknown" if r["origin"] == "found by the Searcher" else "known", 1)
    for r in db.execute("select at from found_people where at >= ?", (since,)):
        add(r["at"], "people", 1)
    first = db.execute("select min(started) from runs").fetchone()[0]
    return {"what": list(WHAT), "hours": {h: [n[w] for w in WHAT] for h, n in sorted(hours.items())}, "first": str(first or "")[:19], "days": CFG["days"], "by_itself": bool(FIND["on"] and limits.most(FIND["auto"]["per_run"]) >= 1)}
