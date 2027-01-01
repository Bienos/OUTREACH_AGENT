"""Agent 5, lemlist. Four jobs: read what happened to everyone in the campaigns, fetch the answers, add the people whom Pat sent to the campaign of their signal, and launch exactly these people there.
The class Door can add one person to one campaign and launch one person. It cannot start, pause, change or delete a campaign, so whatever has to stop in lemlist is shown to Pat on the website.
Adding needs "on": true in config/lemlist.json and LEMLIST_CAMPAIGNS. Pat switched it on on 29 December 2026."""
import collections
import csv
import datetime as dt
import html
import io
import json
import os
import re

import requests

from engine import company, letter, limits, message, plans, talks
from engine.text import slug

from . import guard, store

CFG = json.loads((store.ROOT / "config" / "lemlist.json").read_text())
GROUP = message.BOXES                                                                   # kind of signal -> campaign
WAITS = "Ready. Press Add to lemlist."                                                  # the last step before lemlist is the button Send. These words stand in the database, so they stay as they are: other words would let everyone who waits go in without a click
HERE = "here:"                                                                          # a reply sent from the website, until lemlist shows its own copy
ANSWERS = {"emailsReplied": "Email", "linkedinReplied": "LinkedIn"}


class Unsure(Exception):
    """Nobody knows whether the person was added. A second try could write to them twice."""


class Door(guard.Api):
    def add(self, campaign: str, person: dict, waits: bool = False) -> dict:
        """One person into one campaign. lemlist refuses someone who is in any other campaign, except when 'waits': then we know that the only other one is paused and blocks nobody. Never tried twice."""
        try:
            r = self.s.request("POST", f"{self.base}campaigns/{campaign}/leads/", params={"deduplicate": "false" if waits else "true", "updateStrategy": "overwriteIgnoreEmpty"}, json=person, timeout=90, allow_redirects=False)
        except requests.RequestException as e:
            raise Unsure(type(e).__name__)
        if r.status_code >= 500:
            raise Unsure(f"lemlist answered {r.status_code}")
        if r.status_code != 200:
            raise ValueError(f"lemlist said no ({r.status_code}): {r.text[:160]}")
        return r.json()

    def launch(self, lead: str) -> tuple[str, str]:
        """Launches one person who waits for it. lemlist refuses somebody who was launched already, so a second try writes to nobody twice. -> (done | wait | no, why)"""
        try:
            r = self.s.request("POST", f"{self.base}leads/review/{lead}", timeout=90, allow_redirects=False)
        except requests.RequestException as e:
            return "wait", f"lemlist gave no clear answer ({type(e).__name__})"
        try:
            a = r.json()
        except ValueError:
            a = {}
        if r.status_code == 200 and isinstance(a, dict) and a.get("launched"):
            return "done", ""
        for code, (state, say) in LAUNCH.items():
            if code in r.text:
                return state, say
        return "wait", f"lemlist did not launch this person ({r.status_code})"


LAUNCH = {"LEAD_ALREADY_REVIEWED": ("done", ""), "LEAD_PAUSED": ("no", "This person is paused in lemlist"), "LEAD_NOT_FOUND": ("no", "This person is not in lemlist any more"), "AI_VARIABLE_INVALID": ("no", "The campaign wants an AI text that this person does not have"),
          "LEAD_NOT_SCANNED": ("wait", "lemlist is still reading this person in"), "NO_SENDER_AVAILABLE": ("wait", "The campaign has no free mailbox"), "CAMPAIGN_NOT_RUNNING": ("wait", "The campaign does not run"), "CAMPAIGN_STEP_ERRORS": ("wait", "A step of the campaign has an error"), "CAMPAIGN_END_DATE_PASSED": ("wait", "The end date of the campaign is over")}


def numbers(text: str) -> dict:
    """'capacity=cam_2,ai=cam_4' -> {'capacity': 'cam_2', 'ai': 'cam_4'}. A name we don't know is left out."""
    pairs = [p.strip().split("=", 1) for p in (text or "").split(",") if "=" in p]
    return {g.strip().lower(): c.strip() for g, c in pairs if g.strip().lower() in CFG["campaigns"] and c.strip()}


def filled(own: dict) -> tuple[dict, dict]:
    """A box without its own campaign uses the one that config/lemlist.json names. -> ({box: campaign}, {box: the box whose campaign it uses})"""
    shared = {g: c["until"] for g, c in CFG["campaigns"].items() if g not in own and c.get("until") in own}
    return {**own, **{g: own[u] for g, u in shared.items()}}, shared


def _all(api, path: str, slim=lambda x: x, **k) -> list[dict]:
    out, seen = [], set()
    while True:
        a = api.get(path, version="v2", limit=100, offset=len(out), **k)
        a = a.get("campaigns", []) if isinstance(a, dict) else a
        new = [x for x in a if x["_id"] not in seen]
        seen |= {x["_id"] for x in new}
        out += map(slim, new)
        if len(a) < 100 or not new:
            return out


def _slim(x: dict) -> dict:
    """Only what the pages need. lemlist sends the whole person with every step."""
    return {"_id": x["_id"], "sid": x.get("stepId") or "", "campaign": x.get("campaignId") or "", "lead": x.get("leadId") or "", "mailbox": (x.get("sendUserEmail") or "").lower(), "at": (x.get("createdAt") or "")[:19].replace("T", " "),
            "step": x["sequenceStep"] + 1 if isinstance(x.get("sequenceStep"), int) else 0, "subject": (x.get("subject") or "")[:200], "words": (x.get("messagePreview") or "")[:500]}


ORDER = ["stopped", "meeting", "answered", "bounced", "failed", "clicked", "opened", "accepted", "sent", "invited", "away", "waiting"]       # what counts most for one person stands first


def result(kinds) -> str:
    return next(k for k in ORDER if k in kinds or k == "waiting")


def read_campaigns(db, api, now: dt.datetime) -> int:
    """Everyone in the campaigns that run or were stopped, with each step that happened, and the numbers for the stop lines. All or nothing."""
    last = db.execute("select max(at) from sending").fetchone()[0]
    if last and db.execute("select 1 from campaigns limit 1").fetchone() and str(last)[:19] > (now - dt.timedelta(hours=CFG["read_hours"])).strftime("%Y-%m-%d %H:%M:%S"):
        return 0
    at, since = now.strftime("%Y-%m-%d %H:%M:%S"), (now - dt.timedelta(days=CFG["days"])).strftime("%Y-%m-%d %H:%M:%S")
    all_, find, n = {c["_id"]: c for c in _all(api, "campaigns")}, guard.Finder(db), collections.defaultdict(lambda: collections.defaultdict(set))
    shown = {i: c for i, c in all_.items() if c.get("status") in CFG["shown"] and not re.search(CFG["hide"], c["name"])}
    from . import pusher
    did, nth = collections.defaultdict(list), pusher.mails(db)                          # between LinkedIn steps lemlist gives an email another number than we do
    for kind, what in CFG["events"].items():
        for x in _all(api, "activities", _slim, type=kind):
            did[x["campaign"], x["lead"]].append({"what": what, "way": "LinkedIn" if kind.startswith("linkedin") else "", **{k: x[k] for k in ("_id", "at", "subject", "words")}, "step": nth[x["campaign"]].get(x["sid"], 0) if x["campaign"] in nth else x["step"]})
            word = {"sent": "sent", "bounced": "bounced", "stopped": "stopped", "answered": "replied"}.get(what)
            if word and x["at"] >= since and not kind.startswith("linkedin"):
                for k in (("campaign", x["campaign"]), ("mailbox", x["mailbox"])):
                    if k[1]:
                        n[k][word].add(x["_id"] if word == "sent" else x["lead"] or x["_id"])      # one person who stops counts once, also when lemlist notes it twice
    people = []
    for i in shown:
        for p in api.get(f"v2/campaigns/{i}/export/leads", state="all", format="json"):
            t = lambda f: str(p.get(f) or "").strip()
            events = sorted(did.get((i, p.get("_id")), []), key=lambda e: e["at"])
            ids = sorted(find.find(t("companyName"), t("companyDomain"), t("email"), t("linkedinUrl")))
            people.append((i, p.get("_id") or t("email"), ids[0] if ids else "", t("firstName"), t("lastName"), t("email").lower(), t("linkedinUrl"), t("companyName"), t("jobTitle"), result({e["what"] for e in events}), json.dumps(events, ensure_ascii=False), events[-1]["at"] if events else ""))
    with db:
        for t in ("campaign_people", "campaigns", "sending"):
            db.execute(f"delete from {t}")
        db.executemany("insert into campaigns(id, name, status, created_at, at) values (?,?,?,?,?)", [(i, c["name"], c["status"], (c.get("createdAt") or "")[:10], at) for i, c in shown.items()])
        db.executemany("insert or ignore into campaign_people(campaign_id, lead_id, account_id, first, last, email, linkedin, company, title, result, events, last_at) values (?,?,?,?,?,?,?,?,?,?,?,?)", people)
        db.executemany("insert into sending(kind, value, name, status, sent, bounced, stopped, replied, at) values (?,?,?,?,?,?,?,?,?)",
                       [(k, v, *((all_.get(v, {}).get("name", "A campaign that is gone"), all_.get(v, {}).get("status", "")) if k == "campaign" else (v, "")), *(len(c[w]) for w in ("sent", "bounced", "stopped", "replied")), at) for (k, v), c in n.items()] or [("mailbox", "-", "Nothing was sent", "", 0, 0, 0, 0, at)])
    return len(people)


def over(row) -> list[str]:
    """Which stop lines a campaign or a mailbox has crossed."""
    names = {"bounced": "bounced", "stopped": "asked to stop"}
    return [f"{100 * row[k] / row['sent']:.1f}% {names[k]}, the line is {v}%" for k, v in CFG["stop_at"].items() if row["sent"] >= CFG["min_sent"] and 100 * row[k] >= v * row["sent"]]


def unstop(db, reply) -> int:
    """It was no stop after all: our own block from this answer goes, never one from lemlist, a file or a person."""
    return db.execute("delete from blocks where source in ('Answer in lemlist', ?) and value in (?, ?)", ("Answer on LinkedIn, through Linked Helper", (reply["email"] or "-").lower(), slug(reply["linkedin"] or "") or "-")).rowcount


def took(db, account: str, reply: dict, today: dt.date) -> None:
    """What an answer changes for the company and the person. Also used when Pat corrects the kind."""
    k = talks.KINDS[reply["kind"]]
    if reply["kind"] == "stop":
        for kind, value in (("email", (reply["email"] or "").lower()), ("linkedin", slug(reply["linkedin"]))):
            if value:
                db.execute("insert or ignore into blocks(kind, value, note, source) values (?,?,?,?)", (kind, value, "Asked us to stop", reply.get("where", "Answer in lemlist")))
    if k["state"] and account:
        talks.put(db, account, k["state"], today, k["name"], days=k["days"], who=reply.get("who", "rules"))


def whole(api, contact: str) -> list[dict]:
    """Everything that lemlist knows about one conversation. Only reads, and marks nothing as read in lemlist."""
    out, seen = [], set()
    while True:
        a = api.get(f"inbox/{contact}", limit=100, skip=len(out))
        a = a.get("data", []) if isinstance(a, dict) else a
        new = [x for x in a if x.get("_id") and x["_id"] not in seen]
        seen |= {x["_id"] for x in new}
        out += new
        if len(a) < 100 or not new:
            return out


def conversation(api, contact: str) -> list[dict]:
    """Every message with one person, both sides, oldest first."""
    mails = []
    for x in whole(api, contact):
        kind = x.get("type") or ""
        side = "them" if kind in ANSWERS else "us" if kind.endswith("Sent") else ""       # opened, clicked and the like are no messages
        if side and x.get("createdAt"):
            mails.append({"id": x["_id"], "side": side, "way": "LinkedIn" if kind.startswith("linkedin") else "Email", "at": x["createdAt"][:19].replace("T", " "), "box": x.get("sendUserEmail") or "", "subject": (x.get("subject") or "")[:300], "page": letter.theirs(x.get("message") or "") if kind == "emailsReplied" else "", "text": (talks.body if side == "us" else str)(talks.letter(x.get("message") or x.get("text") or ""))[:20000]})
    return sorted(mails, key=lambda m: m["at"])


def read_whole(db, api, contacts: dict[str, set], today: dt.date) -> dict:
    """contacts: {contact in lemlist: its answers}. Saves the conversations, sorts each answer by all of its words, and closes those that somebody answered in lemlist. What Pat chose stays."""
    n = collections.Counter()
    for contact, ids in contacts.items():
        try:
            mails = conversation(api, contact)
        except (RuntimeError, AttributeError, KeyError, requests.RequestException):
            n["conversations not read"] += 1
            continue
        if not mails:
            continue
        with db:
            db.executemany("insert into mails(id, contact_id, side, way, at, subject, text) values (?,?,?,?,?,?,?) on conflict (id) do update set contact_id = excluded.contact_id, text = excluded.text, subject = excluded.subject", [(m["id"], contact, m["side"], m["way"], m["at"], m["subject"], m["text"]) for m in mails])
            db.executemany("insert into pages(mail_id, page) values (?,?) on conflict (mail_id) do update set page = excluded.page", [(m["id"], m["page"]) for m in mails if m["page"]])
            ours = max((m["at"] for m in mails if m["side"] == "us"), default="")
            newest = max((m["at"] for m in mails if m["side"] == "them"), default="")
            db.executemany("insert into boxes(reply_id, email) values (?,?) on conflict (reply_id) do update set email = excluded.email", [(m["id"], m["box"]) for m in mails if m["side"] == "them" and m["box"] and m["way"] == "Email"])
            if ours:                                                                   # lemlist has its own copy now. Its clock may differ a little
                late = (dt.datetime.fromisoformat(ours) + dt.timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
                db.execute("delete from mails where contact_id = ? and id like 'here:%' and at <= ?", (contact, late))
            for r in [dict(x) for x in db.execute(f"select * from replies where id in ({','.join('?' * len(ids))}) order by at", sorted(ids))]:
                m = next((m for m in mails if m["id"] == r["id"]), None) or next((m for m in mails if m["side"] == "them" and m["at"] == r["at"]), None)
                if m and m["text"] and r["kind_by"] == "rules" and (m["text"] != r["text"] or r["state"] == "open"):      # an open one is sorted again when the rules got better
                    kind = talks.sort(talks.body(m["text"]), True)
                    db.execute("update replies set text = ?, kind = ? where id = ?", (m["text"], kind, r["id"]))
                    kept = m["text"] == r["text"] and db.execute("select 1 from talks where account_id = ? and by_who = 'Pat'", (r["account_id"],)).fetchone()      # what Pat chose for the company stays
                    if r["kind"] == "stop" != kind:
                        unstop(db, r)
                    if kind != r["kind"] and (kind == "stop" or (r["at"] >= newest and not kept)):      # an older answer must not undo what they said later, but a stop always counts
                        took(db, r["account_id"], {**r, "kind": kind}, dt.date.fromisoformat(r["at"][:10]))
                        n["sorted again"] += 1
                if r["state"] == "open" and (ours > r["at"] or r["at"] < newest):
                    db.execute("update replies set state = 'done', note = case when note = '' then ? else note end where id = ?", ("Answered in lemlist" if ours > r["at"] else "They wrote again later", r["id"]))
                    n["answered in lemlist"] += ours > r["at"]
        n["names found"] += names(db, api, contact, ids)
        n["conversations read"] += 1
    return dict(n)


def names(db, api, contact: str, ids: set) -> int:
    """Someone who is in no campaign any more comes without a name. lemlist still knows the contact."""
    empty = [r[0] for r in db.execute(f"select id from replies where first = '' and last = '' and id in ({','.join('?' * len(ids))})", sorted(ids))]
    if not empty:
        return 0
    try:
        c = api.get(f"contacts/{contact}")
        have = c.get("fields") or {}
    except (RuntimeError, AttributeError, requests.RequestException):
        return 0
    first, _, last = (c.get("fullName") or "").strip().partition(" ")
    first, last = have.get("firstName") or first, have.get("lastName") or last
    if not (first or last):
        return 0
    with db:
        db.executemany("update replies set first = ?, last = ?, email = case when email = '' then ? else email end, company = case when company = '' then ? else company end where id = ?", [(first, last, (c.get("email") or "").lower(), have.get("companyName") or "", i) for i in empty])
    return len(empty)


def _wrote(db, ids: list[str]) -> str:
    """One answer can belong to two entries of the same company. It is shown at the one that we wrote to."""
    return next((i for i in ids if db.execute("select 1 from messages where account_id = ? and sent_at <> ''", (i,)).fetchone()), ids[0] if ids else "")


def answers(db, api, today: dt.date) -> dict:
    since, n = (today - dt.timedelta(days=CFG["reply_days"])).isoformat() + "T00:00:00Z", collections.Counter()
    known, find = {r[0] for r in db.execute("select id from replies")}, guard.Finder(db)
    every = [(x, way) for t, way in ANSWERS.items() for x in _all(api, "activities", type=t, minDate=since) if not x.get("bot")]
    for x, way in sorted((p for p in every if p[0]["_id"] not in known), key=lambda p: p[0]["createdAt"]):
        v = (x.get("lead") or {}).get("variables") or {}
        mail, link, preview = (x.get("leadEmail") or v.get("email") or "").lower(), v.get("linkedinUrl") or "", x.get("messagePreview") or x.get("text") or ""
        ids = sorted(find.find(x.get("leadCompanyName") or v.get("companyName") or "", v.get("companyDomain") or "", mail, link))
        r, at = {"kind": talks.sort(preview), "email": mail, "linkedin": link}, x["createdAt"][:19].replace("T", " ")
        n["answers"] += 1
        with db:
            db.execute("insert into replies(id, account_id, first, last, email, linkedin, company, campaign, channel, at, preview, kind) values (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (x["_id"], _wrote(db, ids), x.get("leadFirstName") or v.get("firstName") or "", x.get("leadLastName") or v.get("lastName") or "", mail, link, x.get("leadCompanyName") or v.get("companyName") or "", x.get("campaignName") or x.get("name") or "", way, at, preview[:2000], r["kind"]))
            for a in ids or [""]:                                                      # when in doubt all of them, a wrong pause costs less than a wrong message
                if r["kind"] == "stop" or not a or not db.execute("select 1 from replies where account_id = ? and at > ?", (a, at)).fetchone():
                    took(db, a, r, dt.date.fromisoformat(at[:10]))
    contacts = collections.defaultdict(set)
    for x, _ in every:
        if x.get("contactId"):
            contacts[x["contactId"]].add(x["_id"])
    return {**n, **read_whole(db, api, contacts, today)}


def mailboxes(c: dict) -> set[str]:
    """The addresses a campaign sends from. lemlist names them on the sender, or in a list below the sender."""
    senders = [s for s in c.get("senders") or [] if isinstance(s, dict)]
    return {(x.get("email") or "").lower() for s in senders for x in (s.get("mailboxes") or [s])} - {""}


def not_now(db, api, campaign: str, today: dt.date, mails: int = len(plans.MAILS)) -> str:
    """'' when people may be added, else why not. A campaign that can't be read counts as no, and the others go on."""
    try:
        return _why_not(db, api, campaign, today, mails)
    except (RuntimeError, AttributeError, ValueError, requests.RequestException) as e:
        return f"It could not be read: {str(e)[:80] if isinstance(e, RuntimeError) else type(e).__name__}"


def _why_not(db, api, campaign: str, today: dt.date, mails: int) -> str:
    c = api.get(f"campaigns/{campaign}")
    if c.get("status") not in CFG["takes"]:
        return f"The campaign is {c.get('status') or 'in an unknown state'}. People go only into one that is {', '.join(CFG['takes'][:-1])} or {CFG['takes'][-1]}"
    if c.get("status") == "running" and c.get("autoReview"):                            # new people wait under Launch until they are sent from here, unless this is on
        return "The campaign is running and auto-launch is on, so lemlist would write to new people at once. Switch auto-launch off there"
    steps = json.dumps(api.get(f"campaigns/{campaign}/sequences"))
    if lost := [f for f in ["sigSubject", *plans.MAILS[:mails]] if "{{" + f + "}}" not in steps]:         # Pat can plan fewer emails
        return "The campaign does not use " + ", ".join(lost)
    if more := [n for n in map(int, re.findall(r"\{\{\s*sigBody(\d+)\s*\}\}", steps)) if n > mails]:       # nobody writes these texts, so the person would get an empty email
        return f"The campaign still sends Email {' and '.join(map(str, sorted(set(more))))}, and the plan has {mails}. Take {'it' if len(set(more)) == 1 else 'them'} out in lemlist"
    if "unsubscribeUrl" not in steps:
        return "The campaign has no unsubscribe link"
    if not CFG["stop_blocks"]:                                                         # then the stop lines are only shown
        return ""
    rows = db.execute("select * from sending").fetchall()
    if not rows or (today - dt.date.fromisoformat(str(rows[0]["at"])[:10])).days > 1:
        return "Nobody counted lately what bounced"
    if bad := next((over(r) for r in rows if r["value"] == campaign and over(r)), None):
        return "The campaign crossed a stop line: " + bad[0]
    ours = mailboxes(c)                                                                # when lemlist names none, every mailbox counts: waiting costs less than a mailbox that ends in spam
    if bad := next((f"{r['value']}: {over(r)[0]}" for r in rows if r["kind"] == "mailbox" and (not ours or r["value"] in ours) and over(r)), None):
        return "A mailbox of this campaign crossed a stop line: " + bad
    return ""


def ready(db, m, stopped: set, today: dt.date) -> tuple[dict | None, str]:
    """Everything is looked at once more just before the person is added. -> (what goes to lemlist, why not)"""
    w = company._open(db, m["account_id"], today)
    c = message.case(w) if w else None
    if not c or c["person_id"] != m["person"] or c["signal_id"] != m["signal_id"]:
        return None, "The company, the person or the reason is not ready any more"
    d = db.execute("select decision, person from decisions where account_id = ?", (m["account_id"],)).fetchone()
    if not d or d["decision"] != "approve" or d["person"] != m["person"]:
        return None, "The person is not approved any more"
    looked = db.execute("select checked_at from company_checks where account_id = ?", (m["account_id"],)).fetchone()
    if not looked or (today - dt.date.fromisoformat(looked[0][:10])).days > CFG["check_days"]:
        return None, "wait: the daily check is too old"
    p, fields = w["line"]["person"], {**{f: "" for f in message.FIELDS}, **{f: t for f, t in json.loads(m["fields"]).items() if f in message.needed(c)}}
    if c["route"] != "email" or c["way"] == "linkedin":
        return None, "This person gets no email"
    if not message.has_address(p):
        return None, "wait: no checked email address yet"
    if p["email"].lower() in stopped or "@" + p["email"].lower().split("@")[-1] in stopped or (slug(p["linkedin"]) or "-") in {slug(s) for s in stopped if "linkedin.com/in/" in s}:
        return None, "This person is on the block list in lemlist"
    if stop := message.check(fields, c)["stop"]:
        return None, stop[0]
    return _row(m, c, p, fields), ""


def _row(m, c: dict, p: dict, fields: dict) -> dict:
    """One person as lemlist takes them: who they are, the texts, and the way."""
    return {"email": p["email"], "firstName": c["person"]["first"], "lastName": c["person"]["last"], "companyName": c["company"], "jobTitle": p["title"], **({"linkedinUrl": p["linkedin"]} if p["linkedin"] else {}),
            **{f: message.html(fields[f]) if f.startswith("sigBody") else fields[f] for f in message.FIELDS}, "signalId": str(m["signal_id"]), CFG["push"]["way_field"]: message.way_of(c)}


def by_hand(db, box: str = "", way: str = "email", today: dt.date | None = None) -> list[dict]:
    """The people whom Pat imports in lemlist himself: approved texts, and a checked address when they get emails. way: email | linkedin. Looked at once more, as 'ready' does before somebody is added."""
    today, out, have = today or dt.date.today(), [], message.addresses(db)
    no, kinds = {r[0].lower() for r in db.execute("select value from blocks")}, CFG["campaigns"].get(box, {}).get("kinds", [])
    for m in db.execute("select * from messages where state = 'approved' and approved_at <> '' and sent_at = '' order by approved_at, id").fetchall():
        if (m["route"] == "email") != (way == "email") or box and m["kind"] not in kinds or way == "email" and m["person"] not in have:
            continue
        w = company._open(db, m["account_id"], today)
        c = message.case(w) if w else None
        d = db.execute("select decision, person from decisions where account_id = ?", (m["account_id"],)).fetchone()
        if not c or c["person_id"] != m["person"] or c["signal_id"] != m["signal_id"] or not d or d["decision"] != "approve" or d["person"] != m["person"]:
            continue
        p = w["line"]["person"]
        if {p["email"].lower(), slug(p["linkedin"]) or ""} - {""} & no or way == "linkedin" and not p["linkedin"]:
            continue
        fields = {**{f: "" for f in message.FIELDS}, **{f: t for f, t in json.loads(m["fields"]).items() if f in message.needed(c)}}
        if not message.check(fields, c)["stop"]:
            out.append({**_row(m, c, p, fields), "campaign": CFG["campaigns"].get(GROUP.get(m["kind"], ""), {}).get("name", "")})
    return out


def file(db, box: str = "", way: str = "email", today: dt.date | None = None) -> str:
    """The same people as a file for lemlist (Add leads, CSV). The headings are the names of its variables. Who gets no email has no address in it, so that nobody writes one by mistake."""
    rows, f = by_hand(db, box, way, today), io.StringIO()
    names = ["email", "firstName", "lastName", "companyName", "jobTitle", "linkedinUrl", *message.FIELDS, "campaign", "signalId", CFG["push"]["way_field"]]
    safe = lambda t: "'" + t if t[:1] in tuple("=+-@") else t                                  # a name must not become a formula in Excel
    w = csv.DictWriter(f, [n for n in names if way == "email" or n not in ("email", *message.CFG["email_fields"])], extrasaction="ignore")
    w.writeheader()
    w.writerows({k: safe(str(v or "")) for k, v in r.items()} for r in rows)
    return "\ufeff" + f.getvalue()


def taken(db, today: dt.date, ours: set) -> int:
    """Whom Pat imported himself: they stand in one of the campaigns of this tool, or in one that is not older than their texts. The other campaigns hold people from before."""
    inside, n = collections.defaultdict(list), 0
    for r in db.execute("select p.campaign_id, p.lead_id, lower(p.email) as email, p.linkedin, c.created_at from campaign_people p join campaigns c on c.id = p.campaign_id").fetchall():
        for k in {r["email"], slug(r["linkedin"]) or ""} - {""}:
            inside[k].append(r)
    for m in db.execute("select m.id, m.account_id, m.made_at, m.route, m.note, p.email, p.linkedin from messages m join people p on p.id = m.person where m.state = 'approved' and m.sent_at = ''").fetchall():
        if m["route"] == "email" and m["note"] != WAITS and not CFG["by_hand"]:            # he pressed Add to lemlist, so 'add' looks after this person
            continue
        there = [r for k in ((m["email"] or "").lower(), slug(m["linkedin"]) or "") if k for r in inside.get(k, [])]
        if r := next((r for r in there if r["campaign_id"] in ours or r["created_at"][:10] >= str(m["made_at"])[:10]), None):
            with db:
                db.execute("update messages set state = 'in lemlist', lead_id = ?, sent_at = ?, note = '' where id = ?", (r["lead_id"], today.isoformat(), m["id"]))
                db.execute("insert into placed(message_id, campaign_id, linkedin) values (?,?,0) on conflict (message_id) do update set campaign_id = excluded.campaign_id", (m["id"], r["campaign_id"]))
                talks.put(db, m["account_id"], "In sequence", today, "Imported into lemlist by hand")
            n += 1
    return n


def only_waits(db, api) -> set:
    """Emails of people whose only campaign is a paused one that blocks nobody (config/guard.json, 'idle'). Asked fresh, because Pat may have started it."""
    inside = {(p.get("email") or "").lower() for c in _all(api, "campaigns") if guard.idle(c) for p in api.get(f"v2/campaigns/{c['_id']}/export/leads", state="all", format="json")} - {""}
    others = {r["email"] for r in db.execute("select p.email, c.name, c.status from campaign_people p join campaigns c on c.id = p.campaign_id") if not guard.idle(r)} if inside else set()
    return inside - others


def _mails(have: dict, campaigns: dict, g: str) -> int:
    """How many emails the campaign of this box has. A box without its own campaign uses the steps of the one it goes into."""
    until = CFG["campaigns"].get(g, {}).get("until")
    return plans.mails(plans.of(have, until if until and campaigns.get(until) == campaigns.get(g) else g))


def add(db, api, campaigns: dict, today: dt.date) -> dict:
    from . import pusher
    made = set(pusher.live(db).values())                                               # there lemlist does the LinkedIn steps too
    n, shut, have = collections.Counter({"added": 0}), {}, plans.saved(db)
    planned = lambda g: _mails(have, campaigns, g)
    week = db.execute("select count(*) from messages where state in ('in lemlist', 'sending') and sent_at >= ?", ((today - dt.timedelta(days=6)).isoformat(),)).fetchone()[0]
    todo, known = db.execute("select * from messages where state = 'approved' and route = 'email' and approved_at <> '' and note <> ? order by approved_at, id", (WAITS,)).fetchall(), message.addresses(db)
    if none := [m["id"] for m in todo if m["person"] not in known]:                    # sent for an address that is gone, or never there: a new one needs a new click
        with db:
            db.executemany("update messages set note = ? where id = ? and state = 'approved'", [(WAITS, i) for i in none])
        n["no address yet"], todo = len(none), [m for m in todo if m["person"] in known]
    room = max(0, min(limits.most(CFG["per_run"]), limits.most(CFG["per_week"]) - week))
    if not todo or not room:
        return dict(n)
    waits = only_waits(db, api)
    stopped = {x["value"].strip().lower() for x in api.get("v2/unsubscribes/exports/variables", format="json")}
    for m in todo:
        group = GROUP.get(m["kind"], "")
        campaign = campaigns.get(group)
        if n["added"] >= room:
            break
        if group in shut:
            continue
        why = not_now(db, api, campaign, today, planned(group)) if campaign else "It has no number in LEMLIST_CAMPAIGNS"      # asked again for each person: Pat may change the campaign at any moment
        if why:
            shut[group] = f"{CFG['campaigns'].get(group, {}).get('name', 'No campaign for this signal')}: {why}"
            continue
        person, why = ready(db, m, stopped, today)
        if not person:
            n["not ready"] += 1
            if not why.startswith("wait: "):
                with db:
                    db.execute("update messages set state = 'needs pat', approved_at = '', problems = ? where id = ?", (json.dumps([why], ensure_ascii=False), m["id"]))
            continue
        with db:                                                                       # written down first: if this run dies, nobody is added a second time
            mine = db.execute("update messages set state = 'sending', sent_at = ? where id = ? and state = 'approved' and route = 'email'", (today.isoformat(), m["id"])).rowcount
        if not mine:                                                                   # Pat took it back or chose another way a moment ago
            continue
        try:
            a = api.add(campaign, person, person["email"].lower() in waits)
        except Unsure as e:
            with db:
                db.execute("update messages set note = ? where id = ?", (f"Look in lemlist if this person is there. No clear answer: {e}", m["id"]))
            return {**n, "not adding": ["no clear answer from lemlist"]}
        except ValueError as e:
            n["refused"] += 1
            with db:
                db.execute("update messages set state = 'needs pat', approved_at = '', sent_at = '', problems = ? where id = ?", (json.dumps([str(e)], ensure_ascii=False), m["id"]))
            continue
        n["added"] += 1
        kept = [f for f in message.CFG["email_fields"] if f in a and a[f] != person[f]]
        with db:
            db.execute("update messages set state = 'in lemlist', lead_id = ?, note = ? where id = ?", (a.get("_id", ""), "Read this one in lemlist before you launch it, the text there is different." if kept else "", m["id"]))
            db.execute("insert into placed(message_id, campaign_id, linkedin) values (?,?,?) on conflict (message_id) do update set campaign_id = excluded.campaign_id, linkedin = excluded.linkedin", (m["id"], campaign, int(campaign in made)))
            db.execute("insert or ignore into contacts(account_id, person, kind, what, source) values (?,?,?,?,?)", (m["account_id"], person["email"].lower(), "campaign", a.get("campaignName") or "Our campaign", guard.SOURCE))
            talks.put(db, m["account_id"], "In sequence", today, "Added to lemlist")
            company.refresh(db, m["account_id"], today)
    return {**n, **({"not adding": list(shut.values())} if shut else {})}


def _plain(text) -> str:
    """Only the words, so that another way to write a line break is no difference."""
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", str(text or ""))).split())


def _stop(db, m, stopped: set, today: dt.date) -> str:
    """'' when this person may still get the first email. A few days can lie between the press and the launch, when the campaign was not started yet."""
    if message.too_old(m["asked_at"], today):
        return "The campaign did not run for too many days after you pressed Add to lemlist. Read the texts in lemlist, and launch this person there if they still fit"
    d = db.execute("select decision, person from decisions where account_id = ?", (m["account_id"],)).fetchone()
    if not d or d["decision"] != "approve" or d["person"] != m["person"]:
        return "You said no to this person after you pressed Add to lemlist"
    if db.execute("select 1 from replies where account_id = ? and kind <> 'away' and at >= ?", (m["account_id"], str(m["approved_at"])[:10])).fetchone():
        return "Somebody at this company answered"
    if busy := db.execute("select kind from contacts where account_id = ? and kind in ('client', 'open deal', 'in talks')", (m["account_id"],)).fetchone():
        return f"This company is with us already: {busy['kind']}"
    if ask := db.execute("select what from contacts where account_id = ? and kind = 'ask first'", (m["account_id"],)).fetchone():
        return f"Ask first: {ask['what']}"
    talk = db.execute("select * from talks where account_id = ?", (m["account_id"],)).fetchone()
    if held := talks.holds(dict(talk) if talk else None, today):                        # Pat chose Never again, a meeting or a rest after he pressed the button
        return held[1]
    p = db.execute("select email, linkedin, may_write from people where id = ?", (m["person"],)).fetchone()
    if p:
        mine = {p["email"].lower(), slug(p["linkedin"]) or ""} - {""}
        no = {r[0].lower() for r in db.execute("select value from blocks")} | stopped | {slug(s) for s in stopped if "linkedin.com/in/" in s}
        if p["may_write"] == "no" or mine & no or "@" + p["email"].lower().split("@")[-1] in stopped:
            return "We must not write to this person"
    return ""


def _launch(db, api, m, campaigns: dict, stopped: set, today: dt.date, before: dict) -> tuple[str, str]:
    """One person. Everything is looked at once more, in lemlist too: from here on nobody reads the texts again. -> (done | wait | no, why)"""
    if m["note"] or not m["lead_id"]:
        return "no", m["note"] or "We don’t know which entry in lemlist this is. Launch this person there"
    if why := _stop(db, m, stopped, today):
        return "no", why
    lead = next((x for x in api.get("leads", id=m["lead_id"], version="v2") if x.get("_id") == m["lead_id"]), None)
    if not lead:
        return "no", "This person is not in lemlist any more"
    group = GROUP.get(m["kind"], "")
    campaign = (lead.get("campaign") or {}).get("id") or ""
    put = db.execute("select campaign_id from placed where message_id = ?", (m["id"],)).fetchone()
    if not campaign or campaign not in (campaigns.get(group), before.get(group), put and put[0]):        # who went in before the box got a new campaign stays in the old one
        return "no", "This person is in another campaign than the one of this box"
    if lead.get("isPaused"):
        return LAUNCH["LEAD_PAUSED"]
    has, given, fields = lead.get("variables") or {}, json.loads(m["given"]), json.loads(m["fields"])
    want = {f: fields.get(f, "") if f in message.needed(given) else "" for f in message.CFG["email_fields"]}
    if any(_plain(has.get(f)) != _plain(message.html(t)) for f, t in want.items()):
        return "no", "The text in lemlist is not the one you sent. Read it there, and launch this person if it is right"
    if why := not_now(db, api, campaign, today, _mails(plans.saved(db), campaigns, group)):
        return "wait", why
    if api.get(f"campaigns/{campaign}").get("status") != "running":
        return "wait", "The campaign does not run yet. Start it in lemlist, then the next hourly run launches this person"
    return api.launch(m["lead_id"])


def launch(db, api, campaigns: dict, today: dt.date, before: dict | None = None) -> dict:
    """Launches the people whom Pat sent with the button, and nobody else. Who can't be launched yet is tried again with every run."""
    todo = db.execute("select m.*, l.asked_at from launches l join messages m on m.id = l.message_id and m.approved_at = l.approved_at where l.state = 'asked' and m.state = 'in lemlist' order by l.asked_at, m.id").fetchall()
    if not todo or not CFG["send_launches"]:
        return {}
    n, stopped = collections.Counter({"launched": 0}), {x["value"].strip().lower() for x in api.get("v2/unsubscribes/exports/variables", format="json")}
    for m in todo:
        if n["launched"] >= limits.most(CFG["per_run"]):
            break
        try:
            state, say = _launch(db, api, m, campaigns, stopped, today, before or {})
        except (RuntimeError, AttributeError, TypeError, ValueError, requests.RequestException) as e:
            state, say = "wait", f"lemlist could not be read ({str(e)[:80] if isinstance(e, RuntimeError) else type(e).__name__})"
        n[{"done": "launched", "wait": "wait for their launch", "no": "not launched"}[state]] += 1
        with db:
            db.execute("update launches set state = ?, say = ?, done_at = " + ("current_timestamp" if state == "done" else "''") + " where message_id = ?", ("asked" if state == "wait" else state, say, m["id"]))
    return dict(n)


def where(db, api) -> int:
    """lemlist says 'already in other campaign' but not which one. We look once and write the name down, so Pat can decide. Only reads."""
    open_ = {}
    for m in db.execute("select m.id, m.problems, o.line from messages m join outreach o on o.account_id = m.account_id and o.person = m.person where m.state = 'needs pat'").fetchall():
        why, email = json.loads(m["problems"]), ((json.loads(m["line"]).get("person") or {}).get("email") or "").lower()
        if email and any(p.startswith("lemlist said no") and p.endswith("in other campaign") for p in why):
            open_[email] = (m["id"], why, [])
    if not open_:
        return 0
    for c in _all(api, "campaigns"):
        try:
            inside = {(p.get("email") or "").lower() for p in api.get(f"v2/campaigns/{c['_id']}/export/leads", state="all", format="json")}
        except Exception:                                                              # one campaign that can't be read must not stop the rest
            continue
        for email in inside & open_.keys():
            open_[email][2].append(f"{c.get('name')} ({c.get('status')})")
    with db:
        for i, why, names in open_.values():
            say = ": " + ", ".join(sorted(names)) if names else ". It was not found in any campaign that we can read"
            db.execute("update messages set problems = ? where id = ?", (json.dumps([p + say if p.endswith("in other campaign") else p for p in why], ensure_ascii=False), i))
    return len(open_)


def _texts(x) -> list[str]:
    """Every email text inside the steps of a campaign, in whatever shape lemlist sends them."""
    if isinstance(x, dict):
        return [x.get("message")] * (isinstance(x.get("message"), str) and x.get("type") == "email") + [t for v in x.values() for t in _texts(v)]
    return [t for v in x for t in _texts(v)] if isinstance(x, list) else []


def waits_of(api, campaign: str) -> list[int] | None:
    """The days between the emails as they are set in lemlist, for the comparison on Campaigns. Only reads."""
    try:
        return plans.in_lemlist(api.get(f"campaigns/{campaign}/sequences"))
    except (RuntimeError, AttributeError, ValueError, TypeError, requests.RequestException):
        return None


def _status(api, campaign: str) -> str:
    """draft, running, paused or ended, for the page Send."""
    try:
        return api.get(f"campaigns/{campaign}").get("status") or ""
    except (RuntimeError, AttributeError, ValueError, requests.RequestException):
        return ""


def signed(db, api) -> bool:
    """Pat's signature, as it stands under the emails of his running campaigns. It is the default for replies and for the picture on Messages. lemlist's API has no other place where it can be read.
    It is kept in our database and never in Git. What Pat saved by hand on the website stays."""
    own = {r["name"]: r["value"] for r in db.execute("select name, value from settings where name in ('signature', 'footer', 'signature_from', 'footer_from')")}
    if all(k in own and own.get(k + "_from") != "lemlist" for k in ("signature", "footer")):
        return False
    found = collections.Counter()
    for c in db.execute("select id from campaigns order by case status when 'running' then 0 else 1 end, created_at desc limit 15").fetchall():
        try:
            texts = _texts(api.get(f"campaigns/{c['id']}/sequences"))
        except (RuntimeError, AttributeError, ValueError, requests.RequestException):
            continue
        for t in texts:
            if tail := letter.under(t):
                found[tail] += 1
        if found:                                                                      # the newest running campaign that has one
            break
    if not found:
        return False
    sign = found.most_common(1)[0][0]
    with db:
        for k, v in (("signature", sign), ("footer", sign)):
            if k not in own or own.get(k + "_from") == "lemlist":
                for name, value in ((k, v), (k + "_from", "lemlist")):
                    db.execute("insert into settings(name, value) values (?, ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (name, value))
    return True


def free(db) -> int:
    """Refused only because of a campaign that blocks nobody by now: the texts are written fresh and the person gets another try."""
    names, n = {f"in other campaign: {name} (draft)" for name in guard.CFG["idle_drafts"]}, 0
    for m in db.execute("select id, problems from messages where state = 'needs pat'").fetchall():
        why = json.loads(m["problems"])
        if why and all(p.startswith("lemlist said no") and any(p.endswith(x) for x in names) for p in why):
            with db:
                n += db.execute("update messages set state = 'again', problems = '[]', approved_at = '', note = '', tries = 0 where id = ?", (m["id"],)).rowcount
    return n


def said_no(db) -> dict:
    """Why lemlist refused the people who now wait on Messages. Only the reason and how often, no address."""
    why = [p for m in db.execute("select problems from messages where state = 'needs pat'") for p in json.loads(m["problems"]) if p.startswith("lemlist said no")]
    return dict(collections.Counter(re.sub(r"[^\s\"'<>:,]+@[^\s\"'<>:,]+", "(address)", p) for p in why))


def run(db, today: dt.date | None = None, api=None, env=os.environ) -> dict:
    today, key = today or dt.date.today(), env.get("LEMLIST_API_KEY", "").strip()
    with db:
        rest = talks.tick(db, today)
    if not (api or key):
        return {"lemlist": "off, missing: LEMLIST_API_KEY", "now resting": rest}
    api, run_id, out = api or Door(guard.LEMLIST, auth=("", key)), store.start(db, "lemlist"), {"now resting": rest}
    try:
        out.update(answers(db, api, today))
        people = read_campaigns(db, api, dt.datetime.combine(today, dt.datetime.now(dt.timezone.utc).time()))
        if people:
            out["people in campaigns"] = people
        if people or not db.execute("select 1 from settings where name = 'signature'").fetchone():
            signed(db, api)
        from . import pusher
        if (n := taken(db, today, set(numbers(env.get("LEMLIST_CAMPAIGNS", "")).values()))):
            out["imported by hand"] = n
        if made := pusher.work(db, pusher.door(key), today) if key and not CFG["by_hand"] else {}:
            out["put into lemlist"] = made
        pusher.look(db, api)
        first = numbers(env.get("LEMLIST_CAMPAIGNS", ""))
        before, (campaigns, shared) = filled(first)[0], filled({**first, **pusher.live(db)})
        if CFG["on"] and campaigns:
            have, own = plans.saved(db), {c: g for g, c in campaigns.items() if g not in shared}
            seen = {c: not_now(db, api, c, today, plans.mails(plans.of(have, g))) or "ready" for c, g in own.items()}
            out["waits"] = {g: w for c, g in own.items() if (w := waits_of(api, c))}
            out["campaigns"], out["ids"] = {g: seen[c] for g, c in campaigns.items()}, campaigns
            out["runs"] = {g: s for g, c in campaigns.items() if (s := _status(api, c))}
            if shared:
                out["shared"] = shared
            company.update(db, today)                                           # an answer from a minute ago counts
            if CFG["by_hand"]:
                out["adding people"] = "off, Pat imports them himself"
            else:
                out.update(add(db, api, campaigns, today))
                out.update(launch(db, api, campaigns, today, before))
            if n := free(db):
                out["free again"] = n
            where(db, api)
        else:
            out["adding people"] = "off"
    except Exception as e:                                                             # the run stays open, so the website shows that it did not finish
        return {**out, "lemlist": f"failed: {str(e)[:160] if isinstance(e, RuntimeError) else type(e).__name__}"}
    store.finish(db, run_id, out)
    return out
