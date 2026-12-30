"""Agent helper, the Approver. It presses Approve where Pat would only say yes: people at companies that are Ready, and texts in which no check found anything.
It never overrules what a person chose, and it sends nothing. Its texts stop at the last step before lemlist until somebody presses Add to lemlist. An email goes out only after Pat starts the campaign in lemlist."""
import datetime as dt
import json

from . import closer, desk, lemlist, store

CFG = json.loads((store.ROOT / "config" / "approve.json").read_text())
MARK = "Approved by the engine"


def people(db, today: dt.date | None = None) -> dict:
    """Best score first, and not more in a week than can be written to."""
    if not CFG["people"]:
        return {"people": "off"}
    today = today or dt.date.today()
    done = db.execute("select count(*) from decisions where decision = 'approve' and note = ? and at >= ?", (MARK, (today - dt.timedelta(days=6)).isoformat())).fetchone()[0]
    open_ = db.execute("""select o.account_id, o.person from outreach o left join decisions d on d.account_id = o.account_id
      where o.state = 'Ready' and o.person <> '' and (d.account_id is null or (d.note = ? and d.decision = 'approve' and d.person <> o.person)) order by o.score desc, o.account_id""", (MARK,)).fetchall()
    n = sum(closer.decide(db, r["account_id"], r["person"], "approve", MARK) for r in open_[:max(0, CFG["people_per_week"] - done)])
    return {"people": n, "wait for next week": len(open_) - n}


def texts(db, today: dt.date | None = None) -> dict:
    """Only texts as they were written. What Pat changed, or took back, waits for Pat."""
    if not CFG["texts"]:
        return {"texts": "off"}
    today, n = today or dt.date.today(), {"texts": 0, "for Pat to read": 0}
    for m in db.execute("select id, made_at, state, problems, note from messages where state in ('draft', 'needs pat') and fields = first order by id").fetchall():
        good = m["state"] == "draft" and not json.loads(m["problems"]) and not m["note"]
        good = good and not desk.approve(db, {"id": str(m["id"]), "made_at": str(m["made_at"]), "state": m["state"]}, today)
        if good and lemlist.CFG["wait_for_click"]:
            with db:
                db.execute("update messages set note = ? where id = ? and state = 'approved' and route = 'email'", (desk.WAITS, m["id"]))
        n["texts" if good else "for Pat to read"] += 1
    return n
