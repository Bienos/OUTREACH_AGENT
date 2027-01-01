"""Agent helper, the Pusher. It puts a campaign into lemlist exactly as it is built on the page Send: the emails, the LinkedIn steps, their days, and the fork after the invitation. Pat asked for it on 31 December 2026.
It works only after somebody pressed Put into lemlist. Each press makes one new draft. It never changes, starts, pauses or deletes a campaign, so a draft that broke off halfway stays there and the page says so.
At the end the draft is read back and compared with the plan, step by step. Only a draft that is the same counts, and people go into it as soon as it has a mailbox and a LinkedIn account to send from."""
import collections
import datetime as dt
import json
import re
import time

import requests

from engine import message, plans

from . import guard, lemlist, store

CFG = lemlist.CFG["push"]
STALE = 15                                                                              # minutes. A push that takes longer than this died on the way


class Door(guard.Api):
    """Three things can be made: a campaign, a step in it, and its senders. Nothing else goes out from here."""
    def make(self, path: str, body: dict) -> dict:
        if not re.fullmatch(r"campaigns|sequences/\w+/steps|campaigns/\w+/senders", path):
            raise ValueError(f"{path} is not allowed")
        for wait in (3, 10, None):
            time.sleep(0.15)
            try:
                r = self.s.request("POST", self.base + path, json=body, timeout=60, allow_redirects=False)
            except requests.RequestException as e:                                       # it may be there or not. The draft is given up, and the next press makes a new one
                raise RuntimeError(f"no clear answer ({type(e).__name__})")
            if r.status_code != 429 or wait is None:                                     # 429: lemlist did nothing, so asking again makes nothing twice
                break
            time.sleep(wait)
        if r.status_code != 200:
            raise RuntimeError(f"lemlist said no ({r.status_code}): {r.text[:160]}")
        return r.json()


# 1. the plan as a tree. After a fork in lemlist each side has its own steps until the end
def _step(kind: str, wait: int, mail: int = 0) -> dict:
    if kind == "sigBody":
        return {"type": "email", "delay": wait, "subject": "{{sigSubject}}" if mail == 1 else "", "message": CFG["email"].replace("{{text}}", "{{sigBody%d}}" % mail) + CFG["ending"]}
    return {"type": CFG["types"][kind], "delay": wait, **({"message": "{{" + kind + "}}"} if kind in message.CFG["linkedin_fields"] else {})}


def _fork(ask: dict, yes: list, no: list) -> dict:
    return {"type": "conditional", **ask, "yes": yes, "no": no}


def branch(steps: list) -> list[dict]:
    """The steps of one way, as lemlist needs them. lemlist looks for the yes to the invitation in the days before the next step. Who said yes gets the LinkedIn messages between the emails, everybody else only the rest."""
    rows, mails = [], 0
    for when, f, _ in steps:
        mails += plans.kind(f) == "sigBody"
        rows.append((plans.kind(f), plans.day(when), mails if plans.kind(f) == "sigBody" else 0))

    def line(rows, now: int) -> list[dict]:
        out = []
        for k, d, n in rows:
            out.append(_step(k, max(0, d - now), n))
            now = max(now, d)
        return out
    at = next((i for i, (k, *_) in enumerate(rows) if k == "liMessage"), None)
    if at is None:
        return line(rows, 1)
    before, rest = rows[:at], [r for r in rows[at + 1:] if r[1]]
    now = max([d for _, d, _ in before] or [1])
    most = CFG["accept_days"] if any(k == "sigBody" for k, *_ in rows) else CFG["accept_days_linkedin"]
    window = max(1, min(most, rest[0][1] - now - 1 if rest else most))
    first = now + CFG["message_after"]                                                   # lemlist goes on at once when they accept, so the message waits a little
    told = [("liMessage", first, 0)] + [("liMessage2", first + plans.KINDS["liMessage2"]["after_days"], 0)] * any(k == "liMessage2" for k, *_ in rows)
    ask = {"conditionKey": "linkedinInviteAccepted", "delayType": "within", "delay": window}
    return line(before, 1) + [_fork(ask, line(sorted(rest + told, key=lambda r: r[1]), now), line(rest, now + window))]


def tree(plan: dict) -> list[dict]:
    """The whole campaign. The way of each person decides which side they take: 'signalWay' goes into lemlist with them."""
    way = lambda w, yes, no: _fork({"conditionKey": "customLeadInfo", "customField": CFG["way_field"], "customOperator": "equal", "customValue": w, "delayType": "within", "delay": 0}, yes, no)
    return [way("both", branch(plan["both"]), [way("linkedin", branch(plan["linkedin"]), branch(plan["email"]))])]


BELOW = re.compile(r"\{\{\s*sigBody\d+\s*\}\}(?:\s|<br[^>]*>)*Best,(?:\s|<br[^>]*>)*(.+)", re.S)


def ending(api, campaigns: list[str]) -> str:
    """What stands below Best, in the emails of the first of these campaigns that has it: Pat's signature with the link to unsubscribe. So a new campaign ends like the one before, and the signature is never in Git. '' when none has one that every person can get."""
    lost = None
    for c in dict.fromkeys(campaigns):
        try:
            ends = [m[1].strip() for t in lemlist._texts(api.get(f"campaigns/{c}/sequences")) if (m := BELOW.search(t))]
        except (RuntimeError, requests.RequestException) as e:
            lost = e
            continue
        if good := [e for e in ends if "unsubscribeUrl" in _words({"message": e}) and not set(_words({"message": e})) - {"unsubscribeUrl", "signature"} and "{%" not in e]:
            return collections.Counter(good).most_common(1)[0][0]
    if lost:                                                                            # better no draft than one with another signature
        raise RuntimeError("lemlist did not show the signature of the campaign before")
    return ""


def signed(steps: list[dict], end: str) -> list[dict]:
    """The same steps, with this below each email."""
    return [{**s, **({"message": s["message"].removesuffix(CFG["ending"]) + end} if s["type"] == "email" else {}), **{k: signed(s[k], end) for k in ("yes", "no") if k in s}} for s in steps]


def count(steps: list[dict]) -> int:
    return sum(1 + count(s.get("yes", [])) + count(s.get("no", [])) for s in steps)


# 2. into lemlist, and back again to compare
def _sides(step: dict) -> tuple[str, str]:
    """-> (the sequence for yes, the one for everybody else)"""
    c = step.get("conditions") or []
    yes, no = [x["sequenceId"] for x in c if not x.get("fallback")], [x["sequenceId"] for x in c if x.get("fallback")]
    if len(yes) != 1 or len(no) != 1:
        raise RuntimeError("lemlist gave a fork without its two sides")
    return yes[0], no[0]


def _write(api, sequence: str, steps: list[dict]) -> None:
    for s in steps:
        made = api.make(f"sequences/{sequence}/steps", {k: v for k, v in s.items() if k not in ("yes", "no")})
        if s["type"] == "conditional":
            for side, inside in zip(_sides(made), (s["yes"], s["no"])):
                _write(api, side, inside)


def _words(s: dict) -> tuple:
    return tuple(re.findall(r"\{\{\s*(\w+)\s*\}\}", (s.get("subject") or "") + (s.get("message") or "")))


def differs(all_: dict, sequence: str, steps: list[dict], mails: dict) -> str:
    """'' when lemlist has exactly these steps, else the first difference. mails: filled with {step in lemlist: the number of the email}"""
    there = (all_.get(sequence) or {}).get("steps") or []
    if len(there) != len(steps):
        return f"lemlist has {len(there)} steps where the plan has {len(steps)}"
    for n, (s, t) in enumerate(zip(steps, there), 1):
        if t.get("type") != s["type"]:
            return f"Step {n} is {t.get('type')}, the plan says {s['type']}"
        if s["type"] == "conditional":
            c = (t.get("conditions") or [{}])[0]
            if c.get("key") != s["conditionKey"] or c.get("delay", s["delay"]) != s["delay"] or s.get("customValue") and s["customValue"] not in json.dumps(c):
                return f"The fork at step {n} asks something else"
            for side, inside in zip(_sides(t), (s["yes"], s["no"])):
                if why := differs(all_, side, inside, mails):
                    return why
            continue
        if (t.get("delay") or 0) != s["delay"]:
            return f"Step {n} waits {t.get('delay') or 0} days, the plan says {s['delay']}"
        if _words(t) != _words(s):
            return f"The text of step {n} is another one"
        if s["type"] == "email":
            mails[t.get("_id", "")] = int(re.search(r"sigBody(\d)", s["message"])[1])
    return ""


def _pool(x) -> list[dict]:
    x = x.get("data", x) if isinstance(x, dict) else {}
    return x.get("senders") or []


def _senders(api, campaign: str, like: str) -> None:
    """The same mailboxes as the campaign that this one follows. The LinkedIn account is chosen in lemlist."""
    if not like:
        return
    who = [{"userId": s["userId"], "channels": [{k: c[k] for k in ("type", "id", "alias") if c.get(k)} for c in s.get("channels") or [] if c.get("type") == "email"]} for s in _pool(api.get(f"campaigns/{like}/senders"))]
    if who := [s for s in who if s["channels"]]:
        api.make(f"campaigns/{campaign}/senders", {"senders": who})


def lacks(api, campaign: str, plan: dict) -> str:
    """'' when the campaign can send all its steps, else what is missing in lemlist. A person who goes in before that would stand still at the first LinkedIn step."""
    good = {c.get("type") for s in _pool(api.get(f"campaigns/{campaign}/senders")) for c in s.get("channels") or [] if not any(d.get("type") == "error" for d in c.get("diagnostics") or [])}
    need = {"email": "a mailbox", "linkedin": "your LinkedIn account"}
    miss = [say for k, say in need.items() if k not in good and any((plans.kind(f) == "sigBody") == (k == "email") for w in plan.values() for _, f, _ in w)]
    return f"Choose {' and '.join(miss)} under Senders in lemlist" if miss else ""


# 3. what the button and the hourly run do
def last(db) -> dict:
    """{box: its newest push}. 'old' is the campaign that takes the people until the newest one can. 'own': one push worked, so the box has its own steps."""
    out = {}
    for r in db.execute("select * from pushed order by id").fetchall():
        r = dict(r)
        out[r["box"]] = {**r, "plan": json.loads(r["plan"]), "old": r["live"] and r["campaign_id"] or out.get(r["box"], {}).get("old", ""), "own": r["state"] == "done" or out.get(r["box"], {}).get("own", False)}
    return out


def live(db) -> dict:
    """{box: campaign} for the boxes whose people go into a campaign that was made here."""
    return {g: r["old"] for g, r in last(db).items() if r["old"]}


def mails(db) -> dict:
    """{campaign: {step in lemlist: the number of the email}}: with LinkedIn steps between them lemlist counts them differently."""
    return {r["campaign_id"]: json.loads(r["steps"]) for r in db.execute("select campaign_id, steps from pushed where state = 'done'")}


def numbers(db) -> dict:
    """What the last lemlist run saw: which box uses which campaign."""
    r = db.execute("select numbers from runs where agent = 'lemlist' and ended is not null order by id desc limit 1").fetchone()
    return json.loads(r[0]) if r else {}


def plan_of(db, box: str) -> dict:
    """The steps of this box as the page shows them. A box without its own campaign shows those of the one it shares."""
    own = {**numbers(db).get("shared", {}), **{g: g for g, r in last(db).items() if r["own"]}}
    return plans.of(plans.saved(db), own.get(box, box))


def ask(db, box: str, seen: str) -> str:
    """The button. seen: the steps that the page showed. -> why not"""
    if box not in lemlist.CFG["campaigns"]:
        return "This campaign does not exist."
    if not CFG["on"] or lemlist.CFG["by_hand"]:
        return "Putting campaigns into lemlist is switched off."
    plan = plan_of(db, box)
    if seen != mark(plan):
        return "The steps changed since you opened this page. Nothing was put into lemlist. Look again, then press the button."
    with db:
        if db.execute(f"select 1 from pushed where box = ? and (state = 'asked' or state = 'busy' and asked_at > datetime('now', '-{STALE} minutes'))", (box,)).fetchone():
            return "This campaign is on its way into lemlist already."
        db.execute("insert into pushed(box, plan) values (?,?)", (box, json.dumps(plan, ensure_ascii=False)))
    return ""


def mark(plan: dict) -> str:
    """Short for: exactly these steps."""
    return json.dumps(plans_only(plan), separators=(",", ":"))


def plans_only(plan: dict) -> dict:
    return {w: [[when, f] for when, f, _ in plan[w]] for w in ("both", "email", "linkedin")}


def _one(db, api, r: dict, today: dt.date) -> str:
    """One campaign. -> what went wrong"""
    plan, cfg, ids = json.loads(r["plan"]), lemlist.CFG["campaigns"][r["box"]], numbers(db).get("ids", {})
    name = CFG["name"].replace("{box}", cfg["name"]).replace("{day}", f"{today.day} {today:%b %Y}").replace("{n}", str(r["id"]))
    steps, found = tree(plan), {}
    say = lambda **k: db.execute(f"update pushed set {', '.join(f'{c} = ?' for c in k)} where id = ?", (*k.values(), r["id"]))
    try:
        if end := ending(api, [ids[g] for g in (r["box"], *ids) if ids.get(g)]):         # its own campaign first, then any other
            steps = signed(steps, end)
        made = api.make("campaigns", {"name": name, "emoji": CFG["emoji"], "timezone": CFG["timezone"], "autoReview": False})
        with db:                                                                        # written down before anything else, so that a half-built draft can be found
            say(campaign_id=made["_id"], name=name)
        _write(api, made["sequenceId"], steps)
        if why := differs(api.get(f"campaigns/{made['_id']}/sequences"), made["sequenceId"], steps, found):
            raise RuntimeError(why)
    except (RuntimeError, KeyError, TypeError, AttributeError, ValueError, requests.RequestException) as e:
        why = str(e)[:200] if isinstance(e, RuntimeError) else type(e).__name__
        with db:
            say(state="failed", say=why, done_at=today.isoformat())
        there = db.execute("select name from pushed where id = ?", (r["id"],)).fetchone()[0]
        return f"It did not work: {why}. " + (f"A half-built draft “{there}” is in lemlist. Delete it there, then try again." if there else "Nothing is in lemlist. Try again.")
    try:
        _senders(api, made["_id"], ids.get(r["box"], ""))
        miss = lacks(api, made["_id"], plan)
    except (RuntimeError, KeyError, TypeError, AttributeError, ValueError, requests.RequestException):
        miss = "Choose who sends it under Senders in lemlist"
    have = plans.saved(db)
    if have.get(r["box"]) != plan:                                                      # from now on the box has its own campaign, so it keeps its own steps
        plans.keep(db, {**have, r["box"]: plan})
    with db:
        say(state="done", say=miss, steps=json.dumps(found), live="" if miss else "yes", done_at=today.isoformat())
    return ""


def work(db, api, today: dt.date) -> dict:
    """Everything that was asked for. The website does it at once when it has the key, else the next hourly run. -> {box: '' or what went wrong}"""
    out = {}
    with db:
        db.execute(f"update pushed set state = 'failed', say = 'It broke off on the way' where state = 'busy' and asked_at <= datetime('now', '-{STALE} minutes')")
    for r in db.execute("select * from pushed where state = 'asked' order by id").fetchall():
        with db:
            mine = db.execute("update pushed set state = 'busy', asked_at = current_timestamp where id = ? and state = 'asked'", (r["id"],)).rowcount
        if mine:
            out[r["box"]] = _one(db, api, dict(r), today)
    return out


def look(db, api) -> None:
    """Can the new campaigns send by now? From that moment on the people of the box go into them."""
    for r in last(db).values():
        if r["state"] == "done" and not r["live"]:
            try:
                miss = lacks(api, r["campaign_id"], r["plan"])
            except (RuntimeError, AttributeError, TypeError, ValueError, requests.RequestException):
                continue
            with db:
                db.execute("update pushed set live = ?, say = ? where id = ?", ("" if miss else "yes", miss, r["id"]))


def door(key: str):
    return Door(guard.LEMLIST, auth=("", key)) if key else None
