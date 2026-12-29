"""Agent 3, the Closer. For every company with a signal it takes the strongest reason, picks the person, and writes one line into 'outreach'.
It sends nothing. A company that nobody checked in Pipedrive and lemlist is never 'Ready'."""
import collections
import datetime as dt
import json

from engine import outreach, score
from engine.dashboard import trust
from engine.text import first_link, key

from . import store

FREE = {"open_deal": set(), "client": set(), "in_talks": set(), "colleague": {}, "suppressed": set(), "contacted": {}, "person_contacted": {}, "queued": {}}      # these come from the table 'blocks'
NOT_CHECKED = "Check Pipedrive and lemlist: client, open deal or already written to"


def reason(r) -> dict:
    """A saved signal in the words of engine/outreach.py. What is not proven stays open as a step."""
    sure = trust(r["source_id"] is not None, r["sure"], r["checked"] or "waiting")
    link = first_link(r["link"])
    return {"id": link or f"#{r['id']}", "row": r["id"], "short": r["signal"], "date": r["published"] or "", "text": r["title"], "link": link, "proof": "Page opened" if sure == "ok" else "Not opened yet",
            "use": "Check the company first" if sure == "read" else ""}


def apart(line: dict, block, today: dt.date) -> dict:
    """Clients, open deals, campaigns and earlier emails come before everything else."""
    if line["state"] == "Not now":
        return line
    known = block and key(block["company"]) == key(line["company"])
    if known and block["state"] and (not block["until"] or block["until"] > today.isoformat()):
        return {**line, "state": block["state"], "state_why": block["why"]}
    fresh = known and (today - score.day(block["checked_at"])).days <= score.CFG["blocks_valid_days"]
    if not fresh:
        line = {**line, "steps": [NOT_CHECKED] + line["steps"]}
        if line["state"] in ("Ready", "One step missing"):
            line.update(state="One step missing", state_why=NOT_CHECKED + ".")
    return line


def run(db, today=None) -> dict:
    today, n = today or dt.date.today(), collections.Counter()
    run_id = store.start(db, "closer")
    signals, people = collections.defaultdict(list), collections.defaultdict(list)
    for r in db.execute("select s.id, s.account_id, s.signal, s.title, s.link, s.published, s.source_id, s.sure, c.state as checked from signals s left join checks c on c.signal_id = s.id"):
        if (r["published"] or "") <= today.isoformat():
            signals[r["account_id"]].append(reason(r))
    for r in db.execute("select * from people where suppressed = 0 and account_id in (select account_id from signals)"):
        people[r["account_id"]].append({**dict(r), "for": r["for_link"] or "-"})
    blocks, rows = {r["account_id"]: r for r in db.execute("select * from blocks")}, []
    for a in db.execute("select id, name, country, sector, people, website from accounts").fetchall():
        line = outreach.build(dict(a), signals[a["id"]], people[a["id"]], FREE, today) if a["id"] in signals else None
        if line:
            line = apart(line, blocks.get(a["id"]), today)
            line["signal_id"] = next(s["row"] for s in signals[a["id"]] if s["id"] == line["signal_id"])
            rows.append((a["id"], line["state"], line["score"], (line["person"] or {}).get("contact_id", ""), json.dumps(line, ensure_ascii=False)))
            n[line["state"]] += 1
            n["with a person"] += bool(line["person"])
    with db:                                                                                  # all or nothing: the website never sees half a list
        db.execute("delete from outreach")
        db.executemany("insert into outreach(account_id, state, score, person, line) values (?,?,?,?,?)", rows)
    out = {"lines": len(rows), **n}
    store.finish(db, run_id, out)
    return out


def decide(db, account: str, person: str, decision: str, note: str) -> bool:
    """Saves what someone chose on the website. False when the person on the line is not the one who was shown."""
    now = db.execute("select person from outreach where account_id = ?", (account,)).fetchone()
    if not now or now["person"] != person or decision not in ("approve", "later", "skip", "") or (decision == "approve" and not person):
        return False
    with db:
        db.execute("insert into decisions(account_id, person, decision, note) values (?,?,?,?) on conflict (account_id) do update set person = excluded.person, decision = excluded.decision, note = excluded.note, at = current_timestamp", (account, person, decision, note[:1000]))
    return True
