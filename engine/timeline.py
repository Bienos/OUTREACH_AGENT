"""Everything that happened with one company, on one line of time: signals, people, decisions, texts, messages, answers and meetings. What has its own date is read from its own table. What would be lost there, such as an old state, comes from 'history'."""
import collections
import datetime as dt

from . import company, topics
from .search import CFG
from .text import day


def _who(name: str) -> str:
    return CFG["who"].get(name, "The engine" if name else "")


def _points(x: str) -> float | None:
    try:
        return float(x)
    except ValueError:
        return None


def events(db, account_id: str) -> list[dict]:
    """-> the oldest first. at: date, or date and time. group: signals | contact | changes | people. was and now: what changed"""
    out, rows = [], lambda sql: [dict(r) for r in db.execute(sql, (account_id,))]
    add = lambda at, group, say, **k: out.append({"at": str(at)[:19], "group": group, "say": say, "text": "", "was": "", "now": "", "who": "", "person": "", "link": "", "topic": "", **k})
    about = topics.of(db, account_id)
    for s in rows("select id, signal, title, published, saved_at, source_id, link from signals where account_id = ?"):
        add(s["published"] if day(s["published"]) else s["saved_at"], "signals", s["signal"], text=s["title"], link=f"signals#s{s['id']}", topic=about.get(str(s["id"]), {}).get("name", ""), who="" if day(s["published"]) else "No date in the source. This is the day we found it.")
    sent = {w["id"]: w for w in rows("select w.id, w.person, w.name, w.way, w.subject, w.date, coalesce(k.person_id, '') as known from wrote w left join person_keys k on k.kind = 'email' and k.value = w.person and k.sure = 'yes' where w.account_id = ?")}
    for w in sent.values():
        add(w["date"], "contact", "Message on LinkedIn" if w["way"] == "LinkedIn" else "Email sent", text=w["subject"], person=w["known"], name=w["name"])
    for r in rows("select first, last, at, text, preview from replies where account_id = ?"):
        add(r["at"], "contact", "Answer", text=(r["text"] or r["preview"])[:400], name=f"{r['first']} {r['last']}".strip())
    for m in rows("select day, clock, name, state, person from meetings where account_id = ?"):
        add(m["day"], "contact", "Meeting", now=m["state"], text=m["clock"], person=m["person"], name=m["name"])
    for p in rows("select p.id, f.at, f.source from found_people f join people p on p.id = f.person_id where p.account_id = ?"):
        add(p["at"], "people", "Person found", person=p["id"])
    shown = None
    for h in rows("select id, at, what, row_id, field, was, now, who, person from history where account_id = ? order by id"):
        k, now, who = (h["what"], h["field"]), h["now"], _who(h["who"])
        if k == ("lines", "state"):
            add(h["at"], "changes", "New state", was=h["was"], now=now, who=who)
        elif k == ("lines", "score"):
            p = _points(now)
            if shown is None or p is None or abs(p - shown) >= CFG["points_step"]:
                add(h["at"], "changes", "Points", was="" if shown is None else f"{shown:g}", now="" if p is None else f"{p:g}", who=who)
                shown = p
        elif k == ("decisions", "decision"):
            add(h["at"], "changes", CFG["decisions"].get(now, now), person=h["person"], who=who)
        elif k == ("messages", "state") and now in CFG["messages"]:
            add(h["at"], "contact", CFG["messages"][now], person=h["person"], who=who)
        elif k == ("talks", "state"):
            add(h["at"], "changes", "Conversation", was=h["was"], now=now, who=who)
        elif k == ("signal_reviews", "answer"):
            add(h["at"], "signals", "Signal marked", now=now, link=f"signals#s{h['row_id']}", who=who)
        elif h["what"] in ("people", "accounts") and h["field"] in CFG["fields"]:
            add(h["at"], "people" if h["what"] == "people" else "changes", CFG["fields"][h["field"]], was="" if h["field"] == "account_id" else h["was"], now="" if h["field"] == "account_id" else now, person=h["person"], who=who)
        elif k == ("people", "email_state") and now in ("Verified", "Bounced"):
            add(h["at"], "people", "Email address checked" if now == "Verified" else "Email address bounced", person=h["person"])
        elif k == ("people", "forgotten"):
            add(h["at"], "people", "Somebody was forgotten on request", who=who)
        elif k == ("wrote", "sent") and h["row_id"] not in sent:                                  # lemlist does not show it any more
            add(h["at"], "contact", "Message on LinkedIn" if now == "LinkedIn" else "Email sent", person=h["person"])
    names = {r["id"]: f"{r['first']} {r['last']}".strip() for r in rows("select id, first, last from people where account_id = ?")}
    for e in out:
        known = names.get(e["person"], "")
        e["name"], e["person"] = e.get("name") or known or (e["person"].startswith("signal:") and "Somebody named in a signal") or "", e["person"] if known else ""
    return sorted(out, key=lambda e: e["at"])


def build(db, account_id: str, q: dict, today: dt.date | None = None) -> dict | None:
    """The page. q: show, one of the groups"""
    w = company._open(db, account_id, today or dt.date.today())
    if not w:
        return None
    all_ = events(db, account_id)
    show = q.get("show") if q.get("show") in CFG["groups"] else ""
    count, months = collections.Counter(e["group"] for e in all_), []
    for e in reversed([e for e in all_ if not show or e["group"] == show]):
        m = e["at"][:7]
        if not months or months[-1]["name"] != m:
            months.append({"name": m, "events": []})
        months[-1]["events"].append(e)
    began = db.execute("select min(at) from history where account_id = ?", (account_id,)).fetchone()[0]
    return {**company._head(w), "months": months, "all": len(all_), "groups": [(g, words, count[g]) for g, words in CFG["groups"].items() if count[g]], "began": str(began or "")[:10], "topics": [] if show and show != "signals" else topics.rows(db, account_id)}
