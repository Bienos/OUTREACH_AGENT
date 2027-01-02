"""The weekly test of the search. Somebody else found events: a person who filled the sheet, or a list from outside. How many of them did the engine find by itself, and why not the others?
It only reads and counts. The numbers stay in the table 'runs' under 'recall', with the number of the company and not its name. Rules only, no AI.
python3 run.py recall                  the signals that came from the sheet
python3 run.py recall data/events.csv  a list of your own with the columns company, signal, date, link. It stays in data/ and never goes into Git"""
import collections
import csv
import datetime as dt
import json
import re
import zlib

from engine import outreach, score
from engine.match import Accounts, match
from engine.text import day

from . import store

CFG = json.loads((store.ROOT / "config" / "recall.json").read_text())
CLOSED = re.compile(CFG["closed"], re.I)
LOOKED_FOR = ({r["signal"] for r in json.loads((store.ROOT / "config" / "look_for.json").read_text())["news"]} | set(json.loads((store.ROOT / "config" / "sorter.json").read_text())["signals"]) | set(CFG["looked_for"])) - outreach.TENDERS
RULES = zlib.crc32(json.dumps([CFG, sorted(LOOKED_FOR)], sort_keys=True).encode())          # with other rules the numbers can't be compared, so the test runs again at once


def same_page(link: str) -> str:
    return re.sub(r"^https?://(?:www\.)?|[?#].*$", "", link or "").rstrip("/").lower()


def due(db, now: dt.datetime) -> bool:
    r = db.execute("select started, numbers from runs where agent = 'recall' order by id desc limit 1").fetchone()
    last = r["started"] if r and json.loads(r["numbers"] or "{}").get("rules") == RULES else ""
    return not last or now - dt.datetime.fromisoformat(str(last)[:19].replace("T", " ")) >= dt.timedelta(days=CFG["every_days"], hours=-1)


def from_sheet(db, today: dt.date) -> list[dict]:
    """What a person wrote into the sheet about companies in our markets"""
    rows = db.execute(f"""select s.id, s.account_id, s.signal, s.published as date, s.link from signals s join lines l on l.account_id = s.account_id left join signal_reviews r on r.signal_id = s.id
      where s.find_id is null and s.source_id is null and s.published >= ? and s.published <= ? and l.fits in ({','.join('?' * len(CFG['fits']))}) and coalesce(r.answer, 'right') = 'right'""",
                      ((today - dt.timedelta(days=CFG["days"])).isoformat(), today.isoformat(), *CFG["fits"])).fetchall()
    return [dict(r) for r in rows]


def from_file(db, path: str) -> list[dict]:
    """A list from outside. A company that we don't know stays in the list, because that is a miss too."""
    known, out = Accounts([dict(id=r["id"], name=r["name"], country=r["country"], sector=r["sector"], people=r["people"], website=r["website"], aliases=json.loads(r["aliases"] or "[]")) for r in db.execute("select * from accounts")]), []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
            if r.get("company"):
                a = match({"company": r["company"], "country": r.get("country", ""), "link": ""}, known)["account"]
                out.append({"id": None, "account_id": a["id"] if a else "", "signal": r.get("signal", ""), "date": r.get("date", ""), "link": r.get("link", "")})
    return out


def count(db, events: list[dict]) -> dict:
    """-> the numbers. Found: a signal of the engine at the same company about the same matter at about the same time, a second proof that the engine brought, or the same page."""
    of = lambda signal: score.kind({"short": signal})[0]
    ours = collections.defaultdict(list)
    for r in db.execute("select account_id, signal, published from signals where find_id is not null"):
        ours[r["account_id"]].append((of(r["signal"]), day(r["published"] or "")))
    proved = {r[0] for r in db.execute("select p.signal_id from proofs p where p.source_id is not null")}
    pages = {same_page(r[0]) for r in db.execute("select link from finds where state in ('matched', 'new company') and link <> ''")} - {""}
    read = {r[0] for r in db.execute("select distinct account_id from sources where account_id is not null and active = 1 and read_count > 0")}
    n, by, missed = collections.Counter(), collections.defaultdict(collections.Counter), []
    for e in events:
        if e["signal"] and e["signal"] not in LOOKED_FOR:
            continue
        at, k = day(e["date"] or ""), of(e["signal"]) if e["signal"] else ""
        found = e["id"] in proved or same_page(e["link"]) in pages or any((not k or k == x) and (not at or not d or abs((at - d).days) <= CFG["apart"]) for x, d in ours[e["account_id"]])
        closed = bool(CLOSED.search(e["link"] or ""))
        n["events"] += 1
        n["found"] += found
        n["on pages we may open"] += not closed
        n["found there"] += found and not closed
        by[k or "any"]["events"] += 1
        by[k or "any"]["found"] += found
        if not found:
            n["missed, company not known" if not e["account_id"] else "missed, nothing of the company is read" if e["account_id"] not in read else "missed, although we read its pages"] += 1
            if not closed and len(missed) < CFG["examples"]:
                missed.append([e["account_id"], e["signal"], e["date"], e["link"][:200]])
    share = lambda a, b: round(n[a] / n[b], 3) if n[b] else None
    return {**n, "rules": RULES, "share": share("found", "events"), "share there": share("found there", "on pages we may open"), "by kind": {k: dict(v) for k, v in sorted(by.items())}, "missed": missed}


def say(r: dict) -> str:
    """One line for the log, without the name of a company"""
    if r.get("events", 0) < CFG["fewest"]:
        return f"only {r.get('events', 0)} events from others in the last {CFG['days']} days, too few to say anything. Bring a list: python3 run.py recall data/events.csv"
    why = ", ".join(f"{v} {k}" for k, v in r.items() if k.startswith("missed, "))
    there = f"{r.get('found there', 0)} of {r['on pages we may open']} on pages that we may open ({r['share there']:.0%}, the goal is {CFG['goal']:.0%}), " if r.get("on pages we may open") else ""
    return f"{there}{r.get('found', 0)} of {r['events']} in all ({r['share']:.0%}). {why}"


def run(db, path: str = "", force: bool = False, now: dt.datetime | None = None) -> str | None:
    now = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    if path:                                                                                   # a list of somebody is only shown, so it does not mix with the weekly numbers
        return say(count(db, from_file(db, path)))
    if not force and not due(db, now):
        return None
    run_id = store.start(db, "recall")
    r = {}
    try:
        r = count(db, from_sheet(db, now.date()))
        return say(r)
    finally:
        store.finish(db, run_id, r)
