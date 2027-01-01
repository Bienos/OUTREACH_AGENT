"""Agent helper, the treg step. It looks for the email addresses of people who are Ready and have none. Our own database comes first: who has a checked address there is never looked for.
treg asks several services one after the other and checks what it finds. Only an address that it calls valid, and that belongs to the company, is saved. Each one costs about a cent, so the limits in config/treg.json hold.
Who is asked for is written down first, with the most it can cost. A run that breaks asks the same question with the same key, and treg does not charge twice for that."""
import collections
import concurrent.futures
import datetime as dt
import hashlib
import json
import os

import requests

from engine import company, enrich
from engine.text import domain

from . import clay, emails, store

CFG = json.loads((store.ROOT / "config" / "treg.json").read_text())
OPEN, LATER, FOUND, NONE = "asking", "later", "verified", "no address found"
NO_KEY = {401: "treg does not take the key. Look at TREG_TOKEN in Render, signal-engine.", 402: "treg has no money left. Add some on treg.to.", 403: "treg does not let us in. Look on treg.to if the account needs money or a new key."}
STAMP = "%Y-%m-%d %H:%M:%S"


class Stop(Exception):
    """Nobody else can be looked for now, and Pat has to know why."""


class Door:
    """One question and nothing else."""
    def __init__(self, token: str):
        self.s = requests.Session()
        self.s.headers.update({"X-Treg-Token": token})

    def find(self, who: dict, once: str) -> tuple[int, dict, dict]:
        """-> (status, the answer, its headers)"""
        r = self.s.post(CFG["address"], json=who, headers={"X-Treg-Route-Max-Cost": str(CFG["most_usd"]), "Idempotency-Key": once}, timeout=CFG["seconds"], allow_redirects=False)      # a redirect could carry the key to another site
        try:
            a = r.json()
        except ValueError:
            a = {}
        return r.status_code, a if isinstance(a, dict) else {}, r.headers


def door(env=os.environ) -> Door | None:
    """None without a key"""
    token = env.get("TREG_TOKEN", "").strip()
    return Door(token) if token else None


def _micro(usd: float) -> int:
    return round(usd * 1_000_000)


def spent(db, now: dt.datetime) -> float:
    """US dollars in this month. Somebody without an answer counts with the most it can cost."""
    return (db.execute("select sum(cost) from treg where at >= ?", (now.strftime("%Y-%m-01"),)).fetchone()[0] or 0) / 1_000_000


def dry(db) -> bool:
    last = [r[0] for r in db.execute("select state from treg where state not in (?, ?) order by at desc, person_id limit ?", (OPEN, LATER, CFG["empty"]))]
    return len(last) >= CFG["empty"] and FOUND not in last


def sites(db, account_id: str) -> list[str]:
    """Where the addresses of this company end, the surest first: what its people have whose address is checked, then its website."""
    n = collections.Counter(d for r in db.execute("select email from people where account_id = ? and email <> '' and email_state = 'Verified'", (account_id,)) if (d := domain(r[0])))
    web = domain((db.execute("select website from accounts where id = ?", (account_id,)).fetchone() or [""])[0] or "")
    return list(dict.fromkeys([*(d for d, _ in n.most_common()), *([web] if web else [])]))


def _house(d: str) -> str:
    """mail.northmoor.co.uk -> northmoor"""
    parts = [x for x in d.split(".")[:-1] if x not in ("co", "com", "org", "net", "ac", "gov")]
    return parts[-1] if parts and len(parts[-1]) > 3 else ""


def ours(mail: str, there: list[str]) -> bool:
    """The address is one of this company, and not of an employer from before. northmoor.co.uk and mail.northmoor.com are the same house as northmoor.com."""
    d = domain(mail)
    return bool(d) and any(d == s or d.endswith("." + s) or s.endswith("." + d) or _house(d) and _house(d) == _house(s) for s in there)


def who(db, now: dt.datetime) -> list[dict]:
    """Who is looked for, the nearest to an email first. Left out: who was asked for before, and who is with Clay right now."""
    first, old = set(enrich.CFG["email_first"]), (now - dt.timedelta(hours=CFG["again_hours"])).strftime(STAMP)
    gone = {r[0] for r in db.execute("select person_id from treg where state not in (?, ?) or (state = ? and at >= ?)", (OPEN, LATER, LATER, old))} | {r[0] for r in db.execute(f"select person_id from clay where state in ({', '.join('?' * len(clay.OPEN))})", clay.OPEN)}
    asked = {r["person_id"]: str(r["at"]) for r in db.execute("select person_id, at from treg where state = ?", (OPEN,))}
    by_linkedin = {(r["account_id"], r["person"]) for r in db.execute("select account_id, person from ways where way = 'linkedin'")}      # Pat chose it, so an address is no use
    texts = {r[0] for r in db.execute("select person from messages where state = 'approved' and route = 'email' and sent_at = ''")}
    out = []
    for x in emails.waiting(db):
        i = x["person"]["contact_id"]
        p = db.execute("select id, account_id, first, last, linkedin, country from people where id = ?", (i,)).fetchone()      # somebody whom only a signal names has no row yet
        if p and i not in gone and (x["account_id"], i) not in by_linkedin and p["country"] in first and p["first"] and p["last"]:
            out.append({**dict(p), "account_id": x["account_id"], "at": asked.get(i, "")})
    return sorted(out, key=lambda p: (not p["at"], p["id"] not in texts))


def _close(db, i: str, state: str, cost: int, at: str) -> None:
    with db:
        db.execute("update treg set state = ?, cost = ?, at = ? where person_id = ?", (state, cost, at, i))


def _ask(api, p: dict) -> tuple[int, dict, dict] | None:
    """The question for one person, without the database, because several are asked at the same time. None: no answer came."""
    ask = {"full_name": f"{p['first']} {p['last']}", "domain": p["there"][0], **({"linkedin_url": p["linkedin"]} if "/in/" in (p["linkedin"] or "") else {})}
    try:
        return api.find(ask, hashlib.sha256(f"{p['id']}|{p['at']}".encode()).hexdigest())      # no name and no number of ours goes along
    except requests.RequestException:
        return None


def _read(db, p: dict, answer: tuple[int, dict, dict] | None) -> tuple[str, int | None]:
    """-> (what came out, what it cost in millionths of a dollar, None when nobody knows yet)"""
    if not answer:
        return OPEN, None
    (status, a, head), there = answer, p["there"]
    paid = str(head.get("X-Treg-Original-Cost-Micro") or head.get("X-Treg-Cost-Micro") or "")
    cost = int(paid) if paid.isdecimal() else 0
    if status == 200:
        out, route = a.get("output") or {}, a.get("_treg") or {}
        cost = cost or (route.get("charged_micro") if type(route.get("charged_micro")) is int else 0)
        mail = str(out.get("email") or "").strip().lower()
        if not mail:
            return NONE, cost
        if str((route.get("verification") or {}).get("verdict")) != "valid":
            return "not sure", cost
        if not ours(mail, there):
            return "at another company", cost
        emails._save(db, [{"id": p["id"], "account": p["account_id"], "linkedin": p["linkedin"], "email": mail, "state": "Verified"}])      # it leaves out who must not be written to, and an address that bounced
        kept = db.execute("select 1 from people where id = ? and email_state = 'Verified' and lower(email) = ?", (p["id"], mail)).fetchone()
        return FOUND if kept else "must not be used", cost
    if status in (202, 409):                                                                     # still at work
        return OPEN, None
    if status == 402 and "route_max_cost" in json.dumps(a):                                       # the word stands deeper in some answers
        return "too expensive", cost
    if status in NO_KEY:
        raise Stop(NO_KEY[status])
    if status == 451:
        return "does not want to be found", cost
    if status == 404:
        return NONE, cost
    if status == 410 or status == 424:                                                           # paid perhaps, and the answer is gone
        return "no answer", cost or _micro(CFG["most_usd"])
    if status == 429 or status >= 500:
        return LATER, 0
    return "not taken", cost


def _tell(db, now: dt.datetime, stop: str = "") -> None:
    """The sentences for the page Lead database"""
    n = collections.Counter({r[0]: int(r[1]) for r in db.execute("select state, count(*) from treg where state <> ? group by state", (LATER,))})
    say = stop + " " if stop else ""
    say += f"{sum(n.values()):,} people were looked for so far. " + "".join(f"{k:,}: {s}. " for s, k in sorted(n.items(), key=lambda x: (x[0] != FOUND, -x[1]))) + f"This month it cost {spent(db, now):.2f} of {CFG['month_usd']:.2f} dollars."
    if slow := dry(db):
        say += f" The last {CFG['empty']} brought no address, so only one person goes each day until it works again."
    with db:
        db.execute("insert into settings(name, value) values ('treg', ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (json.dumps({"state": "look" if stop or slow else "good", "say": say}, ensure_ascii=False),))


def run(db, api=None, env=os.environ, now: dt.datetime | None = None, today: dt.date | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    api = api or door(env)
    if not CFG["on"] or not api:
        return {"treg": "off, TREG_TOKEN is missing" if CFG["on"] else "off"}
    stamp, old, n = now.strftime(STAMP), (now - dt.timedelta(hours=CFG["again_hours"])).strftime(STAMP), collections.Counter()
    with db:                                                                                      # treg has forgotten the question by now. What it can have cost stays counted
        db.execute("update treg set state = 'no answer' where state = ? and at < ?", (OPEN, old))
    line = who(db, now)
    if not line:
        return {"treg": "nobody to look for"}
    room = (1 if dry(db) else CFG["per_day"]) - db.execute("select count(*) from treg where at >= ? and state not in (?, ?)", (now.strftime("%Y-%m-%d"), LATER, OPEN)).fetchone()[0]
    run_id, touched, bad, stop, most = store.start(db, "treg"), set(), 0, "", _micro(CFG["most_usd"])
    go, miss, at_once = [], 0, CFG["at_once"]
    for p in line:
        p["there"] = sites(db, p["account_id"])
        if not p["there"]:                                                                        # then nobody could say if the address is from there
            n["no website"] += 1
        elif len(go) < room:
            go.append(p)
        else:
            n["wait for tomorrow"] += 1
    for k in range(0, len(go), at_once):
        some = []
        for j, p in enumerate(go[k:k + at_once], k):
            p["new"] = not p["at"]
            if p["new"]:
                if _micro(spent(db, now)) + most > _micro(CFG["month_usd"]):
                    n["the money for this month is used"] = 1
                    break
                p["at"] = (now + dt.timedelta(seconds=j)).strftime(STAMP)                           # one second apart, so that the order stays known (dry)
                with db:
                    db.execute("insert into treg(person_id, state, cost, at) values (?,?,?,?) on conflict (person_id) do update set state = excluded.state, cost = excluded.cost, at = excluded.at", (p["id"], OPEN, most, p["at"]))
            some.append(p)
        with concurrent.futures.ThreadPoolExecutor(at_once) as pool:
            answers = list(pool.map(lambda p: _ask(api, p), some))
        for p, answer in zip(some, answers):
            try:
                state, cost = _read(db, p, answer)
            except Stop as e:
                stop = str(e)
                if p["new"]:                                                                      # nothing was asked, so it was free
                    with db:
                        db.execute("delete from treg where person_id = ?", (p["id"],))
                continue                                                                          # the others of this round may have an answer
            if state != OPEN:
                _close(db, p["id"], state, cost, p["at"] if state != LATER else stamp)
            if state == FOUND:
                touched.add(p["account_id"])
            n[state] += 1
            bad = bad + 1 if state in (OPEN, LATER) else 0
            miss = 0 if state == FOUND else miss + (state not in (OPEN, LATER))
        if bad >= CFG["fails"]:
            n["treg does not answer"] = 1
        if miss >= CFG["empty"]:
            n["nothing found, so it stops"] = 1
        if stop or n["treg does not answer"] or n["nothing found, so it stops"] or n["the money for this month is used"]:
            break
    for a in sorted(touched):                                                                     # so that they can be sent in this run already
        company.refresh(db, a, today)
    if stop:
        n["stopped"] = 1
    _tell(db, now, stop)
    store.finish(db, run_id, dict(n))
    return {**n, **({"why": stop} if stop else {})}


def about(db) -> dict:
    """For the page Lead database. The website does not have the key, so it knows only what the engine wrote down."""
    r = db.execute("select value, at from settings where name = 'treg'").fetchone()
    return {**(json.loads(r["value"]) if r else {"state": "", "say": ""}), "at": str(r["at"]) if r else "", "per_day": CFG["per_day"], "on": CFG["on"]}
