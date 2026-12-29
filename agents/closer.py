"""Agent 3, the Closer. For every company with a signal it takes the strongest reason, picks the person, and writes one line into 'outreach'.
It sends nothing. A company that nobody checked in Pipedrive and lemlist is never 'Ready'. The work itself is in engine/company.py, so the Outreach page and the company pages always say the same."""
import collections
import datetime as dt

from engine import company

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


def decide(db, account: str, person: str, decision: str, note: str) -> bool:
    """Saves what someone chose on the website. False when the person on the line is not the one who was shown."""
    now = db.execute("select person from outreach where account_id = ?", (account,)).fetchone()
    if not now or now["person"] != person or decision not in ("approve", "later", "skip", "") or (decision == "approve" and not person):
        return False
    with db:
        db.execute("insert into decisions(account_id, person, decision, note) values (?,?,?,?) on conflict (account_id) do update set person = excluded.person, decision = excluded.decision, note = excluded.note, at = current_timestamp", (account, person, decision, note[:1000]))
    return True
