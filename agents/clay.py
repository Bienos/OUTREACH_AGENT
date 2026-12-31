"""Agent helper, the Clay step. Clay finds the email addresses of people who are Ready, and it works on the global Google Sheet: a tick in the column Send to Clay starts it, and it writes the address and what it thinks of it into the same row.
'send' ticks people, a few each day, and only those who can get an email. 'back' reads what Clay found. The only cell this helper ever changes is that tick, and nobody goes twice, because each one costs credits."""
import collections
import datetime as dt
import json
import os
import re

from engine import enrich
from engine.text import key, slug

from . import emails, sheet, store

CFG = json.loads((store.ROOT / "config" / "clay.json").read_text())
OPEN = ("ticking", "sent")


def _off(api, env) -> str:
    if not CFG["on"]:
        return "off"
    return "" if api or env.get("GLOBAL_SHEET_ID", "").strip() and env.get("GOOGLE_SHEETS_KEY", "").strip() else "off, GOOGLE_SHEETS_KEY or GLOBAL_SHEET_ID is missing"


def _google(api, env):
    return api or sheet.Google(env["GLOBAL_SHEET_ID"].strip(), env["GOOGLE_SHEETS_KEY"].strip())


def _table(api) -> tuple[dict, dict]:
    """-> ({field: letter of its column}, {Contact ID: its row, with the fields of config/clay.json})"""
    tab, columns = CFG["tab"], CFG["columns"]
    head = [str(h).strip().lower() for h in (api.get([f"'{tab}'!1:1"])[0] or [[]])[0]]
    at = {f: next((sheet.letter(i) for i, h in enumerate(head) if h.startswith(name.lower())), "") for f, name in columns.items()}
    if lost := [columns[f] for f, a in at.items() if not a]:
        raise sheet.Trouble(f"The tab {tab} has no column {', '.join(lost)} in its first row. Nobody was sent to Clay.")
    cols = dict(zip(at, api.get([f"'{tab}'!{a}2:{a}" for a in at.values()])))
    text = lambda c, i: str(c[i][0]).strip() if i < len(c) and c[i] and c[i][0] is not None else ""
    rows = {}
    for i in range(len(cols["id"])):
        if (r := {f: text(c, i) for f, c in cols.items()})["id"]:
            rows.setdefault(r["id"], []).append({**r, "row": i + 2})
    return at, {i: r[0] for i, r in rows.items() if len(r) == 1}                                 # a number that stands there twice is nobody's


def _theirs(db) -> dict[str, str]:
    """Our people -> their Contact ID in the sheet, for those that the engine put there itself"""
    return {r[0]: r[1] for r in db.execute("select ours, theirs from sheet_rows where tab = 'leads' and state <> 'writing'")}


def _same(p: dict, r: dict) -> bool:
    """The row has to be this person: the same profile, or the same name when one of the two has none."""
    mine, there = slug(p["linkedin"] or ""), slug(r["linkedin"])
    return mine == there if mine and there else key(p["first"] + p["last"]) == key(r["first"] + r["last"]) != ""


def answer(status: str) -> str:
    return next((say for words, say in CFG["answers"] if re.search(words, status.strip(), re.I)), "")


def _say(db, state: str, say: str) -> None:
    with db:
        db.execute("insert into settings(name, value) values ('clay', ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (json.dumps({"state": state, "say": say}, ensure_ascii=False),))


def dry(db) -> bool:
    """Clay found nothing for the last people, so something there is wrong. It is a lot to lose: nobody goes twice."""
    last = [r[0] for r in db.execute("select state from clay where state not in ('ticking', 'sent') order by answered_at desc, person_id limit ?", (CFG["empty"],))]
    return len(last) >= CFG["empty"] and "verified" not in last


def _tell(db, now: dt.datetime) -> None:
    """The two sentences for the page Lead database"""
    n = collections.Counter({r[0]: int(r[1]) for r in db.execute("select state, count(*) from clay group by state")})
    late = db.execute("select count(*) from clay where state in ('ticking', 'sent') and at < ?", ((now - dt.timedelta(hours=CFG["late_hours"])).strftime("%Y-%m-%d %H:%M:%S"),)).fetchone()[0]
    waiting, done = sum(n[s] for s in OPEN), {s: k for s, k in n.items() if s not in OPEN}
    say = f"{sum(n.values()):,} people went to Clay so far. " + (", ".join(f"{k:,} {s}" for s, k in sorted(done.items(), key=lambda x: -x[1])) + ". " if done else "") + (f"{waiting:,} wait for an answer." if waiting else "Nobody waits for an answer.")
    if not CFG["send"]:
        say += " Sending is paused until Clay finds addresses again. What it finds still comes back."
    elif waiting >= CFG["most_waiting"]:
        say += " Nobody new goes until Clay answers. Look in Clay if there are credits left and if its table still runs."
    elif dry(db):
        say += f" The last {CFG['empty']} brought no verified address, so only one person goes each day until it works again. Look in Clay if there are credits left."
    elif late:
        say += f" {late:,} of them wait for more than {CFG['late_hours']} hours. Look at them in the sheet."
    _say(db, "look" if not CFG["send"] or late or dry(db) or waiting >= CFG["most_waiting"] else "good", say)


def _guarded(db, what, api, env) -> dict:
    if off := _off(api, env):
        return {"clay": off}
    try:
        return what(_google(api, env))
    except sheet.Trouble as e:
        _say(db, "look", str(e))
        return {"stopped": str(e)}
    except Exception as e:                                                                       # Google was away: the next run tries again
        return {"tries again": f"{type(e).__name__} {str(e)[:100] if isinstance(e, RuntimeError) else ''}".strip()}


# ---- back ----

def back(db, api=None, env=os.environ, now: dt.datetime | None = None) -> dict:
    """At the start of a run: addresses that Clay verified, for everybody we know and have no verified address of. Also for people whom Pat ticked himself."""
    now = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)

    def work(api) -> dict:
        _, there = _table(api)
        theirs, ours_of = _theirs(db), {}
        for ours, i in theirs.items():
            ours_of[i] = ours
        people = {r["id"]: dict(r) for r in db.execute("select id, account_id, first, last, linkedin, email, email_state from people")}
        rows, n = [], collections.Counter()
        for i, r in there.items():
            p = people.get(i) or people.get(ours_of.get(i, ""))
            if p and r["email"] and answer(r["status"]) == "verified" and not (p["email"] and p["email_state"] == "Verified") and _same(p, r):
                rows.append({"id": p["id"], "account": p["account_id"], "linkedin": p["linkedin"], "email": r["email"], "state": "Verified"})
        if rows:
            emails._save(db, rows)                                                               # it leaves out who must not be written to, and an address that bounced
            n["addresses"] = len({x["id"] for x in rows} & {r[0] for r in db.execute("select id from people where email <> '' and email_state = 'Verified'")})
        with db:
            for c in db.execute("select person_id, theirs, state from clay where state in ('ticking', 'sent')").fetchall():
                r = there.get(c["theirs"])
                if r and (say := answer(r["status"])):
                    db.execute("update clay set state = ?, answered_at = ? where person_id = ?", (say, now.strftime("%Y-%m-%d %H:%M:%S"), c["person_id"]))
                    n["answers"] += 1
                elif c["state"] == "ticking" and r and r["tick"].lower() != "true" and not r["status"]:      # a run that died before the tick arrived
                    db.execute("delete from clay where person_id = ?", (c["person_id"],))
                elif c["state"] == "ticking":
                    db.execute("update clay set state = 'sent' where person_id = ?", (c["person_id"],))
        if not CFG["send"] or db.execute("select 1 from clay limit 1").fetchone():
            _tell(db, now)
        return dict(n) or {"clay": "nothing new"}
    return _guarded(db, work, api, env)


# ---- send ----

def who(db) -> list[dict]:
    """People who are Ready and have no checked address, those who may get an email first. Their own country decides, as for the texts (engine/message.py)."""
    first, out = set(enrich.CFG["email_first"]), []
    for x in emails.waiting(db):
        p = db.execute("select id, first, last, linkedin, country from people where id = ?", (x["person"]["contact_id"],)).fetchone()      # somebody whom only a signal names has no row in the sheet
        if p and "/in/" in (p["linkedin"] or ""):
            out.append({**dict(p), "may_mail": p["country"] in first})
    return sorted((p for p in out if p["may_mail"] or CFG["countries"] == "all"), key=lambda p: not p["may_mail"])


def send(db, api=None, env=os.environ, now: dt.datetime | None = None) -> dict:
    """At the end of a run, when new people stand in the sheet. It writes down who goes before it ticks, so a run that breaks never sends somebody twice."""
    now = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)

    if CFG["on"] and not CFG["send"]:
        return {"clay": "sending is paused"}

    def work(api) -> dict:
        today = db.execute("select count(*) from clay where at >= ?", (now.strftime("%Y-%m-%d"),)).fetchone()[0]
        waiting = db.execute("select count(*) from clay where state in ('ticking', 'sent')").fetchone()[0]
        room = min((min(CFG["per_day"], 1) if dry(db) else CFG["per_day"]) - today, CFG["most_waiting"] - waiting)
        gone = {r[0] for r in db.execute("select person_id from clay")}
        line, n = [p for p in who(db) if p["id"] not in gone], collections.Counter()
        if room < 1 or not line:
            return {"wait for tomorrow" if CFG["most_waiting"] > waiting else "wait": len(line)} if line else {"clay": "nobody to send"}
        at, there = _table(api)
        theirs, todo = _theirs(db), []
        for p in line:
            i = theirs.get(p["id"], p["id"])
            r = there.get(i)
            if not r:
                n["not in the sheet yet"] += 1
            elif not _same(p, r):
                n["another person in the sheet"] += 1
            elif r["tick"].lower() == "true" or r["status"]:
                n["went to Clay before"] += 1
            elif r["email"] and r["email_state"].lower() == "verified":
                n["verified in the sheet already"] += 1
            elif any(re.search(CFG["never"], r[f], re.I) for f in ("may", "outreach")) or r["employer"].lower().startswith("check employer") or "/in/" not in r["linkedin"]:
                n["not for Clay"] += 1
            elif len(todo) < room:
                todo.append((p["id"], i, r["row"]))
            else:
                n["wait"] += 1
        if todo:
            stamp = now.strftime("%Y-%m-%d %H:%M:%S")
            with db:
                db.executemany("insert into clay(person_id, theirs, state, at) values (?,?,'ticking',?)", [(p, i, stamp) for p, i, _ in todo])
            cells = [f"'{CFG['tab']}'!{at['id']}{row}" for *_, row in todo]
            if [str((c or [[""]])[0][0]).strip() for c in api.get(cells)] != [i for _, i, _ in todo]:      # somebody sorted the tab in this second
                with db:
                    db.executemany("delete from clay where person_id = ?", [(p,) for p, *_ in todo])
                raise RuntimeError("the rows moved")
            api.tick([f"'{CFG['tab']}'!{at['tick']}{row}" for *_, row in todo])
            with db:
                db.executemany("update clay set state = 'sent' where person_id = ?", [(p,) for p, *_ in todo])
            n["sent to Clay"] = len(todo)
        _tell(db, now)
        return dict(n)
    return _guarded(db, work, api, env)


def about(db) -> dict | None:
    """For the page Lead database"""
    r = db.execute("select value, at from settings where name = 'clay'").fetchone()
    return {**json.loads(r["value"]), "at": str(r["at"]), "per_day": CFG["per_day"], "send": CFG["send"]} if r else None
