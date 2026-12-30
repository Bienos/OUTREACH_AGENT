"""Agent 1, the Searcher. Takes the sources that are due, reads them, keeps only what is new and matters, and puts it in 'finds' for the Matcher.
It never decides which company something belongs to, unless the source is the company's own page. It uses no AI, so a day of searching costs nothing in tokens."""
import collections
import concurrent.futures as cf
import datetime as dt
import itertools
import json
import re

from engine.text import tender_name

from . import store
from .readers import JOB_READERS, READERS, Refused, Web

CFG = json.loads((store.ROOT / "config" / "look_for.json").read_text())
NEVER = re.compile(CFG["never"], re.I)
NEWS = [(r["signal"], [re.compile(x, re.I) for x in r["all"]], re.compile(r["not"], re.I) if r.get("not") else None, r.get("title_only", False)) for r in CFG["news"]]
J = {k: re.compile(v, re.I) if isinstance(v, str) else v for k, v in CFG["jobs"].items()}
TOPIC, NOT_TENDER = re.compile(CFG["tender_topic"], re.I), re.compile(CFG["tender_never"], re.I)
OLD_NEWS_DAYS = 14


def sentence(text: str, spots: list[int]) -> str:
    """The words on the page that prove it."""
    a, b = max(0, min(spots) - 90), max(spots) + 160
    return ("…" if a else "") + text[a:b].strip() + ("…" if b < len(text) else "")


def news(title: str, body: str) -> list[tuple[str, str]]:
    """-> [(signal, proof)], at most two. The title decides first. The summary counts only when the title names one half of it."""
    if NEVER.search(title):
        return []
    text, out = f"{title}. {body[:900]}", []
    for name, need, no, title_only in NEWS:
        if no and no.search(title):
            continue
        hits = [n.search(title if title_only else text) for n in need]
        if all(hits) and any(h.start() < len(title) for h in hits) and max(h.start() for h in hits) - min(h.start() for h in hits) < 320:
            out.append((name, sentence(text, [h.start() for h in hits])))
    return out[:2]


def age(day: str, today) -> int | None:
    try:
        return (today - dt.date.fromisoformat(day)).days
    except ValueError:
        return None


def is_tech(title: str) -> bool:
    return bool(J["tech_title"].search(title)) and not J["not_title"].search(title)


def in_body(rx, body: str):
    """The first place that describes the work. 'Experience with legacy systems' is a wish for the person, not news about the company."""
    return next((m for m in rx.finditer(body) if not J["wish"].search(body[max(0, m.start() - 70):m.start()])), None)


def jobs(items: list[dict], today) -> list[dict]:
    """One company's job list -> a few signals about the company, not one per advert."""
    tech = [i for i in items if is_tech(i["title"]) and (not i.get("place") or J["place"].search(i["place"]))]         # only jobs in our markets
    out = []

    def add(signal, group, say, proof=""):
        group = sorted(group, key=lambda i: i["published"] or "", reverse=True)
        out.append(dict(group[0], item=f"{signal}|{'|'.join(sorted(i['item'] for i in group))}"[:400], signal=signal, title=say, proof=proof, body=" / ".join(f"{i['title']} ({i['published'] or 'no date'}) {i['link']}" for i in group[:6])))

    names = lambda g: ", ".join(dict.fromkeys(i["title"] for i in g[:3]))
    old = [i for i in tech if (age(i["published"], today) or 0) >= J["long_open_days"] and age(i["published"], today) <= 365]
    if len(old) >= J["long_open_count"]:                                       # one old advert is often a standing one
        old.sort(key=lambda i: i["published"])
        add("Jobs open for a long time", old, f"{len(old)} technology job{'s' if len(old) > 1 else ''} open for {J['long_open_days']} days or more: {names(old)}. The oldest since {old[0]['published']}.")
    new = [i for i in tech if i["published"] and age(i["published"], today) <= J["several_days"]]
    if len(new) >= J["several_count"]:
        add("Several open jobs", new, f"{len(new)} technology jobs in the last {J['several_days']} days: {names(new)}.")
    for key, signal, where in (("outside", "Works with outside teams", "body"), ("old_system", "Replacing an old system", "body"), ("contract", "Looks for contractors", "title"), ("leader", "Looks for a leader", "title")):
        g = [(i, in_body(J[key], i["body"]) if where == "body" else J[key].search(i["title"])) for i in tech]
        g = [(i, m) for i, m in g if m]
        if g:
            i, m = g[0]
            say = {"outside": "A job advert says the team works with outside suppliers", "old_system": "A job advert names an old system or a move", "contract": "Looks for people on a contract or for a fixed time", "leader": "Looks for a technology leader"}[key]
            add(signal, [x for x, _ in g], f"{say}: {names([x for x, _ in g])}.", sentence(i[where], [m.start(), m.end()]) if where == "body" else i["title"])
    return out


def look(source: dict, items: list[dict], known: set, today) -> tuple[list[dict], list[str]]:
    """-> (finds, items seen for the first time)"""
    fresh = [i for i in items if i["item"] not in known and i["title"]]
    first_visit = not known
    if source["reader"] in JOB_READERS:
        return jobs(items, today), [i["item"] for i in fresh]
    out = []
    for i in fresh:
        if source["reader"] in ("ted", "find_a_tender"):
            end = re.search(r"Closing date: (\d{4}-\d{2}-\d{2})", i["body"])
            if NOT_TENDER.search(i["title"]):
                continue
            if source["reader"] == "ted" and not TOPIC.search(" ".join(i["title"].split(" – ")[1:2]) or i["title"]):
                continue
            if not (end and dt.date.fromisoformat(end[1]) < today):
                out.append(dict(i, title=tender_name(i["title"]), signal="Purchase in planning" if i.get("plan") else "Open tender", proof=i["title"]))
            continue
        if source["reader"] == "verama":
            if is_tech(i["title"]):
                out.append(dict(i, signal="Looks for contractors", title=f"{i['company']} looks for: {i['title']}, through a broker", proof=i["title"]))
            continue
        if source["reader"] == "jobtech" or source.get("kind") == "Job adverts":
            if not i["company"] and " @ " in i["title"]:
                i["company"] = re.sub(r"\s*\[.*", "", i["title"].split(" @ ")[1]).strip()
            if i["company"] and is_tech(i["title"]):
                hit = next(((n, m) for k, n in (("outside", "Works with outside teams"), ("old_system", "Replacing an old system")) if (m := in_body(J[k], i["body"]))), None)
                if hit:
                    out.append(dict(i, signal=hit[0], proof=sentence(i["body"], [hit[1].start(), hit[1].end()])))
            continue
        a = age(i["published"], today)
        if a is not None and not -2 <= a <= OLD_NEWS_DAYS or a is None and first_visit:            # no date on a first visit: it may be years old
            continue
        out += [dict(i, signal=s, proof=p) for s, p in news(i["title"], i["body"])]
    return out, [i["item"] for i in fresh]


def pick(rows, limit: int) -> list[dict]:
    """One batch out of the line. Some sites allow only a few questions at a time: the rest of theirs waits for the next batch and takes no place in this one."""
    taken, out = collections.Counter(), []
    for r in rows:
        if len(out) >= limit:
            break
        shy = next((site for site in CFG["per_run"] if site in r["address"] or site == r["reader"]), None)
        taken[shy] += 1
        if shy is None or taken[shy] <= CFG["per_run"][shy]:
            out.append(dict(r))
    return out


def pause(source, found: bool) -> int:
    """Hours until the next visit. A company's own page that never gave a signal is read less often."""
    if source["account_id"] and not found and not source["find_count"]:
        return max(source["every_hours"], CFG["batch"]["quiet_hours"])
    return source["every_hours"]


def due(db, now: str, limit: int, readers: list[str] | None = None) -> list[dict]:
    q, a = "select * from sources where active = 1 and next_at <= ?", [now]
    if readers:
        q += f" and reader in ({','.join('?' * len(readers))})"
        a += readers
    return pick(db.execute(q + " order by next_at, every_hours", a), limit)


def rhythm(db, rows) -> int:
    """How often a source is read stands in config/sources.json. A source that is already in the database gets the new number too, and its turn comes sooner when the wait got shorter."""
    want, n = {r[0]: r[6] for r in rows}, 0
    for s in db.execute("select id, every_hours, last_at, last_state, next_at from sources").fetchall():
        hours = want.get(s["id"])
        if hours is None or hours == s["every_hours"]:
            continue
        turn = s["next_at"]
        if s["last_at"] and s["last_state"] == "read":                                                 # one that failed or said no keeps its longer wait
            turn = min(turn, (dt.datetime.fromisoformat(s["last_at"]) + dt.timedelta(hours=hours)).isoformat(timespec="seconds"))
        db.execute("update sources set every_hours = ?, next_at = ? where id = ?", (hours, turn, s["id"]))
        n += 1
    return n


def line(db, now: dt.datetime | None = None) -> dict:
    """What waits after this run, for the log. An empty Searcher is fine only when nothing is due."""
    now = now or dt.datetime.now()
    at = lambda hours: (now + dt.timedelta(hours=hours)).isoformat(timespec="seconds")
    turns = [r[0] for r in db.execute("select next_at from sources where active = 1 order by next_at")]
    return {"active": len(turns), "due now": sum(t <= at(0) for t in turns), "due in 6 hours": sum(t <= at(6) for t in turns), "due in 24 hours": sum(t <= at(24) for t in turns),
            "next": next((t for t in turns if t > at(0)), ""), "last read": db.execute("select max(last_at) from sources").fetchone()[0] or "",
            "rhythm": {f"{r[0]} h": r[1] for r in db.execute("select every_hours, count(*) from sources where active = 1 group by every_hours order by every_hours")}}


def run(db, limit=None, readers=None, web=None, today=None, workers=40, say=print) -> dict:
    today, web = today or dt.date.today(), web or Web()
    now = dt.datetime.now().isoformat(timespec="seconds")
    run_id, todo, n = store.start(db, "searcher"), due(db, now, limit or CFG["batch"]["sources"], readers), collections.Counter()
    known = {s["id"]: {r[0] for r in db.execute("select item from seen where source_id = ?", (s["id"],))} for s in todo}

    def one(s):
        return READERS[s["reader"]](web, s)

    with cf.ThreadPoolExecutor(workers) as ex:
        line, jobs_, k = iter(todo), {}, 0
        while True:                                                                                    # only a few sources in hand at a time, so that a small server does not run out of memory
            for s in itertools.islice(line, workers * 2 - len(jobs_)):
                jobs_[ex.submit(one, s)] = s
            if not jobs_:
                break
            f = next(iter(cf.wait(jobs_, return_when=cf.FIRST_COMPLETED).done))
            s, state, finds, new, items, k = jobs_.pop(f), "read", [], [], [], k + 1
            try:
                items = f.result()
                finds, new = look(s, items, known[s["id"]], today)
            except Refused as e:
                state = f"said no: {e}"
            except Exception as e:
                state = f"failed: {type(e).__name__} {str(e)[:80]}"
            ok = state == "read"
            wait = pause(s, bool(finds)) if ok else min(24 * 7, s["every_hours"] * 2 ** min(s["fails"] + 1, 4))
            with db:                                                                                   # one source, one step: seen and finds are saved together
                db.executemany("insert or ignore into seen(source_id, item) values (?, ?)", [(s["id"], i) for i in new])
                saved = 0
                if s["reader"] == "ted" and ok:                                                        # notices from before the whole text was read get it now
                    db.executemany("update signals set body = ? where source_id = ? and link = ? and length(coalesce(body, '')) < 60", [(i["body"][:3000], s["id"], i["link"]) for i in items if len(i["body"]) >= 60])
                for x in finds:
                    saved += db.execute("insert or ignore into finds(source_id, item, title, body, link, published, company, company_country, signal, proof) values (?,?,?,?,?,?,?,?,?,?)", (s["id"], x["item"], x["title"], x["body"][:3000], x["link"], x["published"], x["company"], x["country"] or s["country"], x["signal"], x["proof"][:600])).rowcount
                db.execute("update sources set last_at = ?, last_state = ?, next_at = ?, fails = case when ? then 0 else fails + 1 end, active = case when ? or fails < 5 then active else 0 end, read_count = read_count + ?, find_count = find_count + ? where id = ?",
                           (now, state, (dt.datetime.now() + dt.timedelta(hours=wait)).isoformat(timespec="seconds"), ok, ok, len(items), saved, s["id"]))
            n["sources read" if ok else "sources that said no" if state.startswith("said") else "sources that failed"] += 1
            n["items"] += len(items)
            n["new items"] += len(new)
            n["finds"] += saved
            if k % 250 == 0:
                say(k, dict(n), flush=True)
    store.finish(db, run_id, n)
    return dict(n)
