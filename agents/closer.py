"""Agent 3, the Closer. For every company with a signal it takes the strongest reason, picks the person, and writes one line into 'outreach'.
It sends nothing. A company that nobody checked in Pipedrive and lemlist is never 'Ready'. The work itself is in engine/company.py, so the Outreach page and the company pages always say the same."""
import collections
import datetime as dt
import json
import re

from engine import company, message

from . import store


def run(db, today=None) -> dict:
    run_id = store.start(db, "closer")
    changed = company.refresh(db, today=today or dt.date.today())
    n = collections.Counter()
    for r in db.execute("select state, person from outreach"):
        n["lines"] += 1
        n[r["state"]] += 1
        n["with a person"] += bool(r["person"])
    out = {**n, "changed": changed}
    store.finish(db, run_id, out)
    return out


def missing(db) -> dict:
    """What the companies with one step missing wait for. Only counts."""
    return dict(collections.Counter(re.sub(r"^(Fill in|Find someone in).*", r"\1", json.loads(r[0])["state_why"]) for r in db.execute("select line from outreach where state = 'One step missing'")).most_common())


def set_way(db, account: str, person: str, way: str) -> str:
    """Email, LinkedIn or both for one person. Texts that are there already follow, and they have to be approved again. -> what went wrong or ''"""
    now = db.execute("select person, line from outreach where account_id = ?", (account,)).fetchone()
    line = json.loads(now["line"]) if now and now["person"] == person else {}
    if not line.get("person") or way not in message.ways(line["person"], line["country"]):
        return "This way is not possible for this person."
    if db.execute("select 1 from messages where account_id = ? and person = ? and state in ('sending', 'in lemlist', 'by hand')", (account, person)).fetchone():
        return "Too late, this person is already being written to."
    with db:
        db.execute("insert into ways(account_id, person, way) values (?,?,?) on conflict (account_id) do update set person = excluded.person, way = excluded.way, at = current_timestamp", (account, person, way))
        for m in db.execute("select * from messages where account_id = ? and person = ? and state in ('draft', 'needs pat', 'approved')", (account, person)).fetchall():
            c, fields = json.loads(m["given"]), json.loads(m["fields"])
            if message.way_of(c) == way:
                continue
            c["way"] = way
            if way != "linkedin" and c["route"] != "email" or any(not fields.get(f) for f in message.needed(c)):
                state, problems = "again", []                                          # a text is missing, so the Writer makes the set again
            else:
                r = message.check(fields, c)
                problems = r["stop"] + r["look"] + [p for p in json.loads(m["problems"]) if p.startswith(message.KEPT)]
                state = "needs pat" if problems else "draft"
            db.execute("update messages set given = ?, route = ?, linkedin = ?, state = ?, problems = ?, approved_at = '', note = '', tries = 0 where id = ?", (json.dumps(c, ensure_ascii=False), *message.columns(way), state, json.dumps(problems, ensure_ascii=False), m["id"]))
    return ""


def decide(db, account: str, person: str, decision: str, note: str, way: str = "") -> bool:
    """Saves what someone chose on the website. False when the person on the line is not the one who was shown."""
    now = db.execute("select person from outreach where account_id = ?", (account,)).fetchone()
    if not now or now["person"] != person or decision not in ("approve", "later", "skip", "") or (decision == "approve" and not person):
        return False
    if way and way != message.way_now(db, account, person) and set_way(db, account, person, way):
        return False
    with db:
        db.execute("insert into decisions(account_id, person, decision, note) values (?,?,?,?) on conflict (account_id) do update set person = excluded.person, decision = excluded.decision, note = excluded.note, at = current_timestamp", (account, person, decision, note[:1000]))
    return True
