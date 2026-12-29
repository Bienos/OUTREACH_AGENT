"""The trial of the job site reader (agents/careers.py): a few companies, one week, in its own file. It never opens the real database, the sheet or lemlist.
python3 -m agents.trial data/trial_companies.csv     columns: name, country, sector, people, jobs (the address of the job site)
A site that said no today is not asked again on the same day.
Run it once a day. The report counts what each day added."""
import collections
import concurrent.futures as cf
import csv
import datetime as dt
import json
import pathlib
import sqlite3
import sys

from . import careers, searcher
from .readers import Refused, Web

TABLES = """
create table if not exists adverts (company text not null, item text not null, data text not null, first_day text not null, last_day text not null, primary key (company, item));
create table if not exists visits (company text not null, day text not null, state text not null, numbers text not null default '{}', primary key (company, day));
create table if not exists signals (company text not null, signal text not null, title text not null, body text not null, proof text not null, link text not null, published text not null, first_day text not null, last_day text not null, primary key (company, signal));
"""


def connect(where: str):
    db = sqlite3.connect(where)
    db.row_factory = sqlite3.Row
    db.executescript(TABLES)
    return db


def visit(web, c: dict, have: dict) -> tuple[str, list[dict], dict]:
    try:
        got, how = careers.read(web, c["jobs"], searcher.is_tech, lambda text: bool(searcher.J["place"].search(text)), have)
        return "read" if got else "no adverts for us", got, how
    except Refused as e:
        return f"said no: {e}", [], {}
    except Exception as e:
        return f"failed: {type(e).__name__} {str(e)[:80]}", [], {}


def run(db, companies: list[dict], today: dt.date, web=None, workers=12) -> dict:
    web, day, n = web or Web(), today.isoformat(), collections.Counter()
    have = collections.defaultdict(dict)
    for r in db.execute("select company, item, data from adverts"):
        have[r["company"]][r["item"]] = json.loads(r["data"])
    no = {r[0] for r in db.execute("select company from visits where day = ? and state like 'said no%'", (day,))}
    with cf.ThreadPoolExecutor(workers) as ex:
        work = {ex.submit(visit, web, c, have[c["name"]]): c for c in companies if c["jobs"] and c["name"] not in no}
        for f in cf.as_completed(work):
            c, (state, got, how) = work[f]["name"], f.result()
            n[state.split(":")[0]] += 1
            n["pages opened"] += how.get("opened", 0)
            with db:
                db.execute("insert or replace into visits values (?,?,?,?)", (c, day, state, json.dumps(how)))
                for i in got:
                    n["new adverts"] += i["item"] not in have[c]
                    db.execute("insert into adverts values (?,?,?,?,?) on conflict(company, item) do update set data = excluded.data, last_day = excluded.last_day", (c, i["item"], json.dumps(i), day, day))
                for s in searcher.jobs(got, today):
                    old = db.execute("select 1 from signals where company = ? and signal = ?", (c, s["signal"])).fetchone()
                    n["signals seen again" if old else "new signals"] += 1
                    db.execute("insert into signals values (?,?,?,?,?,?,?,?,?) on conflict(company, signal) do update set last_day = excluded.last_day", (c, s["signal"], s["title"], s["body"], s["proof"], s["link"], s["published"] or "", day, day))
    n["said no earlier today"] = len(no)
    n["no job site known"] = sum(not c["jobs"] for c in companies)
    return dict(n)


if __name__ == "__main__":
    file = pathlib.Path(sys.argv[1])
    with file.open(newline="", encoding="utf8") as f:
        rows = list(csv.DictReader(f))
    print(run(connect(str(file.with_name("trial.db"))), rows, dt.date.today()))
