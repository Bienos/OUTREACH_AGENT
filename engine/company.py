"""One company with everything the pages show, and the saved line per company for the list. Database rows become the form that outreach.build and score.reason expect. The pages take their numbers only from here."""
import base64
import collections
import datetime as dt
import json
import pathlib
import re
import urllib.parse as up

from . import committee, enrich, ideas, import_sheets, linkedin, outreach, people, persons, same, score, talks, touched, touches
from .dashboard import program, trust
from .text import brand, day, domain, first_link, key, plain, slug

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "company.json").read_text())
STATES = [*outreach.ORDER, *CFG["no_line"]]
NO_SITE = ("We don't know the website of the company, so nobody can tell which one it is", "We don't know the website of the company yet, and the page leads to none that carries its name")          # the Checker asks again when the website is there
UNSEEN = "Source not opened"                                                         # the site did not let us in, see unseen_days in config/scoring.json
WRONG = {"wrong company", "not a real reason"}
NOT_CHECKED = "Check Pipedrive and lemlist: client, open deal or already written to"
TECH = [(t, re.compile(rf"(?<![\w.]){re.escape(t)}(?![\w#+])", 0 if re.fullmatch(r"[A-Z][A-Za-z]+|[A-Z/0-9]+", t) else re.I)) for t in CFG["technologies"]]
SIGNALS = """select s.id, s.account_id, s.signal, s.title, s.body, s.proof, s.link, s.published, s.source_id, s.how, s.sure as matched, s.fits as own_fits, s.saved_at,
  d.category, d.text, d.means, d.proof as checked, d.can_use, d.fits, d.country, d.person, d.title as person_title, d.sure as person_sure, d.why, d.linkedin, d.email, d.ask, d.offer, d.watch,
  src.reader, src.every_hours, src.account_id as own_page, c.state as page, c.at as page_at, c.note as page_note, c.tries as page_tries, o.at as open_at, r.answer, f.company_country, gr.grade
  from signals s left join signal_details d on d.signal_id = s.id and d.account_id = s.account_id left join checks c on c.signal_id = s.id left join still_open o on o.signal_id = s.id left join signal_reviews r on r.signal_id = s.id left join finds f on f.id = s.find_id left join grades gr on gr.find_id = s.find_id left join sources src on src.id = s.source_id"""

PEOPLE = "(select p.*, coalesce(f.source, '') as found, coalesce(f.link, '') as found_at, coalesce(f.headline, '') as headline, coalesce(f.about, '') as about, coalesce(f.words, '') as found_words from people p left join found_people f on f.person_id = p.id) as who"      # the lead database and the people that the button brought


def web(url: str) -> str:
    """Only http and https may be opened."""
    url = (url or "").strip()
    url = url if re.fullmatch(r"https?://\S+", url, re.I) else first_link(url)
    return url if up.urlparse(url).hostname else ""


def signal(r) -> dict:
    """A database row -> the form of engine/score.py and engine/outreach.py. Empty stays empty."""
    r, own, today = dict(r), r["source_id"] is not None, dt.date.today()
    t = lambda f: r[f] or ""
    if own:
        proof, use, fits = score.PROFILE if r["reader"] == "chiefs" else "Page opened", "Yes", t("own_fits").capitalize()
    else:
        proof, use, fits = t("checked") or "Not opened yet", t("can_use"), t("fits")
    sure = trust(own, r["matched"], r["page"] or "waiting")                                                          # the same words as on the dashboard
    if sure == "ok" or t("answer") == "right":                                                                       # the source or the page names the company, or a person has read it
        proof, use = score.PROFILE if own and proof == score.PROFILE else "Page opened", "Yes" if use.startswith(("Check the company", "Open the link")) else use
    elif sure == "read":
        proof, use = "Not opened yet", "Check the company first" if use in ("", "Yes") else use
    if own and use == "Yes" and outreach.closed(r["signal"], t("body"), today):
        use = "Closed"
    date = day(t("published"))
    if proof == "Not opened yet" and sure != "ok" and t("page") in ("said no", "no answer") and (not own or r["matched"] != "check") and r["signal"] not in outreach.TENDERS and date and 0 <= (today - date).days <= score.CFG["unseen_days"]:
        proof, use = UNSEEN, "Yes" if use == "" or use.startswith(("Check the company", "Open the link")) else use
    final = t("page") in ("said no", "gone") or t("page") == "not named" and t("page_note") not in NO_SITE or (t("page") == "no answer" and (r["page_tries"] or 0) >= 3)
    seen = day(str(t("page_at"))[:10]) if final and proof == "Not opened yet" and r["signal"] not in outreach.TENDERS else None
    first = "" if date or not own else score.first_seen(t("reader"), r["saved_at"], r["every_hours"], bool(r["own_page"]))
    return {"grade": r["grade"], "open": t("open_at"), "seen": first, "no_proof": bool(seen) and (today - seen).days > score.CFG["link_days"], "id": str(r["id"]), "short": r["signal"], "category": t("category"), "text": t("text") or r["title"], "means": t("means"), "date": date.isoformat() if date else "", "proof": proof, "use": use, "fits": fits,
            "country": t("country") or t("company_country"), "link": web(t("link")), "ask": t("ask"), "offer": t("offer"), "watch": t("watch"),
            "person": t("person"), "title": t("person_title"), "sure": t("person_sure"), "why": t("why"), "linkedin": t("linkedin"), "email": t("email"),
            "own": own, "headline": r["title"], "words": t("proof"), "body": t("body"), "how": t("how"), "matched": r["matched"], "page": t("page"), "checked": t("checked"), "answer": t("answer"), "saved": str(r["saved_at"])[:10] if own else "", "added": str(r["saved_at"])[:19]}


def _by_account(rows) -> dict:
    out = collections.defaultdict(list)
    for r in rows:
        out[r["account_id"]].append(dict(r))
    return out


def load(db, account_id: str | None = None, some: list[str] | None = None, twins: dict | None = None) -> dict:
    """Everything that is needed to work out one company, or all of them. some: these ones, when 'twins' holds which entries belong together (engine/same.py)."""
    if some is not None:
        marks = f"in ({', '.join('?' * len(some))})"
        where, args, account_where = f" where {{}}account_id {marks}", tuple(some), f" where id {marks}"
    else:
        where, args, account_where = (" where {}account_id = ?", (account_id,), " where id = ?") if account_id else ("", (), "")
    accounts = db.execute("select * from accounts" + account_where, args)
    out = {"accounts": {r["id"]: {**dict(r), "new": str(r["state"]).startswith("new")} for r in accounts},
            "signals": {a: [signal(r) for r in rs] for a, rs in _by_account(db.execute(SIGNALS + where.format("s.") + " order by s.id", args)).items()},
            "people": _by_account(db.execute(f"select * from {PEOPLE}" + where.format("") + " order by id", args)),
            "contacts": _by_account(db.execute("select * from contacts" + where.format("") + " order by date desc, id", args)),
            "picks": _by_account(db.execute("select * from committee" + (where.format("") + " and" if where else " where") + " (chosen_by = 'Pat' or state = 'left') and state <> 'stays' order by at, person", args)),
            "blocked": {r[0] for r in db.execute("select value from blocks")},
            "talks": {r["account_id"]: dict(r) for r in db.execute("select * from talks" + where.format(""), args)},
            "written": _by_account(db.execute("select m.account_id, m.person, p.email, p.linkedin from messages m left join people p on p.id = m.person" + where.format("m.") + (" and" if where else " where") + " m.sent_at <> ''", args)),
            "texts": _by_account(db.execute("select account_id, person, signal_id from messages" + (where.format("") + " and" if where else " where") + " sent_at = '' and state in ('draft', 'needs pat', 'approved', 'sending')", args)),
            "ways": {(r[0], r[1]): r[2] for r in db.execute("select account_id, person, way from ways" + where.format(""), args)},
            "checks": {r[0]: r[1] for r in db.execute("select account_id, checked_at from company_checks" + where.format(""), args)},
            "groups": {b: r[0] for r in db.execute("select a.name from contacts c join accounts a on a.id = c.account_id where c.kind in ('open deal', 'in talks') order by a.name desc") for b in [brand(r[0])] if b}}
    return _with_leads(db, out, account_id, twins)


def parts(db, size: int = CFG["part"]):
    """All companies, some at a time, so that the memory does not grow with the database. -> (these companies, everything about them as 'load' gives it)"""
    firms, who = [dict(r) for r in db.execute("select id, name, country, website from accounts order by id")], collections.defaultdict(list)
    for r in db.execute("select account_id, title, team, level, email, may_write from people"):
        who[r["account_id"]].append(dict(r))
    twins, group = same.all_pairs(firms, who), collections.defaultdict(set)
    del who
    for i, (other, _) in twins.items():
        group[other].add(i)
    for n in range(0, len(firms), size):
        ids = [a["id"] for a in firms[n:n + size]]
        more = {x for i in ids for o in [twins[i][0] if i in twins else i] for x in (o, *group.get(o, ()))}
        need = sorted({*ids, *more})
        yield ids, load(db, some=need, twins={i: twins[i] for i in need if i in twins})


def _with_leads(db, d: dict, account_id: str | None, twins: dict | None = None) -> dict:
    """A company without people, or with nobody who can be picked, gets the ones that the lead database has under its other entry (engine/same.py).
    Contact with one entry counts for all of them, and only one of them can be written to, so nobody at the company gets two first messages."""
    if account_id:
        saved = {r[0]: (r[1], r[2]) for r in db.execute("select account_id, other_id, how from same_company where other_id = ? or other_id in (select other_id from same_company where account_id = ?) order by account_id", (account_id, account_id))}
        d["same"] = {i: x for i, x in saved.items() if i != account_id or not same.able(d["people"].get(i, []))}
        ids = sorted({account_id, *d["same"], *(o for o, _ in d["same"].values())})
        rows = lambda t, by: _by_account(db.execute(f"select * from {t} where account_id in ({', '.join('?' * len(ids))}) order by {by}", ids))
        people_, contacts = rows(PEOPLE, "id"), rows("contacts", "date desc, id")
        d["ids"] = ids
        d["wrote"] = list({r["id"]: r for rs in rows("wrote", "date desc, id").values() for r in rs}.values())            # one message can stand under both entries of a company
        busy = {r[0] for r in db.execute(f"select distinct account_id from signals where account_id in ({', '.join('?' * len(ids))})", ids)}
        name = {r[0]: r[1] for r in db.execute(f"select id, name from accounts where id in ({', '.join('?' * len(ids))})", ids)}
    else:
        d["same"] = same.all_pairs(list(d["accounts"].values()), d["people"]) if twins is None else twins
        people_, contacts, busy, name = dict(d["people"]), dict(d["contacts"]), {i for i, s in d["signals"].items() if s}, {i: a["name"] for i, a in d["accounts"].items()}
    d["twin"], group = {}, collections.defaultdict(list)                                                             # twin: {entry: (the entry that is written to, its name)}
    for i, (other, _) in d["same"].items():
        group[other].append(i)
        d["people"][i] = [*people_.get(i, []), *({**p, "account_id": i} for p in people_.get(other, []))]
    for other, ones in group.items():
        everyone_ = [other, *sorted(ones)]
        lead = next((i for i in everyone_ if i in busy), other)
        for i in everyone_:
            d["contacts"][i] = [{**c, "account_id": i} for j in [i, *(j for j in everyone_ if j != i)] for c in contacts.get(j, [])]
            if i != lead:
                d["twin"][i] = (lead, name.get(lead, lead))
    return d


def everyone(signals: list[dict], known: list[dict], blocked: set) -> list[dict]:
    """The people named in the signals and the ones from the people file, each with 'stop' when we must not write to them."""
    named = [p for p in map(import_sheets.person_from_signal, signals) if p]
    for p in named:
        p["email_state"] = "Unverified" if p["email"] else ""                                                       # nobody told us that it was checked
    no = blocked | {x for p in known if p["may_write"] == "no" for x in (p["email"].lower(), slug(p["linkedin"])) if x}
    out = []
    for p in import_sheets.merge_people(named, known):
        p = {**p, "id": p.get("id") or "signal:" + (slug(p.get("linkedin")) or key(p["first"] + p["last"]))}
        p["stop"] = p.get("may_write") == "no" or (p.get("email") or "").lower() in no or (slug(p.get("linkedin")) or "-") in no
        out.append(p)
    return out


def names(p: dict) -> set[str]:
    """Every id one person can have. Someone we knew only from a signal gets another id when the people file brings them, and Pat's choice has to follow."""
    return {p["id"], "signal:" + key(p["first"] + p["last"])} | ({x + slug(p["linkedin"]) for x in ("signal:", "found:")} if p.get("linkedin") else set())


def _same_people(picks: list[dict], who: list[dict]) -> list[dict]:
    known, now = {p["id"] for p in who}, {}
    for p in who:
        for n in names(p):
            now.setdefault(n, p["id"])
    return [p if p["person"] in known else {**p, "person": now.get(p["person"], p["person"])} for p in picks]


def _blocks(account_id: str, contacts: list[dict], d: dict) -> dict:
    has = lambda kind: {account_id} if any(c["kind"] == kind for c in contacts) else set()
    say = lambda kind, unknown: {account_id: next(c["what"] or unknown for c in contacts if c["kind"] == kind)} if has(kind) else {}
    wrote = [day(c["date"]) for c in contacts if c["kind"] == "written" and c["date"]]
    return {"open_deal": has("open deal"), "client": has("client"), "in_talks": has("in talks"), "colleague": say("colleague", "A colleague"), "queued": say("campaign", "name not known"),
            "contacted": {account_id: max(wrote)} if wrote else {}, "suppressed": d["blocked"], "groups": d["groups"]}


def _apart(line: dict, contacts: list[dict], checked: str | None, today: dt.date, talk: dict | None = None) -> dict:
    """What outreach.build cannot know: a reason to ask that fits no other kind, and that somebody has to look in Pipedrive and lemlist first."""
    hold = talks.holds(talk, today)
    if line["state"] == "Not now" and line["state_why"] != outreach.WATCHED:
        return line
    if hold:                                                                                                         # we are in touch with them, so nobody there gets a cold message
        return {**line, "state": hold[0], "state_why": hold[1]}
    ask = next((c["what"] for c in contacts if c["kind"] == "ask first"), None)
    if ask and line["state"] != "Ask first":
        line = {**line, "state": "Ask first", "state_why": ask}
    if not checked or (today - day(checked)).days > score.CFG["blocks_valid_days"]:
        line = {**line, "steps": [NOT_CHECKED] + line["steps"]}
        if line["state"] in ("Ready", "One step missing"):
            line.update(state="One step missing", state_why=NOT_CHECKED + ".")
    return line


def work_out(account: dict, d: dict, today: dt.date) -> dict:
    """The outreach line, the five roles and the few facts that the list needs."""
    i = account["id"]
    signals, contacts, picks = d["signals"].get(i, []), d["contacts"].get(i, []), d["picks"].get(i, [])
    good = [s for s in signals if s["answer"] not in WRONG]
    who = everyone(good, d["people"].get(i, []), d["blocked"])
    picks = _same_people(picks, who)
    gone = {p["person"] for p in picks if p["state"] == "left"} | {p["person"] for p in picks if p["role"] == "problem" and p["state"] == "out"}
    mine = {p["person"] for p in picks if p["role"] == "problem" and p["state"] == "in"}
    may = [{**p, "by_pat": True} if p["id"] in mine else p for p in who if not p["stop"] and p["id"] not in gone]        # who has the problem is the one we write to, so Pat's choice counts here too
    ready = {(t["person"], str(t["signal_id"])) for t in d["texts"].get(i, [])}                                          # whoever has texts about this reason stays, also when somebody better comes in
    may = [{**p, "kept": k} if (k := {s for who_, s in ready if who_ == p["id"]}) else p for p in may]
    if (d["talks"].get(i) or {}).get("state") == "Next person":                                                        # the first one did not answer: their messages no longer hold the company back, and they are not picked again
        had = {x.lower() for r in d["written"].get(i, []) for x in (r["person"], r["email"] or "") if x}
        may = [p for p in may if p["id"].lower() not in had]
        contacts = [c for c in contacts if c["kind"] not in ("written", "campaign") or c["person"].lower() not in had]
    now = [s for s in good if s["date"] <= today.isoformat()]                                                        # a date in the future is not news yet, and often a mistake
    line = outreach.build(account, now, may, _blocks(i, contacts, d), today) if now else None
    line = line and _apart(line, contacts, d["checks"].get(i), today, d["talks"].get(i))
    if line and i in d["twin"] and line["state"] != "Not now":
        line = {**line, "state": "Not now", "state_why": f"The same company stands in the list as “{d['twin'][i][1]}”. Only that line is written to."}
    best = next((s for s in good if line and s["id"] == line["signal_id"]), None)
    kind, country = score.kind(best)[0] if best else "", (best or {}).get("country") or account["country"] or ""
    first, others = None, []
    if best:
        ask = (kind, country, account["people"], best["id"], account["sector"] or "", " ".join([best["short"], best["text"], best["offer"]]))
        rated = people.ranked(may, *ask)
        others = [p["id"] for p in rated if p["points"] >= people.CFG["min_points_first"]]
        first = people.pick(rated)[0] or people.choose([p for p in who if p["id"] not in gone], *ask)[0]             # nobody we may write to: show who it would be, marked as such
    verdict = enrich.target(account, score.kind(best)[1] if best else 0, best["country"] if best else "")
    if best and best["fits"] == "Yes" and verdict[0] == "check":                                                      # as in outreach.build
        verdict = ("yes", verdict[1])
    state = line["state"] if line else "No good reason now" if good else "No signal yet"
    return {"account": account, "signals": signals, "good": good, "now": now, "everyone": who, "contacts": contacts, "line": line, "way": d["ways"].get((i, (line["person"] or {}).get("contact_id", "")), "") if line else "", "best": best, "kind": kind, "state": state, "same": d["same"].get(i), "state_why": line["state_why"] if line else CFG["no_line"][state],
            "fits": verdict[0], "fits_why": verdict[1], "picks": picks, "seats": committee.seats(who, first, picks, country, account["sector"] or "", kind, others)}


# ---- the list ----

def _row(w: dict, today: dt.date) -> dict:
    a, line, t = w["account"], w["line"], today.isoformat()
    main, support = outreach.usable(w["now"])
    fresh = [x for s in w["good"] for x in (s["date"], s["saved"]) if x and x <= t]
    return {"account_id": a["id"], "name": a["name"], "country": a["country"] or "", "sector": a["sector"] or "", "people": a["people"], "search": plain(" ".join([a["name"], *json.loads(a["aliases"] or "[]"), a["website"] or ""])),
            "signals": len(w["good"]), "state": w["state"], "state_why": w["state_why"], "score": line["score"] if line else None, "fits": w["fits"], "kinds": "|" + "|".join(sorted({score.kind(s)[0] for s in main + support})) + "|",
            "best": w["best"]["short"] if line else "", "best_text": w["best"]["text"] if line else "", "best_date": w["best"]["date"] if line else "", "seats": "".join("1" if s["people"] else "0" for s in w["seats"]),
            "last_contact": max((c["date"] for c in w["contacts"] if c["kind"] == "written"), default=""), "new_at": max(fresh, default="")}


def refresh(db, account_id: str | None = None, today: dt.date | None = None) -> int:
    """Works out the lines again and saves the ones that changed. -> how many changed"""
    today = today or dt.date.today()
    if account_id:
        return _save(db, load(db, account_id), [account_id], today)
    now, was, changed, pairs = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), touched.waiting(db), 0, {}
    for ids, d in parts(db):
        changed += _save(db, d, ids, today)
        pairs.update({i: x for i, x in d["same"].items() if i in set(ids)})
    with db:
        db.execute("delete from same_company")
        db.executemany("insert into same_company(account_id, other_id, how) values (?,?,?)", [(i, o, how) for i, (o, how) in pairs.items()])
        for name, value in (("lines", now), ("lines rules", f"{today} {program()}")):                               # when all of them were worked out. One row: writing it into every line was the most work the database had
            db.execute("insert into settings(name, value) values (?, ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (name, value))
    touched.done(db, was)
    return changed


def update(db, today: dt.date | None = None) -> dict:
    """The same for the companies where something changed since the last time. All of them with a new day, because reasons get older, with new rules, with a new company, and when it would be many. -> {changed, looked at}"""
    today = today or dt.date.today()
    was, all_ = touched.waiting(db), db.execute("select count(*) from accounts").fetchone()[0]
    r = db.execute("select value from settings where name = 'lines rules'").fetchone()
    if "*" in was or len(was) > CFG["touched_most"] or not r or r[0] != f"{today} {program()}":
        return {"changed": refresh(db, today=today), "looked at": all_}
    ids, n = sorted(was), 0
    if ids:
        marks = ", ".join("?" * len(ids))                                                                            # a company and its other entry depend on each other
        ids = sorted({*ids, *(x for r in db.execute(f"select account_id, other_id from same_company where account_id in ({marks}) or other_id in ({marks}) or other_id in (select other_id from same_company where account_id in ({marks}))", ids * 3) for x in (r[0], r[1]))} - {"-"})
    for i in ids:
        n += refresh(db, i, today)
    touched.done(db, was)
    return {"changed": n, "looked at": len(ids)}


def _save(db, d: dict, ids: list[str], today: dt.date) -> int:
    rows, lines, changed = [], {}, 0
    marks, ids = ", ".join("?" * len(ids)), [i for i in ids]
    old = {r["account_id"]: {k: r[k] for k in r.keys() if k != "at"} for r in db.execute(f"select * from lines where account_id in ({marks})", ids)}
    was = {r[0]: r[1] for r in db.execute(f"select account_id, line from outreach where account_id in ({marks})", ids)}
    for i in ids:                                                                                                   # the list here and the Outreach page come from the same work, so they never disagree
        if not (a := d["accounts"].get(i)):
            continue
        w = work_out(a, d, today)
        r = _row(w, today)
        if old.get(i) != r:
            rows.append(r)
        if w["line"]:
            lines[i] = (i, w["state"], w["line"]["score"], (w["line"]["person"] or {}).get("contact_id", ""), json.dumps(w["line"], ensure_ascii=False))
    new = [x for i, x in lines.items() if was.get(i) != x[-1]]
    with db:
        if rows:
            names = list(rows[0])
            db.executemany(f"insert into lines({', '.join(names)}) values ({', '.join('?' * len(names))}) on conflict (account_id) do update set {', '.join(f'{n} = excluded.{n}' for n in names[1:])}, at = current_timestamp", [tuple(r.values()) for r in rows])
        db.executemany("delete from outreach where account_id = ?", [(i,) for i in was if i not in lines])
        if new:
            db.executemany("insert into outreach(account_id, state, score, person, line) values (?,?,?,?,?) on conflict (account_id) do update set state = excluded.state, score = excluded.score, person = excluded.person, line = excluded.line, made_at = current_timestamp", new)
    return len(rows)


def worked_out(db) -> str:
    """When the lines of all companies were worked out the last time"""
    r = db.execute("select value from settings where name = 'lines'").fetchone()
    return r[0] if r else ""


SORTS = {"score": "score is null, score desc, signals = 0, name, account_id", "newest": "new_at desc, score is null, score desc, account_id", "name": "lower(name), account_id", "contact": "last_contact desc, name, account_id",
         "large": "people is null, people desc, name, account_id", "small": "people is null, people, name, account_id", "signals": "signals desc, score is null, score desc, account_id", "country": "country = '', country, score is null, score desc, account_id"}
ORDER = {"score": "Best score", "newest": "Newest signal", "signals": "Most signals", "contact": "Last contact", "name": "Name, A to Z", "country": "Country, A to Z", "large": "Largest company", "small": "Smallest company"}      # the words for them, in this order
BEST = "l.score is null, l.score desc, a.name, p.account_id, o.person is null, p.last, p.first, p.id"                 # the best company first, and there the one the engine picked
LEVELS = ["C-Level", "VP", "Head", "Director", "Lead", "Manager", "Individual Contributor"]
LEAD_SORTS = {"score": BEST, "newest": f"coalesce(l.best_date, '') desc, {BEST}", "level": "case p.level " + " ".join(f"when '{x}' then {i}" for i, x in enumerate(LEVELS)) + f" else 9 end, {BEST}", "name": "lower(p.first), lower(p.last), p.id", "last": "lower(p.last), lower(p.first), p.id",
              "company": "lower(a.name), p.account_id, lower(p.last), p.id", "large": f"a.people is null, a.people desc, {BEST}", "small": f"a.people is null, a.people, {BEST}", "added": "p.added_at desc, p.id"}
LEAD_ORDER = {"score": "Best score", "newest": "Newest reason", "level": "Highest level", "added": "Added last", "name": "First name, A to Z", "last": "Last name, A to Z", "company": "Company, A to Z", "large": "Largest company", "small": "Smallest company"}
COMMITTEE = {"complete": "Complete", "missing": "Someone is missing", "nobody": "Nobody found"}
PER_PAGE = (100, 50, 200)                                                                                            # rows on one page of Companies and Leads: the first is the usual one, the others can be chosen


def size(q: dict) -> int:
    return next((n for n in PER_PAGE if str(n) == q.get("rows")), PER_PAGE[0])


def numbers(n: int, pages: int) -> list[int | None]:
    """The pages one can go to from page n: the first, the last, the ones next to it, and 10 and 100 further. None is a gap. dashboard/base.html does the same."""
    near = sorted(x for x in {1, pages, *range(n - 2, n + 3), n - 10, n + 10, n - 100, n + 100} if 1 <= x <= pages)
    return [y for i, x in enumerate(near) for y in ([None, x] if i and x - near[i - 1] > 1 else [x])]


def logos(db, ids: list[str]) -> dict[str, str]:
    """{company: a mark that changes with the picture} for the ones that have a logo"""
    if not ids:
        return {}
    return {r[0]: re.sub(r"\D", "", str(r[1])) for r in db.execute(f"select account_id, at from logos where state = 'found' and account_id in ({', '.join('?' * len(ids))})", ids)}


def logo(db, account_id: str) -> tuple[bytes, str] | None:
    r = db.execute("select data, kind from logos where account_id = ? and state = 'found'", (account_id,)).fetchone()
    return (base64.b64decode(r[0]), r[1]) if r else None


def profile(p: dict) -> str:
    """The last part of a LinkedIn profile, or '' when there is none. It is the name of the photo."""
    link = p.get("linkedin") or ""
    return slug(link) if "/in/" in link.lower() else ""


def seated(db, today: dt.date | None = None) -> list[str]:
    """The profiles of everyone who sits in a committee now and may be written to, the best companies first."""
    out = {}
    for ids, d in parts(db):
        for a in (d["accounts"][i] for i in ids if d["signals"].get(i)):
            w = work_out(a, d, today or dt.date.today())
            for p in (p for s in w["seats"] for p in s["people"] if not p["stop"] and profile(p)):
                out[profile(p)] = max(out.get(profile(p), 0), w["line"]["score"] if w["line"] else 0)
    return sorted(out, key=lambda s: (-out[s], s))


def written(db) -> list[str]:
    """The profiles of everyone with texts on the page Campaigns who may be written to. Some of them sit in no committee any more, because their signal got old or somebody else came first."""
    links = linkedin.profiles(db)
    no = {r[0] for r in db.execute("select value from blocks")} | {slug(r[0]) for r in db.execute("select linkedin from people where may_write = 'no' and linkedin <> ''")}
    mails = {r[0]: r[1] for r in db.execute("select id, lower(email) from people where email <> '' and id in (select person from messages)")}
    rows = db.execute("select account_id, person from messages where state <> 'old' order by case when sent_at = '' then 0 else 1 end, id").fetchall()
    who = [(profile({"linkedin": links.get((r["account_id"], r["person"]), "")}), mails.get(r["person"], "")) for r in rows]
    return list(dict.fromkeys(s for s, mail in who if s and s not in no and mail not in no))


def reachable(db) -> list[str]:
    """The profiles of everyone on Leads who may be written to, in the order of that page."""
    no = {r[0] for r in db.execute("select value from blocks")} | {slug(r[0]) for r in db.execute("select linkedin from people where may_write = 'no' and linkedin <> ''")}
    rows = db.execute(f"select p.linkedin, lower(p.email) from people p join accounts a on a.id = p.account_id left join lines l on l.account_id = p.account_id left join outreach o on o.account_id = p.account_id and o.person = p.id where p.may_write = 'yes' and p.linkedin <> '' order by {BEST}")
    return list(dict.fromkeys(s for r in rows if (s := profile({"linkedin": r[0]})) and s not in no and (r[1] or "-") not in no))


def faces(db, slugs: list[str]) -> dict[str, str]:
    """{profile: a mark that changes with the photo} for the ones that have a photo"""
    if not slugs:
        return {}
    return {r[0]: re.sub(r"\D", "", str(r[1])) for r in db.execute(f"select slug, at from faces where state = 'found' and slug in ({', '.join('?' * len(slugs))})", slugs)}


def face(db, who: str) -> tuple[bytes, str] | None:
    r = db.execute("select data, kind from faces where slug = ? and state = 'found'", (who,)).fetchone()
    return (base64.b64decode(r[0]), r[1]) if r else None


def _like(word: str) -> str:
    return "%" + re.sub(r"([!%_])", r"!\1", word) + "%"


def companies(db, q: dict, today: dt.date | None = None) -> dict:
    """One page of the list. q: q, signal, state, country, sector, fits, kind, committee, new, sort, page, rows. Anything we don't know is left out.
    Every company counts, also the ones without a signal: they stand last."""
    today, where, args = today or dt.date.today(), ["1 = 1"], []
    words = [_like(w) for w in plain(q.get("q", "")).split()[:6]]
    if words:                                                                                                        # all words in the company, or all of them in one person's name
        ours, theirs = (" and ".join([f"{t}.search like ? escape '!'"] * len(words)) for t in ("l", "p"))
        where.append(f"(({ours}) or l.account_id in (select p.account_id from people p where {theirs}))")
        args += words * 2
    if q.get("signal") in ("yes", "no"):
        where.append("l.signals > 0" if q["signal"] == "yes" else "l.signals = 0")
    for f in ("state", "country", "sector", "fits"):
        if q.get(f):
            where.append(f"l.{f} = ?")
            args.append("" if q[f] == "-" else q[f])
    if q.get("kind"):
        where.append("l.kinds like ? escape '!'")
        args.append(_like(f"|{q['kind']}|"))
    if q.get("committee") in COMMITTEE:
        where.append({"complete": "l.seats = '11111'", "nobody": "l.seats = '00000'", "missing": "l.seats <> '11111' and l.seats <> '00000'"}[q["committee"]])
    if q.get("new"):
        where.append("l.new_at >= ?")
        args.append((today - dt.timedelta(days=CFG["new_days"])).isoformat())
    cond = " from lines l where " + " and ".join(where)
    found = db.execute("select count(*)" + cond, args).fetchone()[0]
    pages = max(1, -(-found // size(q)))
    page = q.get("page", "")
    n = min(max(1, int(page) if page.isascii() and page.isdigit() and len(page) < 7 else 1), pages)
    sort = q.get("sort") if q.get("sort") in SORTS else "score"
    rows = [dict(r) for r in db.execute(f"select l.*{cond} order by {SORTS[sort]} limit {size(q)} offset {(n - 1) * size(q)}", args)]
    have = logos(db, [r["account_id"] for r in rows])
    for r in rows:
        r["logo"] = have.get(r["account_id"], "")
    if words and rows:                                                                                               # say who was found, or the row makes no sense
        ids = [r["account_id"] for r in rows]
        hit = _by_account(db.execute(f"select account_id, first, last, title from people p where account_id in ({', '.join('?' * len(ids))}) and {theirs} order by id", [*ids, *words]))
        for r in rows:
            r["who"] = [f"{p['first']} {p['last']}, {p['title']}" for p in hit.get(r["account_id"], [])[:2]]
    count = lambda f: [(r[0], r[1]) for r in db.execute(f"select {f}, count(*) from lines group by {f} order by 2 desc, 1")]
    states = dict(count("state"))
    total = db.execute("select count(*), sum(case when signals > 0 then 1 else 0 end), sum(case when new_at >= ? then 1 else 0 end) from lines", ((today - dt.timedelta(days=CFG["new_days"])).isoformat(),)).fetchone()
    kinds = db.execute("select " + ", ".join(f"sum(case when kinds like '%|{k}|%' then 1 else 0 end)" for k in score.CFG["kinds"]) + " from lines").fetchone()
    return {"rows": rows, "found": found, "page": n, "pages": pages, "size": size(q), "sort": sort, "ready": states.get("Ready", 0), "all": total[0], "with_signal": int(total[1] or 0), "new": int(total[2] or 0), "at": worked_out(db),
            "choices": {"state": [(s, states[s]) for s in STATES if s in states], "country": count("country"), "sector": count("sector"), "fits": count("fits"), "kind": [(k, v["name"], int(c or 0)) for (k, v), c in zip(score.CFG["kinds"].items(), kinds)]}}



STANDS = {"send": ("approved",), "held": ("draft", "needs pat", "sending"), "out": ("in lemlist", "by hand")}           # filter on Leads -> states of their texts
EMAIL = {"verified": "p.email <> '' and p.email_state = 'Verified'", "other": "p.email <> '' and p.email_state <> 'Verified'", "none": "p.email = ''"}
IN_LEMLIST = "p.email <> '' and lower(p.email) in (select lower(email) from campaign_people where email <> '')"


def _stands(p: dict, texts: list[dict], line: dict | None) -> tuple[str, str]:
    """Where one person stands on the way to a message, in a few words. -> (words, tone)"""
    have = {m["state"]: m for m in texts}
    if p["stop"]:
        return "Don’t write", "look"
    if "in lemlist" in have or p["in_lemlist"]:
        return "In lemlist", "good"
    if "by hand" in have:
        return "Written to on LinkedIn", "good"
    if "approved" in have:
        return ("LinkedIn step is open", "good") if have["approved"]["route"] != "email" else ("Ready to send", "good") if p["email"] and p["email_state"] == "Verified" else ("Waits for an email address", "look")
    if any(s in have for s in STANDS["held"]):
        return "Texts held back", "look"
    if "again" in have or line and line["state"] == "Ready" and line["decision"] == "approve":
        return "Texts come next", "off"
    return ("", "") if not line or line["state"] != "Ready" or line["decision"] else ("Next in line", "off")


def leads(db, q: dict) -> dict:
    """One page of the people we know, those at the best companies first when no other order is chosen. q: q, at, email, level, team, country, state, sort, page, rows. Anything we don't know is left out."""
    where, args = ["1 = 1"], []
    for w in plain(q.get("q", "")).split()[:6]:                                                                      # each word in the name, the job title or the company
        where.append("(p.search like ? escape '!' or lower(p.title) like ? escape '!' or l.search like ? escape '!')")
        args += [_like(w)] * 3
    if q.get("at") in STANDS:
        has = STANDS[q["at"]]
        mine = f"exists (select 1 from messages m where m.account_id = p.account_id and m.person = p.id and m.state in ({', '.join('?' * len(has))}))"
        where.append(f"({mine} or {IN_LEMLIST})" if q["at"] == "out" else mine)
        args += has
    if q.get("email") in EMAIL:
        where.append(EMAIL[q["email"]])
    for f, column in (("level", "p.level"), ("team", "p.team"), ("country", "p.country"), ("state", "l.state")):
        if q.get(f):
            where.append(f"{column} = ?")
            args.append("" if q[f] == "-" else q[f])
    cond = " from people p join accounts a on a.id = p.account_id left join lines l on l.account_id = p.account_id left join outreach o on o.account_id = p.account_id and o.person = p.id where " + " and ".join(where)
    found = db.execute("select count(*)" + cond, args).fetchone()[0]
    pages, page = max(1, -(-found // size(q))), q.get("page", "")
    n = min(max(1, int(page) if page.isascii() and page.isdigit() and len(page) < 7 else 1), pages)
    sort = q.get("sort") if q.get("sort") in LEAD_SORTS else "score"
    page_ = [r[0] for r in db.execute(f"select p.id {cond} order by {LEAD_SORTS[sort]} limit {size(q)} offset {(n - 1) * size(q)}", args)]      # first only who, then the long texts for these few: sorting everything with its texts is slow on a page far back
    got = {r["id"]: dict(r) for r in db.execute(f"""select p.id, p.account_id, p.first, p.last, p.title, p.country, p.linkedin, p.email, p.email_state, p.may_write, p.team, p.level, p.since, a.name as company, a.sector, a.people as size, a.country as seat, coalesce(l.state, '') as state, l.score, l.best, l.best_date, l.best_text, case when {IN_LEMLIST} then 1 else 0 end as in_lemlist
      from people p join accounts a on a.id = p.account_id left join lines l on l.account_id = p.account_id where p.id in ({', '.join('?' * len(page_))})""", page_)} if page_ else {}
    rows = [got[i] for i in page_]
    ids = sorted({r["account_id"] for r in rows})
    some = f"({', '.join('?' * len(ids))})"
    of = lambda sql: _by_account(db.execute(sql.format(some), ids)) if ids else {}
    texts = of("select account_id, person, state, route from messages where account_id in {} and state <> 'old'")
    lines = of("select o.account_id, o.person, o.state, coalesce(d.decision, '') as decision from outreach o left join decisions d on d.account_id = o.account_id and d.person = o.person where o.account_id in {}")
    never = of("select account_id, email, linkedin from people where account_id in {} and may_write = 'no'")
    wrote = {(r[0], r[1]): r[2] for r in db.execute(f"select account_id, lower(person), max(date) from contacts where account_id in {some} and kind = 'written' and person <> '' group by account_id, lower(person)", ids)} if ids else {}
    signs, slugs = logos(db, ids), sorted({profile(r) for r in rows} - {""})
    photos = faces(db, slugs)
    says = {r[0]: r[1] for r in db.execute(f"select slug, headline from profiles where slug in ({', '.join('?' * len(slugs))})", slugs)} if slugs else {}
    blocked = {r[0] for r in db.execute("select value from blocks")}
    for r in rows:
        no = blocked | {x for p in never.get(r["account_id"], []) for x in (p["email"].lower(), slug(p["linkedin"])) if x}
        r["stop"] = r["may_write"] == "no" or (r["email"].lower() or "-") in no or (slug(r["linkedin"]) or "-") in no     # the same rule as in everyone()
        line = next((x for x in lines.get(r["account_id"], []) if x["person"] == r["id"]), None)
        r["at"], r["tone"] = _stands(r, [m for m in texts.get(r["account_id"], []) if m["person"] == r["id"]], line)
        r["logo"], r["profile"] = signs.get(r["account_id"], ""), profile(r)
        r["face"], r["headline"] = ("", "") if r["stop"] else (photos.get(r["profile"], ""), says.get(r["profile"], ""))         # no photo and no words of somebody who must be left alone
        r["wrote"] = max(wrote.get((r["account_id"], x.lower()), "") for x in (r["id"], r["email"]))
        r["name"], r["linkedin"] = f"{r['first']} {r['last']}".strip() or "Name not known", web(r["linkedin"])
    sums = {f: collections.Counter() for f in ("country", "level", "team", "verified")}
    for r in db.execute(f"select p.country, p.level, p.team, sum(case when {EMAIL['verified']} then 1 else 0 end), count(*) from people p group by p.country, p.level, p.team"):          # one walk through the table for all of them
        for f, v, many in (("country", r[0], r[4]), ("level", r[1], r[4]), ("team", r[2], r[4]), ("verified", "yes", r[3])):
            sums[f][v] += int(many)
    count = lambda f: sorted(sums[f].items(), key=lambda x: (-x[1], x[0]))
    states = {r[0]: r[1] for r in db.execute("select l.state, count(*) from people p join lines l on l.account_id = p.account_id group by l.state")}
    total = db.execute("select count(*), count(distinct account_id) from people").fetchone()
    return {"rows": rows, "found": found, "page": n, "pages": pages, "size": size(q), "sort": sort, "all": total[0], "companies": total[1], "verified": sums["verified"]["yes"], "ready": states.get("Ready", 0), "choices": {**{f: count(f) for f in ("country", "level", "team")}, "state": [(s, states[s]) for s in STATES if s in states]}}


# ---- one company ----

def standing(s: dict, today: dt.date) -> str:
    """Why a signal does not count fully, in plain words. Empty when there is nothing to say."""
    if s["answer"] in WRONG:
        return s["answer"].capitalize()
    if s["date"] and s["date"] > today.isoformat():
        return "Check the date"
    if s["use"] in outreach.DEAD:
        return s["use"]
    if s["use"] in outreach.SUPPORT:
        return "Only an extra reason"
    if s["page"] == "gone":
        return "The page is gone"
    return {"Not opened yet": "Link not opened yet", UNSEEN: "The site did not let us read it"}.get(s["proof"], "")


def _points(s: dict, today: dt.date) -> float | None:
    """None: does not count"""
    return None if s["answer"] in WRONG or s["date"] > today.isoformat() else score.points(s, today)["points"]


def _find(title: str, company: str) -> str:
    return "https://www.linkedin.com/search/results/people/?" + up.urlencode({"keywords": f"{title} {company}"})


def next_step(w: dict) -> dict | None:
    """The one button: what to do and where it leads. None when there is nothing to do, or no place to do it."""
    line, a = w["line"], w["account"]
    if not line:
        return None
    problem = next(s for s in w["seats"] if s["id"] == "problem")
    p = line["person"] or {}
    if line["state"] == "Tender":
        out = ("Read the tender", line["link"])
    elif line["state"] == "In lemlist":
        out = ("Open the campaign line", next((x for c in w["contacts"] if c["kind"] == "campaign" for x in (web(c["source"]), web(c["what"])) if x), ""))
    elif line["state"] == "Ready":
        out = (f"Open {p['name']} on LinkedIn", web(p["linkedin"]))
    elif line["steps"] and (line["state"] == "One step missing" or line["state_why"] == outreach.WATCHED):
        label, how = next(((say, how) for start, say, how in CFG["steps"] if line["steps"][0].startswith(start)), ("", ""))
        out = (label, {"find": lambda: _find(problem["look_for"], a["name"]), "profile": lambda: _find(p.get("name", ""), a["name"]), "person": lambda: web(p.get("linkedin", "")), "source": lambda: line["link"], "": lambda: "",
                       "news": lambda: "https://news.google.com/search?" + up.urlencode({"q": f'"{a["name"]}"'}), "company": lambda: "https://www.linkedin.com/search/results/companies/?" + up.urlencode({"keywords": a["name"]})}[how]())
    else:
        return None
    return {"say": out[0], "link": out[1]} if out[1] else None


def _newest(signals: list[dict], today: dt.date) -> list[dict]:
    """Newest first. A date in the future and no date come last: we can't say how new they are."""
    t = today.isoformat()
    return sorted(signals, key=lambda s: (bool(s["date"]) and s["date"] <= t, s["date"], int(s["id"])), reverse=True)


def known(signals: list[dict], today: dt.date) -> list[dict]:
    """The five questions, answered only by saved signals."""
    out, line = [], _newest(signals, today)
    line = [s for s in line if s["use"] not in outreach.DEAD] + [s for s in line if s["use"] in outreach.DEAD]             # an old answer is better than none, its date is next to it
    for q in CFG["questions"]:
        say, s = "", None
        if q.get("person"):
            s = next((s for s in line if s["person"] and s["sure"] == "In the signal"), None)
            say = s and ", ".join(x for x in (s["person"], s["title"]) if x)
        elif q.get("words"):
            for s in line:
                text = " ".join([s["headline"], s["text"], s["words"], s["body"]])
                words = [t for t, rx in TECH if rx.search(text)]
                words = [t for t in words if not any(t != o and t in o for o in words)]                                # React Native, not React too
                if words:
                    say = ", ".join(words[:6])
                    break
        else:
            s = next((s for s in line if s["short"] in q.get("signals", []) or score.kind(s)[0] in q.get("kinds", [])), None)
            say = s and s["text"]
        out.append({"ask": q["ask"], "say": say or "", "signal": s if say else None})
    return out


CONTACT = {"written": "We wrote to them", "campaign": "In a campaign", "open deal": "Open deal in Pipedrive", "client": "Client", "in talks": "In talks", "colleague": "Owner in Pipedrive", "ask first": "Ask first"}


def _watch(w: dict, today: dt.date) -> list[str]:
    line, out = w["line"], []
    if w["best"]:
        s = w["best"]
        out += [s["watch"]] if s["watch"] and s["watch"] != w["state_why"] else []
        if s["page"] == "gone":
            out.append("The page behind the best signal is gone.")
        if s["matched"] == "check" and s["own"] and "right company" not in w["state_why"]:
            out.append("We are not sure that the best signal is about this company.")
    if line:
        out += [f"{x}." for x in line["steps"] if f"{x}." != w["state_why"]]
    stop = [f"{p['first']} {p['last']}".strip() for s in w["seats"] for p in s["people"] if p["stop"]]
    stop += [n for p in w["everyone"] if p["stop"] and p.get("from_signal") for n in [f"{p['first']} {p['last']}".strip()]]
    out += [f"Don’t write to {n}." for n in dict.fromkeys(stop)]
    if any(s["date"] > today.isoformat() for s in w["good"]):
        out.append("A signal has a date in the future. Check the date, it does not count yet.")
    if any(c["kind"] == "written" and not c["date"] for c in w["contacts"]):
        out.append("We wrote to them before, but the date is not known.")
    return list(dict.fromkeys(out))


def _short(seats: list[dict]) -> list[dict]:
    """The committee as a short list. A person with two roles is there once, with both."""
    out, at = [], {}
    for s in seats:
        for p in s["people"] or [None]:
            if p and p["id"] in at:
                at[p["id"]]["roles"].append(s["name"])
                continue
            row = {"roles": [s["name"]], "person": p, "look_for": s["look_for"]}
            if p and out and out[-1]["roles"][0] == s["name"] and out[-1]["person"]:
                row["same"] = True                                                                                   # the second and third person of one role
            out.append(row)
            if p:
                at[p["id"]] = row
    return out


def reach(p: dict) -> list[str]:
    mail = {"Verified": "Email verified"}.get(p.get("email_state", ""), "Email not checked") if p.get("email") else ""
    return [x for x in ("LinkedIn" if web(p.get("linkedin", "")) else "", mail) if x] or ["No way yet"]


def _open(db, account_id: str, today: dt.date) -> dict | None:
    d = load(db, account_id)
    a = d["accounts"].get(account_id)
    if not a:
        return None
    w = {**work_out(a, d, today), "wrote": d["wrote"], "ids": d["ids"], "logo": logos(db, [account_id]).get(account_id, ""), "idea": ideas.of(db, account_id)}
    who = [*w["everyone"], *(p for s in w["seats"] for p in [*s["people"], *s["more"]])]
    have = faces(db, sorted({profile(p) for p in who if not p["stop"]} - {""}))
    for p in who:
        p["face"] = "" if p["stop"] else have.get(profile(p), "")
    return w


def _touches(db, w: dict, today: dt.date) -> dict:
    """Contact so far. Only the pages need it, so the Writer and lemlist don't wait for it."""
    return touches.build({**w, "contacts": [{**c, "say": CONTACT[c["kind"]], "link": web(c["source"])} for c in w["contacts"]], "more": touches.load(db, w["ids"])}, today)


def _head(w: dict) -> dict:
    """What every tab of one company shows on top."""
    a = w["account"]
    return {"id": a["id"], "name": a["name"], "country": a["country"] or "", "sector": a["sector"] or "", "people": a["people"], "website": web("https://" + re.sub(r"^https?://", "", a["website"], flags=re.I) if a["website"] else ""), "state": w["state"], "logo": w["logo"], "signals": len(w["signals"])}


def _show(p: dict) -> dict:
    return {**{k: "" for k in ("headline", "about", "found_words", "found_at")}, **p, "name": f"{p['first']} {p['last']}".strip(), "profile": profile(p), "linkedin": web(p.get("linkedin", "")), "reach": reach(p)}


def story(db, account_id: str, told: set = frozenset()) -> list[dict]:
    """The texts we wrote and what came back, the newest first. told: the answers that Contact so far shows already"""
    out = []
    for m in db.execute("select state, given, fields, sent_at, made_at from messages where account_id = ? and (state <> 'old' or sent_at <> '')", (account_id,)):
        p, f = json.loads(m["given"] or "{}").get("person", {}), json.loads(m["fields"] or "{}")
        who = f"{p.get('first', '')} {p.get('last', '')}".strip() or "somebody"
        say = f"Texts written for {who}" if not m["sent_at"] else f"{who} got our first message on LinkedIn" if m["state"] == "by hand" else f"{who} was added to lemlist"
        out.append({"at": str(m["sent_at"] or m["made_at"])[:10], "say": say, "text": f.get("sigSubject", ""), "to": "/messages" + ("?state=Sent" if m["sent_at"] else "")})
    for r in db.execute("select id, first, last, at, text, preview from replies where account_id = ?", (account_id,)):
        if r["id"] in told:
            continue
        out.append({"at": str(r["at"])[:10], "say": f"{r['first']} {r['last']}".strip() + " answered" if r["first"] or r["last"] else "Somebody answered", "text": talks.gist(r["text"] or r["preview"] or ""), "to": "/conversations"})
    return sorted(out, key=lambda x: x["at"], reverse=True)[:8]


def one(db, account_id: str, today: dt.date | None = None) -> dict | None:
    """Everything the overview shows. None when we don't know the company."""
    today = today or dt.date.today()
    w = _open(db, account_id, today)
    if not w:
        return None
    w["touches"] = _touches(db, w, today)
    a = w["account"]
    line, best, top = w["line"], w["best"], score.CFG["max"]
    parts = [{"name": n, "points": line["parts"][k][0], "max": top[m], "say": line["parts"][k][1]} for k, m, n in (("reason", "reason", "Reason to talk"), ("fit", "fit", "Fits us"), ("person", "person", "Right person"))] if line else []
    if line and not line["person"]:
        parts[2]["points"] = None                                                                                     # nobody found is not a zero
    origin = (a["origin"] or "").strip()
    origin = origin[:1].upper() + origin[1:]
    why = line and {"text": best["text"], "short": best["short"], "kind": line["kind"], "date": best["date"], "link": best["link"], "means": line["means"], "offer": line["offer"], "ask": line["ask"], "standing": standing(best, today)}
    newest = [{"id": s["id"], "short": s["short"], "text": s["text"], "date": s["date"], "link": s["link"], "added": s["added"], "standing": standing(s, today), "points": _points(s, today), "wrong": s["answer"] in WRONG} for s in _newest(w["signals"], today)[:5]]
    roles = [{**s, "people": [_show(p) for p in s["people"]]} for s in w["seats"]]
    return {**_head(w),
            "answer": CFG["answers"][w["state"]], "state_why": w["state_why"], "score": line["score"] if line else None, "parts": parts, "step": next_step(w), "why": why, "newest": newest,
            "known": known(w["good"], today), "watch": _watch(w, today), "seats": roles, "who": _short(roles), "know": len({p["id"] for p in w["everyone"]}),
            "write_to": line["person"] if line else None, "touches": w["touches"],
            "story": story(db, account_id, w["touches"]["used"]), "reading": w["ids"], "mails": sum(p.get("email_state") == "Verified" and bool(p.get("email")) for p in w["everyone"]), "same": w["same"] and w["same"][1],
            "facts": [{"name": n, "value": a[f], "source": origin or "Not known yet"} for f, n in (("website", "Website"), ("country", "Country"), ("sector", "Sector"), ("people", "People"))], "fits": w["fits"], "fits_why": w["fits_why"]}


# ---- the buying committee ----

SOMEONE = 25                                                                                                         # people per page under the roles


MORE = 12                                                                                                            # people behind "more in this role"


def rows(seats: list[dict], known_: set) -> list[dict]:
    """The five roles, one row each: who sits there, what else they do, and who else has such a position. late: we have not looked for the photo yet."""
    roles = collections.defaultdict(list)
    for s in seats:
        for p in s["people"]:
            roles[p["id"]].append(s["name"])
    see = lambda p, s: {**_show(p), "also": [n for n in roles[p["id"]] if n != s["name"]], "late": bool(profile(p)) and not p["stop"] and profile(p) not in known_}
    return [{**{k: s[k] for k in ("id", "name", "does", "look_for", "link")}, "people": [see(p, s) for p in s["people"]], "more": [_show(p) for p in s["more"][:MORE]], "even_more": max(0, len(s["more"]) - MORE)} for s in seats]


def tree(rows_: list[dict]) -> dict:
    """The same rows as a tree. One person with two roles is one card, at the first place. -> {top, middle, under, below}; below: the card that 'under' hangs on"""
    cards, at = {}, {}
    for r in rows_[:-1]:
        p = r["people"][0] if r["people"] else None
        if p and p["id"] in at:
            cards[at[p["id"]]]["roles"].append(r)
        else:
            cards[r["id"]] = {"id": r["id"], "roles": [r], "person": p}
            if p:
                at[p["id"]] = r["id"]
    last = rows_[-1]
    under = [p for p in last["people"] if p["id"] not in at]
    for p in last["people"]:
        if p["id"] in at:
            cards[at[p["id"]]]["roles"].append({**last, "more": [], "even_more": 0})
    middle = [c for i, c in cards.items() if i != "budget"]
    place = next((n for n, c in enumerate(middle) if any(r["id"] == "problem" for r in c["roles"])), None)
    return {"top": cards["budget"], "middle": middle, "under": {"role": last, "people": under, "show": bool(under or last["more"]) or not last["people"]}, "below": "top" if place is None else str(place + 1)}


def _person(w: dict, i: str, today: dt.date) -> dict | None:
    """The panel for one person."""
    p = next((p for p in w["everyone"] if p["id"] == i), None)
    if not p:
        return None
    line, now = w["line"], [s for s in w["seats"] if any(x["id"] == i for x in s["people"])]
    left = any(x["person"] == i and x["state"] == "left" for x in w["picks"])
    mine = any(x["person"] == i and x["state"] == "in" for x in w["picks"])
    known = names(p)
    named = [s for s in _newest(w["good"], today) for x in [import_sheets.person_from_signal(s)] if x and names({**x, "id": ""}) & known - {""}]
    step, say = None, ""
    if left:
        say = "Left the company. Find who does this job now."
    elif p["stop"]:
        say = p.get("why_not") or "They must never be contacted."
    elif line and line["person"] and line["person"]["contact_id"] == p.get("id"):
        step, say = next_step(w), CFG["answers"][w["state"]] + "." + (f" {w['state_why']}" if w["state_why"] else "")
    elif reach(p) == ["No way yet"]:
        say, step = "Find the profile first.", {"say": "Find the profile", "link": _find(f"{p['first']} {p['last']}", w["account"]["name"])}
    elif line and line["person"]:
        say = f"Write to {line['person']['name']} first."
    else:
        say = w["state_why"]
    team = people.team(p.get("title", ""), p.get("team", ""))
    return {**_show(p), "why": people.why({**p, "team": team, "by_pat": mine}, w["kind"]), "sure": "Set by Pat" if mine else committee.sure(p), "left": left, "roles": [{"id": s["id"], "name": s["name"]} for s in now],
            "signals": [{"id": s["id"], "short": s["short"], "text": s["text"], "date": s["date"]} for s in named], "touches": touches.only(w["touches"], i), "step": step, "say": say}


def wanted(db, account_id: str, today: dt.date | None = None) -> dict | None:
    """What agents/finder.py needs to look for people. home: the entry that holds the people of this company, which can be another one than the page (engine/same.py)."""
    d = load(db, account_id)
    a = d["accounts"].get(account_id)
    if not a:
        return None
    w = work_out(a, d, today or dt.date.today())
    return {"id": account_id, "home": w["same"][0] if w["same"] else account_id, "name": a["name"], "names": [a["name"], *json.loads(a["aliases"] or "[]")], "website": domain(a["website"] or ""), "sector": a["sector"] or "", "people": a["people"], "mails": sorted(m for m, n in collections.Counter(domain(p.get("email") or "") for p in w["everyone"] if not p["id"].startswith(("found:", "signal:"))).items() if m and n > 1),
            "country": (w["best"] or {}).get("country") or a["country"] or "", "seat": a["country"] or "", "kind": w["kind"], "everyone": w["everyone"], "blocked": d["blocked"], "best": w["best"],
            "empty": [s["id"] for s in w["seats"] if all(p["stop"] for p in s["people"])], "look_for": {s["id"]: s["look_for"] for s in w["seats"]}}


GUIDE = json.loads((pathlib.Path(__file__).parent.parent / "config" / "roles.json").read_text())
SIGNS = [(name, re.compile(rx, re.I)) for name, rx in GUIDE["signs"]]


def signs(profile_: dict) -> list[tuple[str, list[str]]]:
    """What on the profile fits our work: [(what it says about them, the words that stand there)]. No word, no sign."""
    now = [j for j in profile_["jobs"] if not j["to"]] or profile_["jobs"][:1]
    text = " . ".join([profile_["headline"], profile_["about"], *profile_["skills"], *(f"{j['title']} . {j['text']}" for j in now)])
    out = [(name, list(dict.fromkeys(m[0].strip().lower() for m in rx.finditer(text)))[:4]) for name, rx in SIGNS]
    return [(n, w) for n, w in out + [("Technologies", [t for t, rx in TECH if rx.search(text)][:10])] if w]


def the_person(db, account_id: str, i: str, today: dt.date | None = None) -> dict | None:
    """The profile page of one person: what they say about their work, what our guide says about the role, and what we did so far."""
    today = today or dt.date.today()
    w = _open(db, account_id, today)
    if w:
        w["touches"] = _touches(db, w, today)
    p = _person(w, i, today) if w else None
    if not p:
        return None
    r = db.execute("select * from profiles where slug = ?", (p["profile"],)).fetchone() if p["profile"] and not p["stop"] else None
    mine = r and {**dict(r), "skills": json.loads(r["skills"]), "jobs": json.loads(r["jobs"])}
    if not mine and (p["headline"] or p["about"]) and not p["stop"]:                                                    # the little that came with Find people
        mine = {"headline": p["headline"], "about": p["about"], "place": "", "skills": [], "jobs": [], "at": ""}
    said = bool(mine and (mine["headline"] or mine["about"] or mine["jobs"]))
    now = next((j for j in mine["jobs"] if not j["to"]), None) if said else None
    team = people.team(p.get("title", ""), p.get("team", ""))
    leads = people.level(p.get("title", ""), p.get("level", "")) in ("C-Level", "VP", "Head", "Director")
    guide_ = GUIDE["roles"].get("Engineering Management" if team == "Engineering Leadership" and not leads else team)
    best, near = w["best"], {}
    for s in w["seats"]:                                                                                             # who else has a say there, so that one can go from person to person
        for x in s["people"]:
            if x["id"] != p["id"]:
                near.setdefault(x["id"], {**_show(x), "roles": []})["roles"].append(s["name"])
    known_jobs = persons.jobs(db, i)
    return {**_head(w), "jobs": known_jobs if len(known_jobs) > 1 else [], "score": w["line"]["score"] if w["line"] else None, "near": list(near.values())[:6], "p": {**p, "team": team}, "asked": bool(r), "profile": mine if said else None, "now": now, "signs": signs(mine) if said else [], "guide": guide_, "seat": [{**x, "does": next(s["does"] for s in w["seats"] if s["id"] == x["id"])} for x in p["roles"]],
            "reason": best and {"id": best["id"], "short": best["short"], "text": best["text"], "date": best["date"], "ask": best["ask"], "offer": best["offer"]}}


def the_committee(db, account_id: str, q: dict, today: dt.date | None = None) -> dict | None:
    """q: person (whose panel is open), q and team (search below the roles), page"""
    today = today or dt.date.today()
    w = _open(db, account_id, today)
    if not w:
        return None
    if q.get("person"):
        w["touches"] = _touches(db, w, today)
    name = w["account"]["name"]
    seated = {p["id"] for s in w["seats"] for p in s["people"]}
    left = {p["person"] for p in w["picks"] if p["state"] == "left"}
    everyone_ = {}
    for p in w["everyone"]:
        everyone_.setdefault(p["id"], p)
    levels = list(people.CFG["level_points"])
    rest = [{**_show(p), "team": people.team(p.get("title", ""), p.get("team", "")), "left": p["id"] in left, "rank": levels.index(lv) if lv in levels else len(levels)} for p in everyone_.values() if p["id"] not in seated for lv in [people.level(p.get("title", ""), p.get("level", ""))]]
    rest.sort(key=lambda p: (p["left"], p["rank"], p["name"].lower(), p["id"]))
    words = plain(q.get("q", "")).split()[:6]
    found = [p for p in rest if all(x in plain(f"{p['name']} {p['title']}") for x in words)]
    teams = collections.Counter(p["team"] or "-" for p in found)
    found = [p for p in found if not q.get("team") or (p["team"] or "-") == q["team"]]
    pages = max(1, -(-len(found) // SOMEONE))
    page = q.get("page", "")
    n = min(max(1, int(page) if page.isascii() and page.isdigit() and len(page) < 7 else 1), pages)
    shown = {p["id"]: p for s in w["seats"] for p in s["people"]}
    missing = [{"what": s["name"], "say": f"Nobody found yet. Look for: {s['look_for']}", "do": "Search on LinkedIn", "link": _find(s["look_for"], name)} for s in w["seats"] if not s["people"]]
    missing += [{"what": f"{p['first']} {p['last']}".strip(), "say": "We have no way to reach them yet", "do": "Find the profile", "link": _find(f"{p['first']} {p['last']}", name)} for p in shown.values() if reach(p) == ["No way yet"] and not p["stop"]]
    missing += [{"what": s["name"], "say": f"We must not write to the one we know. Look for someone else: {s['look_for']}", "do": "Search on LinkedIn", "link": _find(s["look_for"], name)} for s in w["seats"] if s["people"] and all(p["stop"] for p in s["people"])]
    who = {i: f"{p['first']} {p['last']}".strip() for i, p in everyone_.items()}
    role = {r["id"]: r["name"] for r in committee.ROLES}
    changes = [{"person": p["person"], "role": p["role"], "say": {"in": f"{who[p['person']]} is in “{role.get(p['role'], '')}”", "out": f"{who[p['person']]} is not in “{role.get(p['role'], '')}”", "left": f"{who[p['person']]} left the company"}[p["state"]]} for p in w["picks"] if p["person"] in who]
    seats = [{**s, "link": _find(s["look_for"], name)} for s in w["seats"]]
    slugs = sorted({profile(p) for p in shown.values()} - {""})
    asked = {r[0] for r in db.execute(f"select slug from faces where slug in ({', '.join('?' * len(slugs))})", slugs)} if slugs else set()
    table = rows(seats, asked)
    return {**_head(w), "late": sorted({p["profile"] for r in table for p in r["people"] if p["late"]}), "first": (w["line"] and w["line"]["person"] or {}).get("contact_id", ""), "seats": [{"id": s["id"], "name": s["name"], "found": bool(s["people"])} for s in seats], "rows": table, "tree": tree(table), "roles": [(r["id"], r["name"]) for r in committee.ROLES], "filled": sum(bool(s["people"]) for s in seats), "missing": missing, "changes": changes, "person": _person(w, q["person"], today) if q.get("person") else None,
            "rest": {"rows": found[(n - 1) * SOMEONE:n * SOMEONE], "found": len(found), "all": len(rest), "page": n, "pages": pages, "teams": teams.most_common()}}


def choose(db, account_id: str, person: str, role: str, what: str, today: dt.date | None = None) -> bool:
    """Pat's choice. what: in | out | left | undo. -> False when the company, the person or the role is not known"""
    w = _open(db, account_id, today or dt.date.today())
    sizes = {r["id"]: r["max"] for r in committee.ROLES}
    if not w or what not in ("in", "out", "left", "undo") or (role not in sizes and not (what in ("left", "undo") and role == "")) or person not in {p["id"] for p in w["everyone"]}:
        return False
    role = "" if what == "left" else role
    said = {r[0] for r in db.execute("select person from committee where account_id = ? and chosen_by = 'profile' and state = 'left'", (account_id,))}
    old = [r[0] for r in db.execute("select person from committee where account_id = ? and role = ? and chosen_by = 'Pat' and state = 'in' and person <> ? order by at desc, person", (account_id, role, person))]
    with db:
        for x in names(next(p for p in w["everyone"] if p["id"] == person)):                                         # also the id from before the people file
            db.execute("delete from committee where account_id = ? and role = ? and person = ?", (account_id, role, x))
        if what == "in":
            for x in names(next(p for p in w["everyone"] if p["id"] == person)):                                     # back in a role means back in the company
                db.execute("delete from committee where account_id = ? and role = '' and person = ?", (account_id, x))
            for x in old[sizes[role] - 1:]:
                db.execute("delete from committee where account_id = ? and role = ? and person = ?", (account_id, role, x))
        if what != "undo":
            db.execute("insert into committee(account_id, person, role, chosen_by, state) values (?,?,?,'Pat',?)", (account_id, person, role, what))
        if what == "undo" and person in said:                                                                        # the profile says that they left, and a person knows better (agents/leavers.py)
            db.execute("insert or ignore into committee(account_id, person, role, chosen_by, state) values (?,?,'','Pat','stays')", (account_id, person))
    refresh(db, account_id, today)
    return True


# ---- the signal history ----

ANSWERS = {"right": "Right", "wrong company": "Wrong company", "not a real reason": "Not a real reason"}


def _how(s: dict) -> str:
    """How we know that the signal is about this company."""
    if s["page"] == "named":
        return "We opened the page and it names the company."
    if s["own"]:
        return (s["how"] or "Not known yet").rstrip(".") + {"certain": ".", "likely": ". Likely, not certain.", "check": ". Not sure, please check."}.get(s["matched"], ".")
    return {"not named": "We opened the page, but it does not name the company.", "gone": "The page is gone, so we could not check it.", "said no": "The site did not let us open the page.", "no answer": "The page did not open."}.get(s["page"], f"It came with the signal sheet, which says: {s['checked']}. The engine has not checked it yet." if s["checked"] else "It came with the signal sheet. Nobody has checked it yet.")


def weeks(signals: list[dict], today: dt.date) -> dict | None:
    """How strong the reason to talk was in the last 12 months, with the same score.reason as today's score. None when there is too little to draw.
    line: once a week. path: the same, and also the day of each signal and the day before, so that the line goes up on the day of the signal and not in the week before."""
    dated = [s for s in signals if s["date"] and s["date"] <= today.isoformat()]
    good = [s for s in dated if s["answer"] not in WRONG and s["use"] not in ("Closed", "Not our market or size")]   # 'Too old' was new once
    first = today - dt.timedelta(days=7 * 52)
    dots = [s for s in good if s["date"] > first.isoformat()]
    if len(dated) < 3 or not dots:
        return None

    def at(d):
        t = d.isoformat()
        return score.reason([s for s in good if s["date"] <= t and (d < today or s["use"] != "Too old")], d)

    line = []
    for n in range(53):
        end = first + dt.timedelta(days=7 * n)
        r = at(end)
        line.append({"date": end.isoformat(), "points": r["points"], "from": r["best"]["signal"]["short"] if r["best"] else ""})
    begin = next((n for n, p in enumerate(line) if p["points"] or p["date"] >= min(s["date"] for s in dots)), 0)
    begin = max(0, min(begin - 2, 52 - CFG["chart_weeks"]))                                                          # empty months before the first signal say nothing and press the rest together
    line, first = line[begin:], first + dt.timedelta(days=7 * begin)
    path = {p["date"]: p["points"] for p in line}
    for d in {day(s["date"]) - dt.timedelta(days=n) for s in dots for n in (0, 1)}:
        if first < d < today and d.isoformat() not in path:
            path[d.isoformat()] = at(d)["points"]
    small = lambda s, p: {"id": s["id"], "short": s["short"], "date": s["date"], "points": p}
    parts = [small(a["signal"], a["points"]) for a in r["added"]]
    if r["best"]:
        parts.insert(0, small(r["best"]["signal"], r["points"] - sum(p["points"] for p in parts)))                   # so that the parts always add up to the number on the page
    since = lambda s: (day(s["date"]) - first).days
    return {"line": line, "path": [{"day": (day(d) - first).days, "points": p} for d, p in sorted(path.items())], "max": score.CFG["max"]["reason"], "cut": begin > 0, "before": line[-5]["points"], "parts": parts,
            "dots": [{**small(s, round(score.points(s, day(s["date"]))["points"])), "day": since(s), "at": path[s["date"]], "rise": path[s["date"]] - path.get((day(s["date"]) - dt.timedelta(days=1)).isoformat(), 0)} for s in sorted(dots, key=lambda s: (s["date"], int(s["id"])))]}


def _wide(name: str) -> float:
    """About how wide a name is in the chart, never less than it really is. Checked in a browser with all names in config/scoring.json."""
    return 4 + sum(12.4 if c in "mwMW" else 4.8 if c in "ijlI.,' " else 6 if c in "frt" else 10 if c.isupper() else 8 for c in name)


def _flags(c: dict, x, left: int, width: int) -> tuple[dict, int]:
    """Places for names in rows over the chart, each with a pole down to its day. First come the signals that count today, then the ones that moved the line most.
    No name covers another name or a pole. Several ways to place them are tried, and the one with the most names wins. -> id: place, and the number of rows"""
    today, few = [p["id"] for p in c["parts"]], len(c["dots"]) <= CFG["chart_names"]
    order, seen = [], set()
    for d in sorted(c["dots"], key=lambda d: (today.index(d["id"]) if d["id"] in today else 9, -d["rise"], -d["points"], -d["day"])):
        if d["short"] and (few or d["id"] in today or (d["rise"] > 0 and d["short"] not in seen)):                   # among many signals each name stands once, and only when the line went up with it
            order.append(d)
            seen.add(d["short"])

    def place(order: list, first: str, down: bool) -> dict:
        names, poles, flags = [[] for _ in range(CFG["chart_rows"])], [], {}
        for d in order:
            if len(flags) == CFG["chart_names"]:
                break
            at, wide = x(d["day"]), _wide(d["short"]) + (48 if width > 600 else 0)                           # the day is in the name on a wide screen
            sides = sorted(((at + 7, "right"), (at - 7 - wide, "left"), (min(max(at - wide / 2, left), width - wide), "over")), key=lambda s: (s[1] == "over", s[1] != first))
            for n, (a, side) in ((n, s) for n in (range(len(names) - 1, -1, -1) if down else range(len(names))) for s in sides):
                b = a + wide
                if a >= left and b <= width and all(b + 14 <= p or a >= q + 14 for p, q in names[n]) and not any(m > n and a - 5 < p < b + 5 for m, p in poles) and not any(p - 5 < at < q + 5 for row in names[:n] for p, q in row):
                    names[n].append((a, b))
                    poles.append((n, at))
                    flags[d["id"]] = {"row": n, "x": round(b if side == "left" else a, 1), "anchor": "end" if side == "left" else "start", "over": side == "over", "from": round(a, 1), "to": round(b, 1)}
                    break
        used = sorted({f["row"] for f in flags.values()})                                                            # empty rows go away
        return {i: {**f, "row": used.index(f["row"])} for i, f in flags.items()}

    by_day = sorted(order[:CFG["chart_names"]], key=lambda d: d["day"])
    flags = max((place(o, first, down) for o in (order, by_day, by_day[::-1]) for down in (False, True) for first in ("right", "left")), key=lambda f: ([i in f for i in today], len(f), -max((p["row"] for p in f.values()), default=0)))
    return flags, 1 + max((f["row"] for f in flags.values()), default=-1)


def drawing(c: dict, width: int, plot: int = 190) -> dict:
    """The chart as places on the screen: made twice, for a wide and for a narrow screen, so that letters keep their size.
    Each signal stands on the line, on its day. The most important ones have their name over the chart. A dot that would lie on another one is left out: the week and the list still name it."""
    left, right, row, days = 72, 52, 24, 7 * (len(c["line"]) - 1)
    x = lambda n: round(left + n / days * (width - left - right), 1)
    flags, rows = _flags(c, x, left, width)
    top = 34 + row * rows
    y = lambda p: round(top + (1 - p / c["max"]) * plot, 1)
    dots = []
    for d in sorted(c["dots"], key=lambda d: d["id"] not in flags):
        f, at = flags.get(d["id"]), x(d["day"])
        if f or all(abs(at - o["x"]) >= 11 for o in dots):
            say = top - 20 - row * f["row"] if f else 0
            dots.append({**d, "x": at, "y": y(d["at"]), "name": f and {**f, "y": say, "pole": say + 5 if f["over"] else say - 11}})
    dots.sort(key=lambda d: d["x"])
    first, months = dt.date.fromisoformat(c["line"][0]["date"]), []
    for n in range(days + 1):
        t = first + dt.timedelta(days=n)
        if t.day == 1 and x(n) < width - right - 44 and (not months or x(n) - months[-1]["x"] >= (56 if width < 600 else 72)):
            months.append({"x": x(n), "say": f"{t:%b}" + (f" {t.year}" if t.month == 1 or not (months or width < 600) else "")})
    line = " ".join(f"{x(p['day'])},{y(p['points'])}" for p in c["path"])
    weeks_ = []
    for n, p in enumerate(c["line"][1:], 1):
        new = list(dict.fromkeys(d["short"] for d in c["dots"] if 7 * (n - 1) < d["day"] <= 7 * n and d["short"]))
        weeks_.append({"x": x(7 * n - 7), "wide": round(x(7 * n) - x(7 * n - 7), 1), "at": x(7 * n), "y": y(p["points"]), "date": p["date"], "points": p["points"], "from": p["from"], "new": new[:3], "more": len(new[3:])})
    now = c["line"][-1]["points"]
    return {"width": width, "height": y(0) + 52, "left": left, "right": width - right, "top": top, "base": y(0), "line": line, "area": f"{left},{y(0)} {line} {width - right},{y(0)}", "weeks": weeks_, "end": {"x": width - right, "y": y(now), "say": now},
            "dots": dots, "months": months, "lines": [{"y": y(p), "say": p, "word": {0: "no reason", c["max"]: "strongest"}.get(p, "")} for p in range(0, c["max"] + 1, 25)]}


def history(db, account_id: str, q: dict, today: dt.date | None = None) -> dict | None:
    """q: kind, useful, new"""
    today = today or dt.date.today()
    w = _open(db, account_id, today)
    if not w:
        return None
    t, since = today.isoformat(), (today - dt.timedelta(days=CFG["new_days"])).isoformat()
    links = collections.defaultdict(list)
    for r in db.execute("select p.signal_id, p.link from proofs p join signals s on s.id = p.signal_id where s.account_id = ? order by p.link", (account_id,)):
        links[str(r[0])].append(r[1])
    main = {s["id"] for s in outreach.usable(w["now"])[0]}
    out, groups = [], []
    for s in _newest(w["signals"], today):
        k = score.kind(s)[0]
        if (q.get("kind") and q["kind"] != k) or (q.get("useful") and s["id"] not in main) or (q.get("new") and not any(since <= x <= t for x in (s["date"], s["saved"]) if x)):
            continue
        urls = [u for u in dict.fromkeys(web(x) for x in [s["link"], *links[s["id"]]]) if u]
        out.append({"id": s["id"], "date": s["date"], "short": s["short"], "kind": score.CFG["kinds"][k]["name"], "text": s["text"], "means": s["means"], "words": s["words"], "links": [{"link": u, "say": up.urlparse(u).hostname.removeprefix("www.")} for u in urls], "how": _how(s), "found": s["saved"], "added": s["added"],
                    "points": _points(s, today), "standing": standing(s, today), "answer": s["answer"], "wrong": s["answer"] in WRONG, "month": "No date" if not s["date"] else "Date in the future" if s["date"] > t else s["date"][:7]})
    for s in out:
        if not groups or groups[-1]["name"] != s["month"]:
            groups.append({"name": s["month"], "signals": []})
        groups[-1]["signals"].append(s)
    chart = weeks(w["signals"], today)
    here = {s["id"] for s in out}
    if chart:
        chart["dots"] = [{**x, "here": x["id"] in here} for x in chart["dots"]]
    kinds = collections.Counter(score.kind(s)[0] for s in w["signals"])
    return {**_head(w), "groups": groups, "found": len(out), "answers": ANSWERS, "kinds": [(k, score.CFG["kinds"][k]["name"], n) for k, n in kinds.most_common()], "now": chart and chart["line"][-1]["points"], "chart": chart, "charts": [drawing(chart, 1080), drawing(chart, 350)] if chart else [], "left_out": sum(1 for s in w["signals"] if not s["date"] or s["date"] > t or s["answer"] in WRONG or s["use"] in ("Closed", "Not our market or size"))}


def review(db, account_id: str, signal_id: str, answer: str, today: dt.date | None = None) -> bool:
    """Right, wrong company or not a real reason. An empty answer takes it back. -> False when this company has no such signal"""
    if not (signal_id.isascii() and signal_id.isdigit() and len(signal_id) < 10) or (answer and answer not in ANSWERS) or not db.execute("select 1 from signals where id = ? and account_id = ?", (int(signal_id), account_id)).fetchone():
        return False
    with db:
        db.execute("delete from signal_reviews where signal_id = ?", (int(signal_id),))
        if answer:
            db.execute("insert into signal_reviews(signal_id, answer) values (?,?)", (int(signal_id), answer))
    refresh(db, account_id, today)
    return True
