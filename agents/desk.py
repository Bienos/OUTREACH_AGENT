"""What the buttons on the pages Messages and Conversations do. Everything is saved in our own database. Nothing here talks to Pipedrive or anyone else, and only one button to lemlist: Put into lemlist makes a new draft there (agents/pusher.py)."""
import datetime as dt
import json
import os

from engine import company, dashboard, limits, ideas, letter, linkedin as waiting, message, plans, talks
from engine.text import day, slug

from . import closer, lemlist, pusher, store, watcher

MAX = 3000
WAITS = lemlist.WAITS


def _message(db, f) -> dict | None:
    m = db.execute("select * from messages where id = ?", (int(f["id"]) if f.get("id", "").isascii() and f.get("id", "").isdigit() else 0,)).fetchone()
    return m and dict(m)


def _changed(f, m) -> bool:
    """Somebody else changed the texts after this page was opened."""
    return f.get("made_at") != str(m["made_at"]) or f.get("state") != m["state"]


def save(db, f, today, approve=False) -> str:
    m = _message(db, f)
    if not m or m["state"] not in ("draft", "needs pat", "approved") or _changed(f, m):
        return "These texts have changed in the meantime."
    given, old = json.loads(m["given"]), json.loads(m["fields"])
    fields = {k: f.get(k, "" if k in f else old.get(k, "")).replace("\r\n", "\n").strip()[:MAX] for k in message.FIELDS}
    r = message.check(fields, given)
    have = message.addresses(db) if approve else {}
    if approve and message.too_old(m["made_at"], today, m["route"], m["person"] in have, have.get(m["person"], "")):
        return "Not approved. The texts are too old, let them be written again."
    if approve:
        d = db.execute("select d.decision, d.person from decisions d join outreach o on o.account_id = d.account_id and o.person = d.person where d.account_id = ?", (m["account_id"],)).fetchone()
        if not d or d["decision"] != "approve" or d["person"] != m["person"]:
            return "Not approved. First approve this person on the Outreach page."
        if db.execute("select state from outreach where account_id = ?", (m["account_id"],)).fetchone()[0] != "Ready":
            return "Not approved. The company is not Ready now."
    say, approve = ("Saved, but not approved. " + ". ".join(r["stop"][:4]) + ".", False) if approve and r["stop"] else ("", approve)
    problems = r["stop"] + r["look"] + ([p for p in json.loads(m["problems"]) if p.startswith(message.KEPT)] if fields == old else [])
    with db:
        db.execute("update messages set fields = ?, problems = ?, state = ?, approved_at = " + ("current_timestamp, note = ?" if approve else "''") + " where id = ?",
                   (json.dumps(fields, ensure_ascii=False), json.dumps(problems, ensure_ascii=False), "approved" if approve else "needs pat" if problems else "draft", *([WAITS if m["route"] == "email" and lemlist.CFG["wait_for_click"] else ""] if approve else []), m["id"]))
    return say


def approve(db, f, today) -> str:
    return save(db, f, today, True)


def accept(db, f, today) -> str:
    """One press for all texts in which the checks found only style. What they say was compared with the source before. until and n: what the page showed, as with Send."""
    rows = [dict(m) for m in db.execute("select id, made_at, state, fields, given, problems from messages where state = 'needs pat' and sent_at = '' order by id").fetchall()]
    rows = [m for m in rows if message.only_style(json.loads(m["fields"]), json.loads(m["given"]), json.loads(m["problems"]))]
    if any(str(m["made_at"]) > f.get("until", "") for m in rows) or f.get("n", "").isdigit() and len(rows) > int(f["n"]):
        return "New texts came in since you opened this page. Nothing was approved. Look again, then press the button."
    said = [approve(db, {"id": str(m["id"]), "made_at": str(m["made_at"]), "state": m["state"]}, today) for m in rows]
    return "" if "" in said else next(iter(said), "No texts are waiting for this here.")


def again(db, f, today) -> str:
    m = _message(db, f)
    if not m or m["state"] not in ("draft", "needs pat", "approved", "old") or m["sent_at"]:
        return "These texts can’t be written again."
    with db:
        db.execute("update messages set state = 'again', approved_at = '', tries = 0, note = ? where id = ?", (f.get("note", "")[:500], m["id"]))
    return ""


def push(db, f, today) -> str:
    """The button Send: one person, one campaign, all campaigns that are ready (boxes), or everyone who waits. They go into lemlist with the next run and are launched there.
    until and n: the newest approval or address and the number of people that the page showed. Somebody who came in after that was not seen, so nobody is sent. Who has no checked address yet stays."""
    if lemlist.CFG["by_hand"]:
        return "Nothing goes into lemlist from here now. Download the file and import it in lemlist."
    names = [x for x in (f.get("boxes") or f.get("box", "")).split(",") if x]
    box = [k for g in names for k in lemlist.CFG["campaigns"].get(g, {}).get("kinds", [])]
    if names and not all(g in lemlist.CFG["campaigns"] for g in names):
        return "This box does not exist."
    one, what = (f" and kind in ({','.join('?' * len(box))})", box) if box else ("", []) if f.get("all") else (" and id = ?", [(_message(db, f) or {}).get("id", 0)])
    with db:
        have = message.addresses(db)
        all_ = db.execute("select id, person, approved_at from messages where state = 'approved' and route = 'email' and note = ?" + one, (WAITS, *what)).fetchall()
        hold = message.on_hold(db)
        all_ = [m for m in all_ if m["id"] not in hold]
        who = [m for m in all_ if m["person"] in have]
        if all_ and not who:
            return "There is no checked email address yet. Bring it in on Lead database, then press Add to lemlist."
        if any(max(str(m["approved_at"]), have[m["person"]]) > f.get("until", "") for m in who) or f.get("n", "").isdigit() and len(who) > int(f["n"]):
            return "New people or new texts came in since you opened this page. Nobody was sent. Look again, then press Add to lemlist."
        for m in who:
            db.execute("update messages set note = '' where id = ?", (m["id"],))
            if lemlist.CFG["send_launches"]:
                db.execute("insert into launches(message_id, approved_at) values (?,?) on conflict (message_id) do update set approved_at = excluded.approved_at, state = 'asked', say = '', done_at = '', asked_at = current_timestamp", (m["id"], str(m["approved_at"])))
    return "" if who else "Nobody is waiting for this step here."


def plan(db, f, today) -> str:
    """The steps of a campaign, from the editor on Campaigns. It changes what the pages say, and nothing in lemlist or Linked Helper."""
    if f.get("box") not in lemlist.CFG["campaigns"]:
        return "This box does not exist."
    if f.get("standard"):
        plans.reset(db, f["box"], bool(f.get("all")))
        return ""
    try:
        given = json.loads(f.get("steps", "")[:4000])
    except ValueError:
        given = None
    return plans.save(db, f["box"], f.get("way", ""), given, bool(f.get("all")))


def into(db, f, today, api=None) -> str:
    """The button Put into lemlist: a new draft there with exactly the steps of this page. Without the key here the next hourly run does it."""
    if why := pusher.ask(db, f.get("box", ""), f.get("plan", "")):
        return why
    api = api or pusher.door(os.environ.get("LEMLIST_API_KEY", "").strip())
    return pusher.work(db, api, today).get(f["box"], "") if api else ""


def _idea(db, f):
    i = f.get("id", "")
    return db.execute("select * from ideas where id = ?", (int(i) if i.isascii() and i.isdigit() else 0,)).fetchone()


def idea_save(db, f, today) -> str:
    """The plan of a campaign from Pat's own words, as he left it on the page. From now on people can go in. Texts that are written already stay."""
    r = _idea(db, f)
    try:
        given = json.loads(f.get("plan", "")[:20000])
    except ValueError:
        given = None
    if not r or not isinstance(given, dict):
        return "This plan could not be read."
    p = ideas.clean(given, ideas.choices([json.loads(x[0]) for x in db.execute("select line from outreach")]))
    if stop := ideas.check(p)["stop"]:
        return "Not saved. " + ". ".join(stop[:4]) + "."
    with db:
        db.execute("update ideas set plan = ?, state = 'on' where id = ?", (json.dumps(p, ensure_ascii=False), r["id"]))
    return ""


def idea_take(db, f, today) -> str:
    """Puts the people whom Pat ticked into his campaign. It counts as his yes to them, and the Writer writes for them first. Nothing goes out: the texts wait for Send like all others."""
    r, n = _idea(db, f), 0
    if not r or r["state"] != "on":
        return "Save the plan first."
    who = [x.split("|", 1) for x in dict.fromkeys(f.get("who", "").split(",")) if "|" in x]
    if len(who) > limits.most(ideas.CFG["most"]):
        return f"{ideas.CFG['most']} people at most with one press."
    for a, p in who:
        line = db.execute("select line from outreach where account_id = ? and person = ?", (a, p)).fetchone()
        texts = [{"person": m["person"], "state": m["state"], "route": m["route"], "waits": m["note"] == WAITS, "changed": m["fields"] != m["first"]} for m in db.execute("select person, state, route, note, fields, first from messages where account_id = ?", (a,))]
        chosen = db.execute("select person, decision from decisions where account_id = ?", (a,)).fetchone()
        if not line or ideas.held(json.loads(line[0]), chosen, texts, db.execute("select idea_id, person from idea_people where account_id = ?", (a,)).fetchone(), r["id"]):
            continue                                                                   # it changed since the page was made
        if not (chosen and chosen["person"] == p and chosen["decision"] == "approve") and not closer.decide(db, a, p, "approve", "Put into a campaign of your own"):
            continue
        with db:
            db.execute("insert into idea_people(account_id, idea_id, person) values (?,?,?) on conflict (account_id) do update set idea_id = excluded.idea_id, person = excluded.person, at = current_timestamp", (a, r["id"], p))
            db.execute("update messages set state = 'again', approved_at = '', tries = 0, note = '' where account_id = ? and person = ? and state in ('draft', 'needs pat', 'approved', 'again')", (a, p))
        n += 1
    return "" if n else "Nobody was put in. Tick somebody, or load the page again: the list has changed in the meantime."


def idea_stop(db, f, today) -> str:
    """Nobody new goes in. Who has no texts of this campaign yet goes back to the normal texts. Written texts and sent emails stay as they are."""
    r = _idea(db, f)
    if not r:
        return "This campaign does not exist."
    has = {(m["account_id"], m["person"]) for m in db.execute("select account_id, person, given from messages where state not in ('again', 'old')") if json.loads(m["given"]).get("idea_id") == r["id"]}
    with db:
        db.execute("update ideas set state = 'off' where id = ?", (r["id"],))
        for p in db.execute("select account_id, person from idea_people where idea_id = ?", (r["id"],)).fetchall():
            if (p["account_id"], p["person"]) not in has:
                db.execute("delete from idea_people where account_id = ?", (p["account_id"],))
    return ""


def signature(db, f, today) -> str:
    """The signature under replies from Conversations, pasted once from an email that was sent."""
    with db:
        db.execute("insert into settings(name, value) values ('signature', ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (letter.signature(f.get("html", "")[:60000]),))
        db.execute("delete from settings where name = 'signature_from'")
    return ""


def approve_all(db, f, today) -> str:
    """Everyone who was open on the list when the button was drawn. Somebody whose line changed since then is left out."""
    n, asked = 0, [x.split("|", 1) for x in f.get("who", "").split(",") if "|" in x]
    for a, p in asked:
        r = db.execute("select o.state, d.decision from outreach o left join decisions d on d.account_id = o.account_id and d.person = o.person where o.account_id = ?", (a,)).fetchone()
        n += bool(r and r["state"] == "Ready" and not r["decision"] and closer.decide(db, a, p, "approve", ""))
    return "" if n else "Nobody is open here any more."


def footer(db, f, today) -> str:
    """What stands under every email in lemlist, with its fonts, links and logo. Only for the picture on Messages: lemlist adds its own."""
    with db:
        db.execute("insert into settings(name, value) values ('footer', ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (letter.signature(f.get("html", "")[:60000]),))
        db.execute("delete from settings where name = 'footer_from'")
    return ""


def back(db, f, today) -> str:
    """Takes an approval back, as long as nobody was added."""
    with db:
        n = db.execute("update messages set state = 'draft', approved_at = '', note = 'You took the approval back, so this one waits for you.' where id = ? and state = 'approved'", ((_message(db, f) or {}).get("id", 0),)).rowcount
    return "" if n else "Too late, this one is already on its way."


def linkedin(db, f, today) -> str:
    """Pat did a LinkedIn step, or gave the person to Linked Helper, and tells us."""
    m, step = _message(db, f), f.get("step", "")
    order = {"": 0, "helper": 1, "invited": 2, "written": 3, "written2": 4, "left": 5}
    if not m or step not in order or not step or order[step] <= order[m["linkedin"]] or (step == "written2" and m["linkedin"] != "written") or m["state"] not in ("approved", "in lemlist", "by hand") or (m["state"] == "approved" and m["route"] == "email"):
        return "This step is not possible now."
    with db:
        db.execute("update messages set linkedin = ? where id = ?", (step, m["id"]))
        db.execute("insert or ignore into linkedin_steps(message_id, step, at) values (?,?,?)", (m["id"], step, today.isoformat()))
        if step != "left":
            db.execute("insert or ignore into contacts(account_id, person, kind, date, what, source) values (?,?,?,?,?,?)", (m["account_id"], m["person"], "written", today.isoformat(), "LinkedIn, through Linked Helper" if "helper" in (step, m["linkedin"]) else "LinkedIn, by hand", "Messages page"))
        if m["state"] == "approved":
            db.execute("update messages set state = 'by hand', sent_at = ? where id = ?", (today.isoformat(), m["id"]))
            if step != "left":
                talks.put(db, m["account_id"], "In sequence", today, "Written to on LinkedIn")
    company.refresh(db, m["account_id"], today)
    return ""


def helper(db, f, today) -> str:
    """Gives one person or everyone who waits to Linked Helper. They count as written to from now on, so nobody does the step twice."""
    ids = [m["id"] for m in waiting.queue(db, today) if m["linkedin"] == "" and (f.get("all") or str(m["id"]) == f.get("id"))]
    for i in ids:
        linkedin(db, {"id": str(i), "step": "helper"}, today)
    return "" if ids else "Nobody is waiting for a LinkedIn step here."


def way(db, f, today) -> str:
    m = _message(db, f)
    if not m or _changed(f, m):
        return "These texts have changed in the meantime."
    return closer.set_way(db, m["account_id"], m["person"], f.get("way", ""))


def only_linkedin(db, f, today) -> str:
    """Pat's tool found no address for these people, so they get the LinkedIn messages only. The emails stay saved."""
    have, n = message.addresses(db), 0
    for m in db.execute("select account_id, person from messages where state = 'approved' and route = 'email'").fetchall():
        n += m["person"] not in have and not closer.set_way(db, m["account_id"], m["person"], "linkedin")
    return "" if n else "Nobody here can be reached on LinkedIn instead."


def settle(db, f, today) -> str:
    """lemlist gave no clear answer. Pat looked and says whether the person is there."""
    m = _message(db, f)
    if not m or m["state"] != "sending" or f.get("there") not in ("yes", "no"):
        return "Nothing to settle here."
    with db:
        if f["there"] == "yes":
            db.execute("update messages set state = 'in lemlist', note = '' where id = ?", (m["id"],))
            talks.put(db, m["account_id"], "In sequence", today, "Added to lemlist")
        else:
            db.execute("update messages set state = 'draft', approved_at = '', sent_at = '', note = '' where id = ?", (m["id"],))
    return ""


def reply(db, f, today) -> str:
    """Pat pasted the whole answer, corrected its kind, or is done with it."""
    r = db.execute("select * from replies where id = ?", (f.get("id", ""),)).fetchone()
    if not r:
        return "This answer is not here any more."
    text, kind = f.get("text", r["text"])[:20000], f.get("kind", "")
    if kind and kind not in talks.KINDS:
        return "This kind does not exist."
    by = "Pat" if kind and (kind != r["kind"] or r["kind_by"] == "Pat") else "rules"
    if by == "rules" and text.strip() and text != r["text"]:
        kind = talks.sort(text, True)
    kind = kind or r["kind"]
    with db:
        db.execute("update replies set text = ?, kind = ?, kind_by = ?, note = ?, state = ? where id = ?", (text, kind, by, f.get("note", r["note"])[:1000], "done" if f.get("done") else "open", r["id"]))
        if kind != r["kind"]:
            if kind != "stop":                                                         # the rules read it wrong, now or before the whole text was there
                lemlist.unstop(db, r)
            lemlist.took(db, r["account_id"], {**dict(r), "kind": kind}, today)
    if r["account_id"] and kind != r["kind"]:
        company.refresh(db, r["account_id"], today)
    return ""


def tick(db, f, today) -> str:
    """Pat is done with these answers, or takes the tick back. Only the list changes: the state of the company and lemlist stay as they are."""
    ids = [x for x in f.get("ids", "").split(",") if x][:200]
    to, note = ("open", "case when note = ? then '' else note end") if f.get("undo") else ("done", "case when note = '' then ? else note end")
    with db:
        n = db.execute(f"update replies set state = ?, note = {note} where id in ({','.join('?' * len(ids))})", (to, "Ticked off", *ids)).rowcount if ids else 0
    return "" if n else "These answers are not here any more."


def talk(db, f, today) -> str:
    a, state, at = f.get("account", ""), f.get("state", ""), f.get("next_at", "")
    if state == "free":                                                                # the date is here and Pat wants the company back in the normal list
        with db:
            db.execute("delete from talks where account_id = ?", (a,))
    elif at and not day(at):
        return "This is not a date."
    else:
        with db:
            if not talks.put(db, a, state, today, f.get("why", ""), at, "Pat"):
                return "This company or state does not exist."
    company.refresh(db, a, today)
    return ""


def meet(db, f, today) -> str:
    a, d = f.get("account", ""), f.get("day", "")
    if not day(d) or not db.execute("select 1 from accounts where id = ?", (a,)).fetchone():
        return "A meeting needs a company and a date."
    with db:
        db.execute("insert into meetings(account_id, person, name, day, clock) values (?,?,?,?,?)", (a, f.get("person", "")[:300], f.get("name", "")[:200], d, f.get("clock", "")[:40]))
        talks.put(db, a, "Meeting set", today, f.get("name", ""), d, "Pat")
    company.refresh(db, a, today)
    return ""


def met(db, f, today) -> str:
    m = db.execute("select * from meetings where id = ?", (int(f["id"]) if f.get("id", "").isascii() and f.get("id", "").isdigit() else 0,)).fetchone()
    state, nxt = f.get("state", ""), f.get("next_at", "")
    if not m or state not in ("booked", "held", "missed", "cancelled") or (nxt and not day(nxt)):
        return "This is not possible."
    with db:
        db.execute("update meetings set state = ?, notes = ?" + (", crm = 'asked'" if f.get("log") and (m["crm"] in ("", "asked") or m["crm"].startswith("failed")) else "") + " where id = ?", (state, f.get("notes", m["notes"])[:8000], m["id"]))
        if state != m["state"] or nxt:
            after = {"held": "After the meeting", "missed": "Talking", "cancelled": "Talking", "booked": "Meeting set"}[state]
            talks.put(db, m["account_id"], after, today, {"held": "Do what you agreed", "missed": "Nobody joined. Offer two new times", "cancelled": "Cancelled. Ask for a new time", "booked": m["name"]}[state], nxt or (m["day"] if state == "booked" else ""), "Pat", {"missed": 1, "cancelled": 1}.get(state))
    company.refresh(db, m["account_id"], today)
    return ""


def source(db, form: dict, today: dt.date) -> str:
    """The buttons on Searches: read a source in the next run, switch it off, or on again. What a person switched off stays off, the Watcher does not bring it back."""
    s = db.execute("select id, reader, active, last_at, last_state, read_count from sources where id = ?", (form.get("id", ""),)).fetchone()
    what = form.get("what", "")
    if not s:
        return "This source is not there any more."
    if what not in dashboard.buttons(s, dashboard.source_state(s["last_state"], s["last_at"], int(s["read_count"] or 0))[0]):
        return "That is not possible for this source now. Open the page again to see its state."
    with db:
        if what == "off":
            db.execute("update sources set active = 0, last_state = ? where id = ?", (watcher.BY_HAND, s["id"]))
        elif what == "on":
            db.execute("update sources set active = 1, last_state = '', last_at = null, fails = 0, next_at = '1970-01-01' where id = ?", (s["id"],))
        else:
            db.execute("update sources set next_at = '1970-01-01' where id = ?", (s["id"],))
    return ""


DO = {f.__name__: (f, page) for f, page in ((save, "/messages"), (approve, "/messages"), (accept, "/messages"), (again, "/messages"), (back, "/messages"), (push, "/messages"), (footer, "/messages"), (plan, "/sequences"), (into, "/sequences"), (idea_save, "/ideas"), (idea_take, "/ideas"), (idea_stop, "/ideas"), (signature, "/conversations"), (approve_all, "/outreach"), (linkedin, "/messages"), (helper, "/messages"), (way, "/messages"), (only_linkedin, "/messages"), (settle, "/messages"), (reply, "/conversations"), (tick, "/conversations"), (talk, "/conversations"), (meet, "/conversations"), (met, "/conversations"), (source, "/searches"))}


def act(db, form: dict, today: dt.date | None = None) -> tuple[str, str]:
    """-> (what went wrong or '', the page to go back to)"""
    do, page = DO.get(form.get("do", ""), (None, "/messages"))
    if form.get("from") == "/sequences" and page == "/messages":                        # the same buttons stand on Campaigns, and whoever presses one there stays there
        page = "/sequences"
    return (do(db, form, today or dt.date.today()) if do else "This button does not exist.", page)
