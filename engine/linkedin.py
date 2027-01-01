"""The LinkedIn steps: who is waiting for one, and the file for Linked Helper. Nothing here opens LinkedIn or talks to Linked Helper. Pat takes the file there."""
import csv
import datetime as dt
import io
import json

from . import message, talks
from .text import day, slug

WITH_US = ("client", "open deal", "in talks", "ask first")                              # contacts that stop every cold step at the company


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


def _may(db, today: dt.date):
    """-> a function that says whether somebody may still get a cold LinkedIn step. The same questions as before an email: client, deal, talks, Skip, Later, a rest, and who asked us to stop."""
    from .company import WRONG                                                          # here, because that page needs this one first
    no = {r[0].lower() for r in db.execute("select value from blocks")}
    with_us = {r[0] for r in db.execute(f"select distinct account_id from contacts where kind in ({','.join('?' * len(WITH_US))})", WITH_US)}
    talk = {r["account_id"]: dict(r) for r in db.execute("select * from talks")}
    chosen = {r["account_id"]: (r["person"], r["decision"]) for r in db.execute("select account_id, person, decision from decisions")}
    ready = {(r["account_id"], r["person"]) for r in db.execute("select account_id, person from outreach where state = 'Ready'")}
    wrong = {str(r["signal_id"]) for r in db.execute("select signal_id, answer from signal_reviews") if r["answer"] in WRONG}
    people = {r["id"]: r for r in db.execute("select id, email, may_write from people p where id in (select person from messages)")}

    def may(m, link: str) -> bool:
        a, who, p, t, new = m["account_id"], m["person"], people.get(m["person"]), talk.get(m["account_id"]), m["state"] == "approved"
        if a in with_us or (slug(link) or "-") in no or p and (p["may_write"] == "no" or (p["email"] or "-").lower() in no):
            return False
        quiet = t and t["state"] == "Resting" and t["by_who"] != "Pat"                  # nobody answered, so the engine lets the company rest. Who has begun still gets the last step
        if talks.holds(t, today) and (new or not quiet):
            return False
        if chosen.get(a, ("", ""))[0] == who and chosen[a][1] in ("skip", "later"):
            return False
        return not new or (a, who) in ready and chosen.get(a) == (who, "approve") and str(m["signal_id"]) not in wrong
    return may


def queue(db, today: dt.date | None = None) -> list[dict]:
    """Everyone whose LinkedIn step is open. Who got the first message is back in it a week later. Who answered, talks to us, is with us already or was skipped is not in it."""
    known, today = profiles(db), today or dt.date.today()
    may = _may(db, today)
    answered = {}
    for r in db.execute("select account_id, at from replies where kind <> 'away' and account_id <> ''"):
        answered[r["account_id"]] = max(answered.get(r["account_id"], ""), str(r["at"])[:10])
    by_lemlist = {r[0] for r in db.execute("select message_id from placed where linkedin = 1")}      # or the person would get everything twice
    out, wrote = [], {r["message_id"]: r["at"] for r in db.execute("select message_id, at from linkedin_steps where step = 'written'")}
    for m in db.execute("select m.*, a.name as company from messages m join accounts a on a.id = m.account_id where m.linkedin in ('', 'helper', 'invited', 'written') and (m.state in ('in lemlist', 'by hand') or (m.state = 'approved' and m.route = 'linkedin')) order by m.id").fetchall():
        if m["id"] in by_lemlist:
            continue
        c, link = json.loads(m["given"]), known.get((m["account_id"], m["person"]), "")
        if message.way_of(c) == "email" or not link or not may(m, link) or answered.get(m["account_id"], "") >= str(m["made_at"])[:10]:
            continue
        m = {**dict(m), "given": c, "fields": json.loads(m["fields"]), "profile": link}
        if m["linkedin"] != "written" or second(m, wrote.get(m["id"], ""), today):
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
