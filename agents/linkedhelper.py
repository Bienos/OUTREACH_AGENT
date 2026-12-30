"""Answers from LinkedIn. Linked Helper calls the website by itself when somebody answers one of its campaigns, and this saves the answer next to those from lemlist.
It only takes something in: nothing here opens LinkedIn, asks Linked Helper or sends a message. The call holds the whole profile of the person. Only the name, the company, the address, the profile and the messages of this conversation are kept."""
import datetime as dt

from engine import talks
from engine.text import slug

from . import guard, lemlist

EVENT, MOST = "messageReplied", 20000
WHERE = "Answer on LinkedIn, through Linked Helper"


def _map(x) -> dict:
    return x if isinstance(x, dict) else {}


def _text(x) -> str:
    return x.strip() if isinstance(x, str) else ""


def _at(x) -> str:
    """'2026-12-30T09:30:00.000Z' -> '2026-12-30 09:30:00', in UTC. Without a clear time the message is refused, a time is never guessed."""
    t = dt.datetime.fromisoformat(_text(x).replace("Z", "+00:00"))
    if not t.tzinfo:
        raise ValueError("The time has no time zone")
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _thread(p: dict, chat) -> list[tuple]:
    """The last message of each side, when it belongs to this conversation -> [(number, side, time, subject, text)]"""
    out, last = [], _map(p.get("lastSendAndReceivedMessages"))
    for part, side in (("sent", "us"), ("received", "them")):
        x = _map(last.get(part)); m = _map(x.get("message"))
        if m.get("id") and _text(m.get("text")) and _map(x.get("chat")).get("id") == chat:
            out.append((m["id"], side, _at(x.get("sendAt")), _text(m.get("subject"))[:300], _text(m["text"])[:MOST]))
    return out


def _way(p: dict, chat) -> str:
    """Which of the two inboxes it came to: they are apart, and Pat has to answer in the right one."""
    last = _map(p.get("lastSendAndReceivedMessages"))
    every = [_map(_map(x).get("chat")) for x in [last.get("received"), last.get("sent"), *(p.get("messagesInfo") or [])]]
    return "Sales Navigator" if any(c.get("id") == chat and "sales" in _text(c.get("platform")).lower() for c in every) else "LinkedIn"


def take(db, p, today: dt.date | None = None) -> dict:
    """One call of Linked Helper -> what was done with it. The same call again changes nothing."""
    p, today = _map(p), today or dt.date.today()
    event = _map(p.get("event")); m = _map(event.get("message"))
    if event.get("type") != EVENT:
        return {"left out": "not an answer"}
    text, link, chat, us = _text(m.get("text"))[:MOST], _text(p.get("profileUrl")), m.get("chatId"), _text(p.get("my_id"))
    if not (m.get("id") and chat and us and "linkedin.com/" in link):
        raise ValueError("The number of the message, the conversation, our account or the profile is missing")
    at, talk = _at(m.get("sendAt")), f"lh:{us}:{chat}"                                    # numbers of Linked Helper count from 1 in each account
    name = lambda number: f"lh:{us}:m{number}"
    if db.execute("select 1 from replies where id = ?", (name(m["id"]),)).fetchone():
        return {"known": 1}
    who, job, mail = _map(p.get("miniProfile")), _map(p.get("currentPosition")), _map(p.get("email"))
    company = _text(job.get("company"))
    site = next((_text(o.get("website")) for o in map(_map, p.get("currentOrganizations") or []) if o.get("isDefault") and _text(o.get("name")) == company), "")
    mail = _text(mail.get("email")).lower() if mail.get("type") == "business" else ""      # a private address is nobody's business here
    ids = sorted(guard.Finder(db).find(company, site, mail, link))
    r = {"kind": talks.sort(talks.body(text), True), "email": mail, "linkedin": link, "where": WHERE}
    with db:
        later = db.execute("select 1 from mails where contact_id = ? and side = 'them' and at > ?", (talk, at)).fetchone()
        db.execute("update replies set state = 'done', note = case when note = '' then 'They wrote again later' else note end where state = 'open' and at <= ? and id in (select id from mails where contact_id = ?)", (at, talk))
        db.execute("insert into replies(id, account_id, first, last, email, linkedin, company, campaign, channel, at, preview, text, kind, state, note) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (name(m["id"]), lemlist._wrote(db, ids), _text(who.get("firstName")), _text(who.get("lastName")), mail, link, company, _text(p.get("campaign_name")), _way(p, chat), at, text[:2000], text, r["kind"], "done" if later else "open", "They wrote again later" if later else ""))
        rows = {n: (side, t, s, x) for n, side, t, s, x in _thread(p, chat)} | {m["id"]: ("them", at, _text(m.get("subject"))[:300], text)}
        db.executemany("insert into mails(id, contact_id, side, way, at, subject, text) values (?,?,?,'LinkedIn',?,?,?) on conflict (id) do nothing", [(name(n), talk, *x) for n, x in rows.items()])
        for a in ids or [""]:                                                             # as with lemlist: when in doubt all of them
            if r["kind"] == "stop" or not a or not db.execute("select 1 from replies where account_id = ? and at > ?", (a, at)).fetchone():
                lemlist.took(db, a, r, dt.date.fromisoformat(at[:10]))
    return {"new": 1, "company": "known" if ids else "not in the database"}
