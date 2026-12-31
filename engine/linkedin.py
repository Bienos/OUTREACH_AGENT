"""The LinkedIn steps: who is waiting for one, and the file for Linked Helper. Nothing here opens LinkedIn or talks to Linked Helper. Pat takes the file there."""
import csv
import datetime as dt
import io
import json

from . import message
from .text import day, slug

TALKING = ("Talking", "Meeting set", "After the meeting", "Never again")


def profiles(db) -> dict:
    """{(company, person): profile} for everyone with texts. The line of a company can show somebody else by now, so the person has to match."""
    out = {(r["account_id"], r["id"]): r["linkedin"] for r in db.execute("select p.account_id, p.id, p.linkedin from people p where p.id in (select person from messages)")}
    for r in db.execute("select account_id, line from outreach where account_id in (select account_id from messages)"):
        for p in (json.loads(r["line"]).get(k) or {} for k in ("person", "second")):
            if p.get("linkedin"):
                out.setdefault((r["account_id"], p["contact_id"]), p["linkedin"])
    return out


def second(m: dict, at: str, today: dt.date) -> bool:
    """Is it time for the second message? Without the day of the first one nobody can say, so it is not shown."""
    d = day(at)
    return bool(d and m["fields"].get("liMessage2")) and d + dt.timedelta(days=message.PLAN["steps"]["liMessage2"]["after_days"]) <= today


def queue(db, today: dt.date | None = None) -> list[dict]:
    """Everyone whose LinkedIn step is open. Who got the first message is back in it a week later. Who answered, talks to us or asked us to stop is not in it."""
    known, no = profiles(db), {r[0] for r in db.execute("select value from blocks")}
    talking = {r["account_id"] for r in db.execute("select account_id, state from talks") if r["state"] in TALKING}
    answered = {}
    for r in db.execute("select account_id, at from replies where kind <> 'away' and account_id <> ''"):
        answered[r["account_id"]] = max(answered.get(r["account_id"], ""), str(r["at"])[:10])
    by_lemlist = {r[0] for r in db.execute("select message_id from placed where linkedin = 1")}      # or the person would get everything twice
    out, wrote = [], {r["message_id"]: r["at"] for r in db.execute("select message_id, at from linkedin_steps where step = 'written'")}
    for m in db.execute("select m.*, a.name as company from messages m join accounts a on a.id = m.account_id where m.linkedin in ('', 'helper', 'invited', 'written') and (m.state in ('in lemlist', 'by hand') or (m.state = 'approved' and m.route = 'linkedin')) order by m.id").fetchall():
        if m["id"] in by_lemlist:
            continue
        c, link = json.loads(m["given"]), known.get((m["account_id"], m["person"]), "")
        if message.way_of(c) == "email" or not link or (slug(link) or "-") in no or m["account_id"] in talking or answered.get(m["account_id"], "") >= str(m["made_at"])[:10]:
            continue
        m = {**dict(m), "given": c, "fields": json.loads(m["fields"]), "profile": link}
        if m["linkedin"] != "written" or second(m, wrote.get(m["id"], ""), today or dt.date.today()):
            out.append(m)
    return out


def file(db) -> str:
    """The people given to Linked Helper. It finds them by profile_url. The columns that begin with cs_ are its own variables. The invitation has no note, so there are two texts: the message for after they accept, and the one a week later."""
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow(["profile_url", "cs_message", "cs_message2", "name", "company"])
    plain = lambda t: "'" + t if t[:1] in "=+-@" else t                                # a name must not become a formula in Excel
    for m in queue(db):
        if m["linkedin"] == "helper":
            p = m["given"]["person"]
            w.writerow([m["profile"], m["fields"]["liMessage"], m["fields"].get("liMessage2", ""), plain(f"{p['first']} {p['last']}".strip()), plain(m["company"])])
    return f.getvalue()
