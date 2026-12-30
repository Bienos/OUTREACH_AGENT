"""Agent helper, the letters. It reads back from lemlist what our messages said and how many touches each campaign has, for Contact so far on the company pages. The Guard knows only who got a message and when.
It only reads, uses no AI and marks nothing as read. The hourly run works through everybody, companies with a signal first. When somebody opens a company, its own texts are read at once ('now')."""
import collections
import datetime as dt
import json
import time

import requests

from . import finder, lemlist, store

CFG = json.loads((store.ROOT / "config" / "letters.json").read_text())
ERRORS = (RuntimeError, AttributeError, KeyError, TypeError, requests.RequestException)


def steps(x) -> list[dict] | None:
    """The steps of a campaign in their order. None when it has branches: then nobody can say how many touches one person gets."""
    found = []

    def look(v):
        if isinstance(v, dict) and isinstance(v.get("steps"), list):
            found.append(v["steps"])
        elif isinstance(v, (dict, list)):
            for y in v.values() if isinstance(v, dict) else v:
                look(y)
    look(x)
    full = [s for s in found if s]
    return full[0] if len(full) == 1 else None if full else []


def plans(db, api, campaigns: list[str]) -> int:
    """How many touches each campaign has, and which step is which."""
    fresh = {r[0] for r in db.execute(f"select campaign_id from plans where at > datetime('now', '-{int(CFG['plan_hours']) * 60} minutes')")}
    n = 0
    for c in campaigns:
        if not c or c in fresh:
            continue
        try:
            all_ = steps(api.get(f"campaigns/{c}/sequences"))
        except ERRORS:                                                                  # a campaign that is gone. What we knew about it stays
            continue
        ids = [s.get("_id") or s.get("id") or "" for s in all_ or [] if s.get("type") in CFG["touches"]]
        with db:
            db.execute("insert into plans(campaign_id, steps) values (?,?) on conflict (campaign_id) do update set steps = excluded.steps, at = current_timestamp", (c, json.dumps(ids)))
        n += 1
    return n


def read(db, api, contacts: list[str], until: float) -> collections.Counter:
    """The texts of these people. What lemlist does not have any more is kept as empty, so that nobody asks again."""
    n, lost = collections.Counter(), 0
    for contact in contacts:
        if time.monotonic() > until or lost >= 5:
            n["left for the next run"] += 1
            continue
        try:
            ours = {m["id"]: m["text"] for m in lemlist.conversation(api, contact) if m["side"] == "us"}
            lost = 0
        except ERRORS:
            n["not read"] += 1
            lost += 1
            continue
        want = [r[0] for r in db.execute("select id from touches where contact_id = ?", (contact,))]
        with db:
            db.executemany("insert into letters(id, text) values (?,?) on conflict (id) do nothing", [(i, ours.get(i, "")) for i in want])
        n["people"] += 1
        n["texts"] += sum(bool(ours.get(i)) for i in want)
    return n


def missing(db, account_ids: list[str] | None = None) -> list[str]:
    """People with a message whose text we don't have: companies with a signal first, then the newest."""
    where = f" and w.account_id in ({', '.join('?' * len(account_ids))})" if account_ids else ""
    rows = db.execute(f"""select t.contact_id, max(case when s.account_id is null then 0 else 1 end) as known, max(w.date) as newest from touches t join wrote w on w.id = t.id
        left join letters l on l.id = t.id left join (select distinct account_id from signals) s on s.account_id = w.account_id
        where l.id is null and t.contact_id <> ''{where} group by t.contact_id order by known desc, newest desc, t.contact_id""", account_ids or ())
    return [r[0] for r in rows]


def campaigns(db, account_ids: list[str] | None = None) -> list[str]:
    where = f" where w.account_id in ({', '.join('?' * len(account_ids))})" if account_ids else ""
    return [r[0] for r in db.execute(f"select distinct t.campaign_id from touches t join wrote w on w.id = t.id{where} order by 1", account_ids or ())]


def due(db, account_ids: list[str]) -> bool:
    """Is there something to read for the company that somebody looks at?"""
    known = {r[0] for r in db.execute("select campaign_id from plans")}
    return bool(missing(db, account_ids)) or any(c and c not in known for c in campaigns(db, account_ids))


def now(db, account_ids: list[str], api=None) -> int:
    """One company, when somebody opens its page. It writes nothing into 'runs', because it works in the website."""
    api = api or finder.door()
    if not api:
        return 0
    plans(db, api, campaigns(db, account_ids))
    return read(db, api, missing(db, account_ids)[:CFG["per_page"]], time.monotonic() + 40)["texts"]


def run(db, api=None) -> dict:
    api = api or finder.door()
    if not api:
        return {"letters": "no key for lemlist"}
    todo, all_ = missing(db), campaigns(db)
    run_id = store.start(db, "letters")
    n = {"campaigns read": plans(db, api, all_), **read(db, api, todo[:CFG["per_run"]], time.monotonic() + CFG["seconds"])}
    n["still waiting"] = len(missing(db))
    store.finish(db, run_id, n)
    return n
