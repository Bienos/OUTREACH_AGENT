"""Agent helper, the Approver. It presses Approve where Pat would only say yes: people at companies that are Ready, and texts in which no check found something serious (hold in config/approve.json).
It never overrules what a person chose, and it sends nothing. Its texts stop at the last step before lemlist until somebody presses Add to lemlist."""
import collections
import datetime as dt
import json

from engine import limits, message

from . import closer, desk, finder, lemlist, store, writer

CFG = json.loads((store.ROOT / "config" / "approve.json").read_text())
MARK = "Approved by the engine"


def people(db, today: dt.date | None = None) -> dict:
    """Best score first, and not more than can be written to. What counts is who was really written to, not how many were approved."""
    if not CFG["people"]:
        return {"people": "off"}
    today = today or dt.date.today()
    way = lambda r: message.route(json.loads(r["line"]).get("person") or {}, "") or "linkedin"
    since, n = (today - dt.timedelta(days=6)).isoformat(), {"email": 0, "linkedin": 0}
    # who holds a place: whoever waits for their message, however long ago they were approved, and whoever got one in the last seven days. Texts that waited too long hold none
    done = collections.Counter(way(r) for r in db.execute("""select o.line from decisions d join outreach o on o.account_id = d.account_id and o.person = d.person where d.decision = 'approve' and d.note = ? and o.state = 'Ready'
      and not exists (select 1 from messages m where m.account_id = d.account_id and m.person = d.person and (m.sent_at <> '' or (m.state = 'old' and m.note = ?)))""", (MARK, writer.TOO_LONG)))
    done.update(r[0] or "linkedin" for r in db.execute("select route from messages where sent_at >= ?", (since,)))
    later = 0
    wait = "" if finder.CFG["auto"]["approve_by_itself"] else " and not (o.person like 'found:%' and exists (select 1 from lookups l where l.account_id = o.account_id and l.numbers like '%\"auto\": 1%'))"      # whom the engine found without a click waits for Pat
    for r in db.execute(f"""select o.account_id, o.person, o.line from outreach o left join decisions d on d.account_id = o.account_id
      where o.state = 'Ready' and o.person <> ''{wait} and (d.account_id is null or (d.note = ? and d.decision = 'approve' and d.person <> o.person)) order by o.score desc, o.account_id""", (MARK,)).fetchall():
        w = way(r)
        if done[w] + n[w] >= limits.most(CFG["linkedin_per_week" if w == "linkedin" else "people_per_week"]):
            later += 1
        else:
            n[w] += closer.decide(db, r["account_id"], r["person"], "approve", MARK)
    ready = collections.Counter(way(r) for r in db.execute("select line from outreach where state = 'Ready' and person <> ''"))
    return {"people": sum(n.values()), "by email": n["email"], "wait for next week": later, "Ready by email": ready["email"], "Ready by LinkedIn only": ready["linkedin"]}


def texts(db, today: dt.date | None = None) -> dict:
    """Only texts as they were written. What Pat changed, or took back, waits for Pat."""
    if not CFG["texts"]:
        return {"texts": "off"}
    today, n = today or dt.date.today(), {"texts": 0, "for Pat to read": 0}
    for m in db.execute("select id, made_at, state, problems, note, fields, given from messages where state in ('draft', 'needs pat') and fields = first order by id").fetchall():
        good = not m["note"] and not message.serious(json.loads(m["fields"]), json.loads(m["given"]), json.loads(m["problems"]))
        good = good and not desk.approve(db, {"id": str(m["id"]), "made_at": str(m["made_at"]), "state": m["state"]}, today)
        n["texts" if good else "for Pat to read"] += 1
    with db:                                                                           # Pat gave the click for everyone who was approved until then
        n["clicked for lemlist"] = db.execute("""update messages set note = '' where state = 'approved' and route = 'email' and note = ? and exists
          (select 1 from decisions d where d.account_id = messages.account_id and d.person = messages.person and d.decision = 'approve' and d.note = ? and d.at <= ?)""", (desk.WAITS, MARK, lemlist.CFG.get("clicked_until", ""))).rowcount
    have, waits = message.addresses(db), [r[0] for r in db.execute("select person from messages where state = 'approved' and route = 'email' and note = ?", (desk.WAITS,))]
    n["wait for the click"] = sum(p in have for p in waits)
    n["wait for an email address"] = len(waits) - n["wait for the click"]
    return n
