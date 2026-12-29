"""One company with everything the pages show, and the saved line per company for the list. Database rows become the form that outreach.build and score.reason expect. The pages take their numbers only from here."""
import collections
import datetime as dt
import json
import pathlib
import re
import urllib.parse as up

from . import committee, enrich, import_sheets, outreach, people, score
from .text import brand, day, first_link, key, plain, slug

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "company.json").read_text())
STATES = [*outreach.ORDER, *CFG["no_line"]]
WRONG = {"wrong company", "not a real reason"}
NOT_OPENED = re.compile(r"^(Name in the headline|Two companies in the headline|Named by the AI Reader)")            # the Matcher saw a headline or an AI answer, not the company's own word
TECH = [(t, re.compile(rf"(?<![\w.]){re.escape(t)}(?![\w#+])", 0 if re.fullmatch(r"[A-Z][A-Za-z]+|[A-Z/0-9]+", t) else re.I)) for t in CFG["technologies"]]
SIGNALS = """select s.id, s.account_id, s.signal, s.title, s.body, s.proof, s.link, s.published, s.source_id, s.how, s.sure as matched, s.fits as own_fits, s.saved_at,
  d.category, d.text, d.means, d.proof as checked, d.can_use, d.fits, d.country, d.person, d.title as person_title, d.sure as person_sure, d.why, d.linkedin, d.email, d.ask, d.offer, d.watch,
  c.state as page, r.answer, f.company_country
  from signals s left join signal_details d on d.signal_id = s.id and d.account_id = s.account_id left join checks c on c.signal_id = s.id left join signal_reviews r on r.signal_id = s.id left join finds f on f.id = s.find_id"""


def web(url: str) -> str:
    """Only http and https may be opened."""
    url = (url or "").strip()
    url = url if re.fullmatch(r"https?://\S+", url, re.I) else first_link(url)
    return url if up.urlparse(url).hostname else ""


def signal(r) -> dict:
    """A database row -> the form of engine/score.py and engine/outreach.py. Empty stays empty."""
    r, own = dict(r), r["source_id"] is not None
    t = lambda f: r[f] or ""
    if own:
        proof, use, fits = "Not opened yet" if NOT_OPENED.match(t("how")) else "Page opened", "Check the company first" if r["matched"] == "check" else "Yes", t("own_fits").capitalize()
    else:
        proof, use, fits = t("checked") or "Not opened yet", t("can_use"), t("fits")
    if r["page"] == "named":                                                                                         # the Checker opened the page and it names the company
        proof = "Page opened"
    date = day(t("published"))
    return {"id": str(r["id"]), "short": r["signal"], "category": t("category"), "text": t("text") or r["title"], "means": t("means"), "date": date.isoformat() if date else "", "proof": proof, "use": use, "fits": fits,
            "country": t("country") or t("company_country"), "link": web(t("link")), "ask": t("ask"), "offer": t("offer"), "watch": t("watch"),
            "person": t("person"), "title": t("person_title"), "sure": t("person_sure"), "why": t("why"), "linkedin": t("linkedin"), "email": t("email"),
            "own": own, "headline": r["title"], "words": t("proof"), "body": t("body"), "how": t("how"), "matched": r["matched"], "page": t("page"), "answer": t("answer"), "saved": str(r["saved_at"])[:10] if own else ""}


def _by_account(rows) -> dict:
    out = collections.defaultdict(list)
    for r in rows:
        out[r["account_id"]].append(dict(r))
    return out


def load(db, account_id: str | None = None) -> dict:
    """Everything that is needed to work out one company, or all of them."""
    where, args = (" where {}account_id = ?", (account_id,)) if account_id else ("", ())
    accounts = db.execute("select * from accounts" + (" where id = ?" if account_id else ""), args)
    return {"accounts": {r["id"]: {**dict(r), "new": str(r["state"]).startswith("new")} for r in accounts},
            "signals": {a: [signal(r) for r in rs] for a, rs in _by_account(db.execute(SIGNALS + where.format("s.") + " order by s.id", args)).items()},
            "people": _by_account(db.execute("select * from people" + where.format("") + " order by id", args)),
            "contacts": _by_account(db.execute("select * from contacts" + where.format("") + " order by date desc, id", args)),
            "picks": _by_account(db.execute("select * from committee" + (where.format("") + " and" if account_id else " where") + " chosen_by = 'Pat' order by at, person", args)),
            "blocked": {r[0] for r in db.execute("select value from blocks")},
            "groups": {b: r[0] for r in db.execute("select a.name from contacts c join accounts a on a.id = c.account_id where c.kind in ('open deal', 'in talks') order by a.name desc") for b in [brand(r[0])] if b}}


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


def _blocks(account_id: str, contacts: list[dict], d: dict) -> dict:
    has = lambda kind: {account_id} if any(c["kind"] == kind for c in contacts) else set()
    say = lambda kind, unknown: {account_id: next(c["what"] or unknown for c in contacts if c["kind"] == kind)} if has(kind) else {}
    wrote = [day(c["date"]) for c in contacts if c["kind"] == "written" and c["date"]]
    return {"open_deal": has("open deal"), "client": has("client"), "in_talks": has("in talks"), "colleague": say("colleague", "A colleague"), "queued": say("campaign", "name not known"),
            "contacted": {account_id: max(wrote)} if wrote else {}, "suppressed": d["blocked"], "groups": d["groups"]}


def work_out(account: dict, d: dict, today: dt.date) -> dict:
    """The outreach line, the five roles and the few facts that the list needs."""
    i = account["id"]
    signals, contacts, picks = d["signals"].get(i, []), d["contacts"].get(i, []), d["picks"].get(i, [])
    good = [s for s in signals if s["answer"] not in WRONG]
    who = everyone(good, d["people"].get(i, []), d["blocked"])
    gone = {p["person"] for p in picks if p["state"] == "left"}
    may = [p for p in who if not p["stop"] and p["id"] not in gone]
    line = outreach.build(account, good, may, _blocks(i, contacts, d), today) if good else None
    best = next((s for s in good if line and s["id"] == line["signal_id"]), None)
    kind, country = score.kind(best)[0] if best else "", (best or {}).get("country") or account["country"] or ""
    first = None
    if best:
        ask = (kind, country, account["people"], best["id"], account["sector"] or "", " ".join([best["short"], best["text"], best["offer"]]))
        first = people.choose(may, *ask)[0] or people.choose([p for p in who if p["id"] not in gone], *ask)[0]             # nobody we may write to: show who it would be, marked as such
    verdict = enrich.target(account, score.kind(best)[1] if best else 0, best["country"] if best else "")
    if best and best["fits"] == "Yes" and verdict[0] == "check":                                                      # as in outreach.build
        verdict = ("yes", verdict[1])
    state = line["state"] if line else "No good reason now" if good else "No signal yet"
    return {"account": account, "signals": signals, "good": good, "everyone": who, "contacts": contacts, "line": line, "best": best, "kind": kind, "state": state, "state_why": line["state_why"] if line else CFG["no_line"][state],
            "fits": verdict[0], "fits_why": verdict[1], "seats": committee.seats(who, first, picks, country, account["sector"] or "", kind)}


# ---- the list ----

def _row(w: dict, today: dt.date) -> dict:
    a, line, t = w["account"], w["line"], today.isoformat()
    main, support = outreach.usable(w["good"])
    fresh = [x for s in w["good"] for x in (s["date"], s["saved"]) if x and x <= t]
    return {"account_id": a["id"], "name": a["name"], "country": a["country"] or "", "sector": a["sector"] or "", "people": a["people"], "search": plain(" ".join([a["name"], *json.loads(a["aliases"] or "[]"), a["website"] or ""])),
            "signals": len(w["good"]), "state": w["state"], "state_why": w["state_why"], "score": line["score"] if line else None, "fits": w["fits"], "kinds": "|" + "|".join(sorted({score.kind(s)[0] for s in main + support})) + "|",
            "best": w["best"]["short"] if line else "", "best_text": w["best"]["text"] if line else "", "best_date": w["best"]["date"] if line else "", "seats": "".join("1" if s["people"] else "0" for s in w["seats"]),
            "last_contact": max((c["date"] for c in w["contacts"] if c["kind"] == "written"), default=""), "new_at": max(fresh, default="")}


def refresh(db, account_id: str | None = None, today: dt.date | None = None) -> int:
    """Works out the lines again and saves the ones that changed. -> how many changed"""
    today = today or dt.date.today()
    d = load(db, account_id)
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    old = {r["account_id"]: {k: r[k] for k in r.keys() if k != "at"} for r in db.execute("select * from lines" + (" where account_id = ?" if account_id else ""), (account_id,) if account_id else ())}
    rows = [r for a in d["accounts"].values() for r in [_row(work_out(a, d, today), today)] if old.get(a["id"]) != r]
    with db:
        if rows:
            names = list(rows[0])
            db.executemany(f"insert into lines({', '.join(names)}) values ({', '.join('?' * len(names))}) on conflict (account_id) do update set {', '.join(f'{n} = excluded.{n}' for n in names[1:])}", [tuple(r.values()) for r in rows])
        db.execute("update lines set at = ?" + (" where account_id = ?" if account_id else ""), (now, account_id) if account_id else (now,))
    return len(rows)


SORTS = {"score": "score is null, score desc, name, account_id", "newest": "new_at desc, score is null, score desc, account_id", "name": "lower(name), account_id", "contact": "last_contact desc, name, account_id"}
COMMITTEE = {"complete": "Complete", "missing": "Someone is missing", "nobody": "Nobody found"}
PER_PAGE = 50


def _like(word: str) -> str:
    return "%" + re.sub(r"([!%_])", r"!\1", word) + "%"


def companies(db, q: dict, today: dt.date | None = None) -> dict:
    """One page of the list. q: q, state, country, sector, fits, kind, committee, new, sort, page. Anything we don't know is left out."""
    today, where, args = today or dt.date.today(), [], []
    words = [_like(w) for w in plain(q.get("q", "")).split()[:6]]
    if words:                                                                                                        # all words in the company, or all of them in one person's name
        ours, theirs = (" and ".join([f"{t}.search like ? escape '!'"] * len(words)) for t in ("l", "p"))
        where.append(f"(({ours}) or exists (select 1 from people p where p.account_id = l.account_id and {theirs}))")
        args += words * 2
    else:
        where.append("l.signals > 0")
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
    pages = max(1, -(-found // PER_PAGE))
    page = q.get("page", "")
    n = min(max(1, int(page) if page.isascii() and page.isdigit() and len(page) < 7 else 1), pages)
    sort = q.get("sort") if q.get("sort") in SORTS else "score"
    rows = [dict(r) for r in db.execute(f"select l.*{cond} order by {SORTS[sort]} limit {PER_PAGE} offset {(n - 1) * PER_PAGE}", args)]
    if words and rows:                                                                                               # say who was found, or the row makes no sense
        ids = [r["account_id"] for r in rows]
        hit = _by_account(db.execute(f"select account_id, first, last, title from people p where account_id in ({', '.join('?' * len(ids))}) and {theirs} order by id", [*ids, *words]))
        for r in rows:
            r["who"] = [f"{p['first']} {p['last']}, {p['title']}" for p in hit.get(r["account_id"], [])[:2]]
    count = lambda f: [(r[0], r[1]) for r in db.execute(f"select {f}, count(*) from lines where signals > 0 group by {f} order by 2 desc, 1")]
    states = dict(count("state"))
    kinds = db.execute("select " + ", ".join(f"sum(case when kinds like '%|{k}|%' then 1 else 0 end)" for k in score.CFG["kinds"]) + " from lines where signals > 0").fetchone()
    return {"rows": rows, "found": found, "page": n, "pages": pages, "sort": sort, "ready": states.get("Ready", 0), "with_signal": sum(states.values()), "at": db.execute("select min(at) from lines").fetchone()[0] or "",
            "choices": {"state": [(s, states[s]) for s in STATES if s in states], "country": count("country"), "sector": count("sector"), "fits": count("fits"), "kind": [(k, v["name"], int(c or 0)) for (k, v), c in zip(score.CFG["kinds"].items(), kinds)]}}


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
    return "Link not opened yet" if s["proof"] == "Not opened yet" else ""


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
    elif line["state"] == "One step missing" and line["steps"]:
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


CONTACT = {"written": "We wrote to them", "campaign": "In a campaign", "open deal": "Open deal in Pipedrive", "client": "Client", "in talks": "In talks", "colleague": "Owner in Pipedrive"}


def _watch(w: dict, today: dt.date) -> list[str]:
    line, out = w["line"], []
    if w["best"]:
        s = w["best"]
        out += [s["watch"]] if s["watch"] and s["watch"] != w["state_why"] else []
        if s["date"] > today.isoformat():
            out.append("The date of the best signal is in the future. Check the date.")
        if s["page"] == "gone":
            out.append("The page behind the best signal is gone.")
        if s["matched"] == "check" and s["own"] and "right company" not in w["state_why"]:
            out.append("We are not sure that the best signal is about this company.")
    if line:
        out += [f"{x}." for x in line["steps"] if f"{x}." != w["state_why"]]
    stop = [f"{p['first']} {p['last']}".strip() for s in w["seats"] for p in s["people"] if p["stop"]]
    stop += [n for p in w["everyone"] if p["stop"] and p.get("from_signal") for n in [f"{p['first']} {p['last']}".strip()]]
    out += [f"Don’t write to {n}." for n in dict.fromkeys(stop)]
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


def one(db, account_id: str, today: dt.date | None = None) -> dict | None:
    """Everything the company page shows. None when we don't know the company."""
    today = today or dt.date.today()
    d = load(db, account_id)
    a = d["accounts"].get(account_id)
    if not a:
        return None
    w = work_out(a, d, today)
    line, best, top = w["line"], w["best"], score.CFG["max"]
    parts = [{"name": n, "points": line["parts"][k][0], "max": top[m], "say": line["parts"][k][1]} for k, m, n in (("reason", "reason", "Reason to talk"), ("fit", "fit", "Fits us"), ("person", "person", "Right person"))] if line else []
    if line and not line["person"]:
        parts[2]["points"] = None                                                                                     # nobody found is not a zero
    origin = (a["origin"] or "").strip()
    origin = origin[:1].upper() + origin[1:]
    why = line and {"text": best["text"], "short": best["short"], "kind": line["kind"], "date": best["date"], "link": best["link"], "means": line["means"], "offer": line["offer"], "ask": line["ask"], "standing": standing(best, today)}
    newest = [{"short": s["short"], "text": s["text"], "date": s["date"], "link": s["link"], "standing": standing(s, today), "points": 0 if s["answer"] in WRONG else score.points(s, today)["points"], "wrong": s["answer"] in WRONG} for s in _newest(w["signals"], today)[:5]]
    roles = [{**s, "people": [{**p, "name": f"{p['first']} {p['last']}".strip(), "linkedin": web(p.get("linkedin", "")), "reach": reach(p)} for p in s["people"]]} for s in w["seats"]]
    return {"id": a["id"], "name": a["name"], "country": a["country"] or "", "sector": a["sector"] or "", "people": a["people"], "website": web("https://" + re.sub(r"^https?://", "", a["website"], flags=re.I) if a["website"] else ""),
            "state": w["state"], "answer": CFG["answers"][w["state"]], "state_why": w["state_why"], "score": line["score"] if line else None, "parts": parts, "step": next_step(w), "why": why, "newest": newest, "signals": len(w["signals"]),
            "known": known(w["good"], today), "watch": _watch(w, today), "seats": roles, "who": _short(roles), "know": len({p["id"] for p in w["everyone"]}),
            "write_to": line["person"] if line else None, "contacts": [{"say": CONTACT[c["kind"]], "what": c["what"], "date": c["date"], "link": web(c["source"])} for c in w["contacts"]],
            "facts": [{"name": n, "value": a[f], "source": origin or "Not known yet"} for f, n in (("website", "Website"), ("country", "Country"), ("sector", "Sector"), ("people", "People"))], "fits": w["fits"], "fits_why": w["fits_why"]}
