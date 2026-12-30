"""Contact so far, as somebody needs it before the next step: one block per person, how many touches they had, what each message said and asked, and what came back. Only from what lemlist told us, no AI."""
import collections
import datetime as dt
import json
import re

from . import talks
from .text import day, plain, slug

END = re.compile(r"(?<=[.!?])\s+(?=[\"“‘'(]?[^\Wa-z_])")                                                         # a new sentence starts with a large letter or a number
CLOSED = {"paused": "The campaign is paused", "ended": "The campaign is over", "errors": "The campaign stands still in lemlist"}


def said(text: str) -> tuple[str, str]:
    """-> (what it was about, what we asked): the first sentence and the last question, word for word."""
    lines = END.split(talks.gist(text, 6000)) if (text or "").strip() else []
    lines = [x.strip() for x in lines if x.strip()]
    asked = next((x for x in reversed(lines) if x.endswith("?")), "")
    about = lines[0] if lines and lines[0] != asked else ""
    return about, asked


def many(n: int, one: str, more: str = "") -> str:
    return f"{n} {one if n == 1 else more or one + 's'}"


def standing(c: dict) -> tuple[str, str]:
    """-> (where this person stands in this campaign, the colour of the mark)"""
    sent, all_ = c["reached"], c["all"]
    of = f"{sent} of {all_}" if all_ else str(sent)
    if c["result"] == "meeting":
        return "Booked a meeting", "good"
    if c["result"] == "stopped" or any(a["kind"] == "Stop" for a in c["answers"]):
        return "Asked us to stop", "look"
    if c["result"] == "bounced":
        return "The email came back", "look"
    if c["result"] == "answered" or any(a["kind"] != "Out of office" for a in c["answers"]):                         # an automatic reply is no answer
        return "Answered", "good"
    if all_ and sent >= all_:
        return f"All {all_} sent, no answer" if all_ > 1 else "Sent, no answer", "off"
    if c["paused"]:
        return f"Paused after {of}", "off"
    if c["status"] in CLOSED:
        return f"{CLOSED[c['status']]}, {of} sent", "off"
    return f"{of} sent, no answer yet", "now"


def load(db, ids: list[str]) -> dict:
    """What the company page needs next to 'wrote'. ids: the company and its other entries."""
    some = ", ".join("?" * len(ids))
    rows = lambda sql: [dict(r) for r in db.execute(sql, ids)]
    inside = f"select t.campaign_id from touches t join wrote w on w.id = t.id where w.account_id in ({some})"
    return {"touches": {r["id"]: r for r in rows(f"select t.*, l.text, case when l.id is null then 0 else 1 end as read from touches t left join letters l on l.id = t.id where t.id in (select id from wrote where account_id in ({some}))")},
            "plans": {r["campaign_id"]: json.loads(r["steps"]) for r in rows(f"select * from plans where campaign_id in ({inside})")},
            "status": {r["id"]: r["status"] for r in rows(f"select id, status from campaigns where id in ({inside})")},
            "leads": {(r["campaign_id"], r["lead_id"]): r for r in rows(f"select campaign_id, lead_id, result, events from campaign_people where lead_id in (select t.lead_id from touches t join wrote w on w.id = t.id where w.account_id in ({some}))")},
            "replies": rows(f"select * from replies where account_id in ({some}) order by at desc")}


def _opened(lead: dict | None) -> dict[str, str]:
    """{message: the day it was opened first}. An event names only its step, the messages of the same step belong to it."""
    events = json.loads(lead["events"]) if lead else []
    first = {}
    for e in events:
        if e["what"] in ("opened", "clicked") and e["step"]:
            first[e["step"]] = min(first.get(e["step"], "9"), e["at"][:10])
    return {e["_id"]: first[e["step"]] for e in events if e["what"] == "sent" and e["step"] in first}


def build(w: dict, today: dt.date) -> dict:
    """-> {people, other, sum}. w: a company as engine/company.py opens it, with 'wrote' and 'more' (see load)"""
    more = w["more"]
    known = {k: p for p in reversed(w["everyone"]) for k in (p["id"], (p.get("email") or "").lower(), plain(f"{p['first']} {p['last']}")) if k}
    told = {(c["person"].lower(), c["date"]) for c in w["contacts"] if c["kind"] == "written"}
    sent = [{**m, **{k: v for k, v in more["touches"].get(m["id"], {"contact_id": "", "campaign_id": "", "lead_id": "", "step": "", "paused": 0, "text": "", "read": 0}).items()}} for m in w["wrote"] if (m["person"], m["date"]) in told]      # not the ones that work_out left out
    names_ = {m["person"]: m for m in reversed(w["wrote"]) if m["person"] and m["name"]}

    def who(person: str) -> dict:
        p = known.get(person) or known.get(person.lower()) or known.get(plain(person))
        m = names_.get(person.lower(), {"name": "", "title": ""})
        p = p or known.get(plain(m["name"]))                                                                        # an older address of somebody we know
        if p:
            return {"id": p["id"], "name": f"{p['first']} {p['last']}".strip(), "title": p["title"] or m["title"], "face": p.get("face", ""), "profile": slug(p.get("linkedin") or ""), "stop": bool(p.get("stop"))}
        return {"id": "", "name": m["name"] or person, "title": m["title"], "face": "", "profile": "", "stop": False}

    blocks, keys = {}, {}
    for m in sent:
        p = who(m["person"] or m["name"])
        k = p["id"] or keys.get(m["contact_id"]) or plain(p["name"]) or m["person"]                                 # one person with two addresses is one block
        if m["contact_id"]:
            k = keys.setdefault(m["contact_id"], k)
        b = blocks.setdefault(k, {**p, "name": p["name"] or "Somebody there", "title": p["title"] or m["title"], "mails": set(), "campaigns": {}, "last": ""})
        b["mails"].add(m["person"])
        b["last"] = max(b["last"], m["date"])
        b["campaigns"].setdefault(m["campaign_id"] or m["campaign"], []).append(m)

    used = set()
    for b in blocks.values():
        answers = [r for r in more["replies"] if (r["email"] or "-").lower() in b["mails"] or (b["profile"] and slug(r["linkedin"] or "") == b["profile"]) or plain(f"{r['first']} {r['last']}") == plain(b["name"])]
        used |= {r["id"] for r in answers}
        groups = []
        for c, ms in b["campaigns"].items():
            ms = sorted(ms, key=lambda m: (m["date"], m["id"]))
            plan = more["plans"].get(c) or []
            place = {i: n for n, i in enumerate(plan, 1)}
            sure = bool(plan) and all(m["step"] in place for m in ms)                                               # a campaign whose steps were changed since: count what went out, and say no total
            ms = sorted(ms, key=lambda m: (m["date"], place.get(m["step"], 0), m["id"]))
            lead = more["leads"].get((c, ms[-1]["lead_id"]))
            opened, rows = _opened(lead), []
            for n, m in enumerate(ms, 1):
                about, asked = said(m["text"])
                subject = re.sub(r"^((re|fwd?|aw|sv|odp)\s*:\s*)+", "", m["subject"], flags=re.I)
                rows.append({"n": place[m["step"]] if sure else n, "date": m["date"], "way": m["way"], "about": about, "asked": asked, "text": m["text"] or "", "read": bool(m["read"]), "subject": subject, "opened": opened.get(m["id"], "")})
            g = {"name": ms[0]["campaign"], "sender": ms[-1]["sender"], "subject": next((r["subject"] for r in rows if r["subject"]), ""), "all": len(plan) if sure else 0, "reached": max(r["n"] for r in rows), "sent": {r["n"] for r in rows},
                 "status": more["status"].get(c, ""), "result": lead["result"] if lead else "", "paused": bool(ms[-1]["paused"]), "last": ms[-1]["date"], "rows": rows[::-1], "answers": []}
            for r in rows:
                r["other"] = r["subject"] if r["subject"] != g["subject"] else ""
            groups.append(g)
        groups.sort(key=lambda g: g["last"], reverse=True)
        for r in answers:                                                                                           # an answer stands above the message it came after
            g = next((g for g in groups if g["name"] and g["name"] == r["campaign"]), None) or next((g for g in groups if g["rows"][-1]["date"] <= str(r["at"])[:10]), groups[0])
            g["answers"].append({"date": str(r["at"])[:10], "text": talks.gist(r["text"] or r["preview"] or "", 400), "kind": talks.KINDS[r["kind"]]["name"] if r["kind"] in talks.KINDS else ""})
        for g in groups:
            g["say"], g["tone"] = standing(g)
        b["campaigns"], b["answered"] = groups, any(g["tone"] == "good" or g["say"].startswith("Asked") for g in groups)
        del b["mails"]

    people = sorted(blocks.values(), key=lambda b: (b["answered"], b["last"]), reverse=True)
    inside, days = {(b["id"] or b["name"], g["name"]) for b in people for g in b["campaigns"]}, {m["date"] for m in sent}
    seen, other = {(m["person"], m["date"]) for m in sent}, {}
    for c in w["contacts"]:
        p = who(c["person"]) if c["person"] else {"id": "", "name": "", "title": ""}
        say, what, name = c["say"], c["what"], p["name"]
        if c["kind"] == "written":
            if (c["person"].lower(), c["date"]) in seen or not c["person"] and c["date"] in days:                   # told above, with more about it
                continue
            say, what = f"We wrote to {name or 'somebody there'}", what or "Our records " + ("do not say who wrote or about what." if name else "do not say who wrote, or to whom.")
        elif c["kind"] == "campaign" and name:
            if (p["id"] or name, c["what"]) in inside:
                continue
            say = f"{name} is in a campaign, nothing sent yet" if w["wrote"] or more["plans"] else f"{name} is in a campaign"
        row = {"id": p["id"], "say": say, "title": p["title"], "what": what, "date": c["date"], "link": c["link"]}
        other[tuple(row.values())] = row                                                                            # the same line under both entries of a company is one line
    return {"people": people, "other": sorted(other.values(), key=lambda x: x["date"], reverse=True), "sum": _sum(people, sent, today), "used": used}


def _sum(people: list[dict], sent: list[dict], today: dt.date) -> str:
    """The whole contact in one or two sentences."""
    if not sent:
        return ""
    ways, last, answered = collections.Counter(m["way"] for m in sent), max(m["date"] for m in sent), [b["name"] for b in people if b["answered"]]
    what = " and ".join(many(n, {"Email": "email", "LinkedIn": "LinkedIn message"}[w]) for w, n in sorted(ways.items()))
    ago = (today - day(last)).days
    when = "today" if ago <= 0 else "yesterday" if ago == 1 else f"{ago} days ago"
    return f"{what} to {many(len(people), 'person', 'people')} in the last 90 days, the last one {when}. " + (f"{' and '.join(answered)} answered." if answered else "Nobody answered yet.")


def only(t: dict, i: str) -> dict:
    """The same for one person."""
    return {"people": [b for b in t["people"] if b["id"] == i], "other": [x for x in t["other"] if x["id"] == i]}
