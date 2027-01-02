"""What the website shows. 'collect' counts everything from the database once, 'view' picks what one page needs, 'page' writes it.
The pages hold company data, so they are only shown behind the password and never saved in Git."""
import base64
import collections
import datetime as dt
import gzip
import hashlib
import html
import io
import itertools
import json
import os
import pathlib
import re
import statistics
import sys
import urllib.parse as up

from . import activity, alarm, demand, enrich, ideas, letter, linkedin, message, outreach, plans, polish, score, talks
from . import people as people_, who as who_                                         # both words are also names of values in here
from .text import first_link, key, slug, tender_name

HERE = pathlib.Path(__file__).parent.parent / "dashboard"
PAGES = {"/": ("overview", "Overview"), "/outreach": ("outreach", "Outreach"), "/messages": ("messages", "Messages"), "/sequences": ("sequences", "Campaigns"), "/ideas": ("ideas", "Your own campaign"), "/conversations": ("conversations", "Conversations"), "/results": ("results", "Results"), "/campaigns": ("campaigns", "In lemlist"), "/searches": ("searches", "Searches"), "/activity": ("activity", "Activity"), "/signals": ("signals", "Signals"), "/patterns": ("patterns", "Patterns"), "/checks": ("checks", "Checks"), "/how-to": ("how-to", "How to"), "/leads": ("leads", "Lead database"), "/ai": ("ai", "AI use")}
FLOW = json.loads((HERE.parent / "config" / "flow.json").read_text())                 # the three steps, their words and their pages. /companies and /people are their own program: web/app.py
AI = json.loads((HERE.parent / "config" / "ai.json").read_text())
KINDS = json.loads((HERE.parent / "config" / "source_kinds.json").read_text())["kinds"]
PER_PAGE = {"signals": 50, "sources": 50, "lines": 25, "messages": 25, "people": 50}
READER_NAMES = {"page": "News pages", "rss": "News feeds", "workable": "Job pages on Workable", **dict.fromkeys(("ted", "find_a_tender", "contracts_finder", "vergabe", "bzp", "simap"), "Tenders")}            # every other reader reads job pages
IDEA_SHOWS = 100                                       # companies that fit a campaign of Pat's own, on the page
BOX_SHOWS = 100                                        # people in one campaign box on the page
TO_READ = ("draft", "needs pat", "sending")            # texts that wait for a person
APPROVE = json.loads((HERE.parent / "config" / "approve.json").read_text())                                        # when it approves by itself, nobody waits for a person
FOUND_BY = json.loads((HERE.parent / "config" / "finds.json").read_text())["source"]["id"]                    # the AI web search
BY_HEADLINE = {"likely", "check"}                   # the company was found by its name in a headline, not named by the source


BOXES = json.loads((HERE.parent / "config" / "lemlist.json").read_text())["campaigns"]                      # one set of categories from the signal to the campaign
GROUPS = {**{g: (c["name"], c["say"]) for g, c in BOXES.items()}, "tender": ("Tenders", "Purchases with their own rules. Answer the notice, don’t send a cold message.")}
BOX_OF_NAME = {v["name"]: message.BOXES[k] for k, v in score.CFG["kinds"].items() if k in message.BOXES}          # a line of Outreach holds the name of the reason, not its id
STAGE_OF = {"In lemlist": "sent", "Ready": "ready", "One step missing": "missing", "Ask first": "ask", "Wait": "rest", "Tender": "tender"}          # everything else is 'no'


def group_of(kind: str, signal: str) -> str:
    """The tab on Signals. Tenders are apart, because they are many and nobody gets a cold message for them."""
    return "tender" if signal in outreach.TENDERS else message.BOXES[kind]


def _place(path: str) -> tuple[int, dict | None]:
    """-> (number of the step, the step). The companies and the engine room have no number, the start page has no step."""
    for n, s in enumerate(FLOW["steps"], 1):
        if any(p == path for p, _ in s["pages"]):
            return n, s
    return 0, next((g for g in (FLOW["book"], FLOW["room"]) if any(p == path for p, _ in g["pages"])), None)


def menu(path: str) -> str:
    """The path of three steps at the top of every page, then the companies and the people, which are no step and always there."""
    _, here = _place(path)
    link = lambda s, words, kind="": f'<a{kind} href="{s["pages"][0][0]}"{" aria-current=step" if s is here else ""} data-step="{s['id']}">{words}</a>'
    steps = "".join(f"<li>{link(s, f'<i>{i}</i>' + s['name'])}</li>" for i, s in enumerate(FLOW["steps"], 1))
    icon = lambda d: f'<i class="icon" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="2">{d}</svg></i>'
    signs = {"/companies": '<path d="M3 16V3h7v13M10 7h5v9M1 16h16M6 6v0M6 9v0M6 12v0"/>', "/people": '<circle cx="9" cy="6" r="3"/><path d="M3 16c0-4 2-6 6-6s6 2 6 6"/>'}
    book = FLOW["book"]["pages"]
    at = next((p for p, _ in book[:2] if p == path), book[1][0]) if here is FLOW["book"] else ""          # the pages behind the first two belong to the people
    books = "".join(f'<a class="book" href="{p}"{" aria-current=page" if p == at else ""}>{icon(signs[p])}{t}</a>' for p, t in book[:2])
    first, _, rest = FLOW["room"]["name"].partition(" ")                                  # a phone has room for one word
    return f'<a href="/"{" aria-current=page" if path == "/" else ""}>{icon('<path d="M2 9l7-6 7 6M4 8v7h10V8"/>')}Start</a><ol>{steps}</ol>{books}{link(FLOW["room"], icon('<path d="M2 5h14M2 13h14"/><circle cx="6" cy="5" r="2"/><circle cx="12" cy="13" r="2"/>') + f'<span>{first}<span class="long"> {rest}</span></span>', ' class="room"')}'


FIND = '''<form class="find" action="/search" role="search"><input type="search" name="q" placeholder="Search everything" aria-label="Find a company, a person, a signal or a message" autocomplete="off"><button aria-label="Search"><svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><circle cx="7.5" cy="7.5" r="5.5"/><path d="M12 12l5 5"/></svg></button></form>'''


def bar(path: str) -> str:
    """The white bar on top of every page: the logo, the steps and one place to find a company. On a phone the steps stand at the bottom of the screen."""
    return f'<header class="bar"><div class="in"><a class="logo" href="/"><img src="/assets/logo-navy.svg" width="144" height="36" alt="The Codest. In code we trust"></a><nav class="path" aria-label="Steps">{menu(path)}</nav>{FIND}{polish.SWITCH}</div></header>'


def crumbs(path: str, inside: bool = False) -> str:
    """Which step this is, and the pages inside it. inside: one level below 'path', for example one company."""
    n, here = _place(path)
    if not here:
        return ""
    pages = "".join(f'<a href="{p}"{(" class=on" if inside else " aria-current=page") if p == path else ""}><b>{t}</b><small>{FLOW["tabs"][p]}</small></a>' for p, t in here["pages"])
    return f'<nav class="crumbs" aria-label="Pages of this step"><span>{f"Step {n} of {len(FLOW['steps'])}: " if n else ""}{here["name"]}</span><div>{pages}</div></nav>'


def guide(path: str) -> str:
    """Under the head: what the tool does in this step, and what you do."""
    n, here = _place(path)
    return f'<aside class="guide" aria-label="About this step"><div class="in"><p><b>The engine</b>{here["engine"]}</p><p><b>You</b>{here["you"]}</p></div></aside>' if n else ""


def onward(path: str) -> str:
    """At the end of the page: the next step. After the last one it begins again."""
    n, here = _place(path)
    if not n:
        return ""
    s = FLOW["steps"][n % len(FLOW["steps"])]
    return f'<nav class="onward" aria-label="Next step"><div class="in"><p><b>{"Next" if n < len(FLOW["steps"]) else "And again"}: {s["question"]}</b>{s["you"]}</p><a class="btn" href="{s["pages"][0][0]}">{n % len(FLOW["steps"]) + 1}. {s["name"]}</a></div></nav>'


def source_state(state: str, last_at, items: int = 1) -> tuple[str, str]:
    """-> (read | empty | no | failed | never, the reason in plain words). empty: it opens, but it never showed us anything, so it does not work for us"""
    s = state or ""
    if not last_at:
        return "never", "Not read yet, waiting for its turn"
    if s == "read":
        return ("read", "") if items else ("empty", "Opens, but nothing was ever found on it")
    if "slow down" in s or "429" in s:
        return "no", "Asked us to slow down"
    if "robots.txt" in s:
        return "no", "Its rules (robots.txt) say no"
    if s.startswith("said no"):
        return "no", "Refused to answer"
    if " 404 " in s or " 410 " in s:
        return "failed", "The page is gone, needs a new address"
    return "failed", "No connection or an error on their side"


def trust(own: bool, sure: str, check: str) -> str:
    """One answer for every signal, wherever it came from: ok | read | gone | closed | waiting"""
    if own:                                                                            # 'named' stands here only after the strict check of agents/checker.py
        return "read" if sure in BY_HEADLINE and check != "named" else "ok"
    return {"named": "ok", "not named": "read", "gone": "gone", "waiting": "waiting"}.get(check, "closed")


def _stage(run, newest: int = 0, clock: dt.datetime | None = None) -> dict:
    """newest: the number of the last run of any agent. They work one after the other, so an open run is only at work when nobody started after it."""
    if not run:
        return {"tone": "off", "say": "Has not run yet"}
    if not run["ended"] and run["id"] == newest and clock and clock - _utc(run["started"]) < dt.timedelta(hours=1):
        return {"tone": "now", "say": "Working now"}
    if run["ended"]:
        return {"tone": "good", "say": "Finished its last run"}
    return {"tone": "look", "say": "Did not finish its last run"}


def order(db, today: dt.date) -> dict:
    """Which reason tends to come first at the same company. The many signal names are put into the reasons of config/scoring.json, weak ones do not count, and each company counts once.
    What companies want stands in engine/demand.py."""
    cfg, names = score.CFG["patterns"], {k: v["name"] for k, v in score.CFG["kinds"].items()}
    since, firms = (today - dt.timedelta(days=cfg["days"])).isoformat(), {}
    for r in db.execute("select s.account_id, s.signal, s.published, a.name, a.country, a.sector, a.people from signals s join accounts a on a.id = s.account_id where s.published >= ? and s.published <= ? order by s.id", (since, today.isoformat())):
        day, p = score.day(r["published"]), score.points({"short": r["signal"], "date": r["published"], "proof": "Page opened"}, today)
        if day and p["base"] >= score.CFG["min_reason_points"]:
            f = firms.setdefault(r["account_id"], {"name": r["name"], "country": r["country"] or "", "sector": r["sector"] or "", "people": r["people"], "base": 0, "first": {}})
            f["base"] = max(f["base"], p["base"])
            f["first"][p["kind"]] = min(f["first"].get(p["kind"], day), day)
    ours, out = [f["first"] for f in firms.values() if enrich.target(f, f["base"])[0] in ("yes", "check")], []
    for a, b in {p for f in ours for p in itertools.combinations(sorted(f), 2)}:
        gaps = [(f[b] - f[a]).days for f in ours if a in f and b in f and f[a] != f[b]]
        if len(gaps) >= cfg["order_companies"]:
            ahead = sum(g > 0 for g in gaps)
            if ahead * 2 < len(gaps):
                a, b, ahead, gaps = b, a, len(gaps) - ahead, [-g for g in gaps]
            out.append({"first": a, "then": b, "share": round(100 * ahead / len(gaps)), "n": len(gaps), "days": round(statistics.median(g for g in gaps if g > 0))})
    return {"names": names, "order": sorted(out, key=lambda o: (-o["share"], -o["n"], o["first"], o["then"]))[:6], "order_companies": cfg["order_companies"]}


def plan(sources: list[dict], now: dt.datetime, hours=24) -> list[dict]:
    """The next batches as the Searcher will take them, one per hour. A source that is read in one of them is not counted again."""
    from agents import searcher
    b = searcher.CFG["batch"]
    start = now.replace(minute=b["minute"], second=0, microsecond=0)
    start += dt.timedelta(hours=start <= now)
    line, out = sorted((s for s in sources if s["active"]), key=lambda s: (s["next_at"], s["every_hours"])), []
    for h in range(hours):
        at = start + dt.timedelta(hours=h)
        batch = searcher.pick((s for s in line if s["next_at"] <= at.isoformat(timespec="seconds")), b["sources"])
        gone = {s["id"] for s in batch}
        line = [s for s in line if s["id"] not in gone]
        out.append({"at": at.isoformat(sep=" ", timespec="seconds"), "n": len(batch), "kinds": dict(collections.Counter(s["group"] for s in batch).most_common(4))})
    return out


def _utc(text) -> dt.datetime:
    return dt.datetime.fromisoformat(str(text)[:19].replace("T", " "))


MAIN = {"searcher": "new items", "matcher": "signals saved", "reader": "read", "scout": "saved", "checker": "links opened", "guard": "companies checked", "closer": "changed", "writer": "written", "lemlist": "answers"}          # what the small bars show


def day_of(runs: list[dict], agent: str, clock: dt.datetime) -> dict:
    """What one agent did in the last 24 hours: its runs, its numbers together, and one number for each hour."""
    mine, sums, hours = [], collections.Counter(), [None] * 24
    for r in runs:
        ago = int((clock - _utc(r["started"])).total_seconds() // 3600)
        if r["agent"] == agent and 0 <= ago < 24:
            mine.append(r)
            sums.update({k: v for k, v in r["numbers"].items() if isinstance(v, int)})
            hours[23 - ago] = (hours[23 - ago] or 0) + (r["numbers"].get(MAIN[agent]) or 0)
    return {"runs": len(mine), "numbers": dict(sums), "hours": hours}


def ai_use(db, today: dt.date) -> dict:
    """Tokens and what they cost, by day and by agent. A run without tokens is not counted. Runs from before the model was written down count with the model of today.
    The page names only the models in use now. What an older run cost is still counted with the price of its own model."""
    from agents import planner, reader_ai, replier, scout, writer
    since, model = today - dt.timedelta(days=AI["days"] - 1), {"reader": reader_ai.MODEL, "writer": writer.MODEL, "scout": scout.MODEL, "filler": scout.MODEL, "sorter": scout.MODEL, "adverts": scout.MODEL, "replier": replier.MODEL, "planner": planner.MODEL, "finder": scout.MODEL}
    days, sums = {(since + dt.timedelta(days=n)).isoformat(): collections.Counter() for n in range(AI["days"])}, {a: collections.Counter() for a in AI["agents"]}
    unknown, first, called = set(), "", lambda m: AI["prices"].get(m, {}).get("name", m)
    for r in db.execute("select agent, started, numbers from runs where agent in ('reader', 'writer', 'scout', 'filler', 'sorter', 'adverts') and started >= ? union all select 'replier', at, numbers from drafts where at >= ? union all select 'planner', at, numbers from ideas where at >= ? union all select 'finder', at, numbers from lookups where what = 'web' and at >= ? order by 2", (since.isoformat(),) * 4):
        n, a, day = json.loads(r["numbers"] or "{}"), r["agent"], str(r["started"])[:10]
        tokens = n.get("input_tokens", 0), n.get("output_tokens", 0)
        if not any(tokens) or day not in days:
            continue
        name = n.get("model") or model[a]
        price = AI["prices"].get(name)
        cost = n["usd"] if "usd" in n else (tokens[0] * price["in"] + tokens[1] * price["out"]) / 1e6 if price else 0             # the Scout counts its own bill, searches included
        if not price:
            unknown.add(name)
        first = first or day
        days[day][a] += cost
        sums[a].update({"in": tokens[0], "out": tokens[1], "cost": cost, "done": sum(n.get(k, 0) for k in AI["agents"][a]["done"]), "runs": 1})
    return {"days": [{"day": k, **{a: round(c[a], 4) for a in AI["agents"]}} for k, c in days.items()], "first": first, "unknown": sorted(unknown), "prices": {called(m): p for m, p in AI["prices"].items() if m in model.values()},
            "agents": [{"id": a, "name": v["name"], "what": v["what"], "unit": v["unit"], "model": called(model[a]), **{k: sums[a][k] for k in ("in", "out", "cost", "done", "runs")}} for a, v in AI["agents"].items()],
            "limits": {"reader": os.environ.get("READER_LIMIT", ""), "writer": os.environ.get("WRITER_LIMIT", ""), "scout": os.environ.get("SCOUT_BUDGET", "")}}


def imports(rows: list[dict], lines: list[dict]) -> dict:
    """What the signals that the engine found bring with them. This is the check that an import is complete."""
    mine, person = [r for r in rows if r["from"] == "engine"], {x["account_id"] for x in lines if x["person"]}
    new = {r["account_id"]: r for r in mine if r["new"]}
    return {"signals": len(mine), "link": sum(r["link"].startswith("http") for r in mine), "date": sum(bool(r["date"]) for r in mine), "text": sum(r["long"] for r in mine), "sure": sum(r["trust"] == "ok" for r in mine),
            "new": len(new), "size": sum(bool(r["people"]) for r in new.values()), "sector": sum(bool(r["sector"]) for r in new.values()), "website": sum(bool(r["website"]) for r in new.values()), "person": sum(a in person for a in new)}


NOT_COUNTED = ("counted", "silent", "to_sort", "to_read", "grades", "lines", "seen", "logos", "faces", "profiles", "touches", "letters", "plans", "watched", "history", "searchable", "person_keys", "jobs", "topics", "signal_topics", "sheet_now", "touched")                                              # these tables change without a new number on these pages


def mark(db, today: dt.date | None = None) -> str:
    """Changes when something in the database was added, changed or deleted, by the engine or by a button, and with a new day. Cheap, so an open page may ask for it.
    Postgres keeps the count of changed rows by itself. In a SQLite file it changes when an agent finishes."""
    if hasattr(db, "pg"):
        r = db.execute(f"select sum(n_tup_ins + n_tup_upd + n_tup_del), 0 from pg_stat_user_tables where schemaname = current_schema() and relname not in ({', '.join('?' * len(NOT_COUNTED))})", NOT_COUNTED).fetchone()
    else:
        r = db.execute("select count(ended), max(ended) from runs").fetchone()
    return f"{today or dt.date.today()} {r[0]} {r[1] or ''}"


def program() -> str:
    """Another version of the program may count in another way, so it does not take over what an older one saved."""
    root = HERE.parent
    return hashlib.sha256(b"".join(f.read_bytes() for d, end in (("engine", "py"), ("agents", "py"), ("config", "json")) for f in sorted((root / d).glob(f"*.{end}")))).hexdigest()[:16]


def keep(db, d: dict) -> None:
    packed, say = io.BytesIO(), lambda x: json.dumps(x, ensure_ascii=False, separators=(",", ":"))
    with gzip.GzipFile(fileobj=packed, mode="wb", compresslevel=3) as f:                 # piece by piece: the whole text at once takes as much memory as the numbers themselves
        for i, (k, v) in enumerate(d.items()):
            f.write(f"{',' if i else '{'}{say(str(k))}:".encode())
            if isinstance(v, list) and len(v) > 1000:
                for n in range(0, len(v), 1000):
                    f.write(f"{',' if n else '['}{say(v[n:n + 1000])[1:-1]}".encode())
                f.write(b"]")
            else:
                f.write(say(v).encode())
        f.write(b"}" if d else b"{}")
    text = base64.b64encode(packed.getbuffer()).decode()
    with db:
        db.execute("insert into counted(name, program, data) values ('site', ?, ?) on conflict (name) do update set program = excluded.program, data = excluded.data, at = current_timestamp", (program(), text))


def kept(db) -> dict | None:
    r = db.execute("select data from counted where name = 'site' and program = ?", (program(),)).fetchone()
    d = json.loads(gzip.decompress(base64.b64decode(r[0]))) if r else None
    if not d:
        return None
    demand.remember(d["rows"])
    return {**d, "ways": {k: tuple(v) for k, v in d["ways"].items()}}


def held(m: dict) -> bool:
    """Texts that need a person. A draft in which no check found anything is approved by the engine at the end of its run, so nobody has to read it."""
    return m["state"] in TO_READ and not (APPROVE["texts"] and m["state"] == "draft" and not (m.get("problems") or m.get("note") or m.get("changed")))


def counts(d: dict) -> dict:
    """What waits in each step. The start page and the marks in the menu show the same numbers."""
    since = (dt.date.fromisoformat(d["today"]) - dt.timedelta(days=1)).isoformat()
    return {"find": sum(r["from"] == "engine" and r["fits"] == "yes" and r["saved"][:10] >= since for r in d["rows"]), "choose": sum(x["state"] == "Ready" and decision(d, x) == "none" for x in d["lines"]), "ready": sum(x["state"] == "Ready" for x in d["lines"]), "write": sum(map(held, d["messages"])),
            "talk": sum(r["state"] == "open" for r in d["replies"]), "due": sum(t["due"] for t in d["talks"]), "quiet": sum(t.get("quiet", False) for t in d["talks"]), "send": sum(m["state"] == "approved" and m.get("route") == "email" and bool(m.get("waits")) for m in d["messages"]), "hand": sum(bool(m.get("open_step")) and m.get("linkedin", "") in ("", "written") for m in d["messages"]), "auto": APPROVE["people"]}


def stages(d: dict) -> dict[str, str]:
    """How far each company is, from the signal to the answer. -> {account: the id of a stage in config/flow.json}"""
    out = {r["account_id"]: "no" for r in d["rows"]}
    out.update({x["account_id"]: STAGE_OF.get(x["state"], "no") for x in d["lines"]})
    for m in reversed(d["messages"]):                                                    # the newest set of texts wins
        a = m.get("account_id")
        if m["state"] in ("in lemlist", "by hand"):
            out[a] = "sent"
        elif m["state"] in (*TO_READ, "approved", "again") and out.get(a) == "ready":
            out[a] = "texts"
    out.update({r["account_id"]: "talk" for r in d["replies"] if r.get("account_id") and r.get("kind") != "away"})
    return out


def standing(d: dict, of: dict[str, str]) -> dict:
    """The strip on Signals: how many companies with a signal stand at each stage, and what is missing where one step is missing."""
    n = collections.Counter(of[a] for a in {r["account_id"] for r in d["rows"]})
    lack = collections.Counter(re.sub(r"^(Fill in|Find someone in).*", r"\1 the right country" if x["steps"][0].startswith("Find someone") else "Look up its size and sector", x["steps"][0]) for x in d["lines"] if x["state"] == "One step missing" and x.get("steps"))
    return {"stages": [{**s, "n": n[s["id"]]} for s in FLOW["stages"]], "lack": lack.most_common(4)}


def reached(d: dict) -> dict:
    """Everybody we wrote to and everybody who wrote back, in all lemlist campaigns that run or were stopped, and by hand from here. People and their companies, each counted once. The start page and Conversations then say the same."""
    known, home, wrote, back, met, firms = {}, {}, set(), set(), set(), set()
    ours = {key(name): a for a, name in [*((p["account"], p["company"]) for p in d["campaign_people"]), *((r.get("account_id"), r.get("company")) for r in d["replies"])] if a and key(name or "")}

    def firm(account, name, mail, one):
        """The company: our own number, else its name, else the website in the email address. Somebody without any of these counts as one of their own. A person stays at the first one we saw."""
        site = (mail or "").lower().partition("@")[2]
        return home.setdefault(one, account or ours.get(key(name or "")) or key(name or "") or site or one)

    def who(mail, link, else_):
        keys = [k for k in ((mail or "").lower(), slug(link)) if k] or [else_]
        one = next((known[k] for k in keys if k in known), keys[0])
        for k in keys:
            known.setdefault(k, one)
        return one
    for n, p in enumerate(d["campaign_people"]):
        one = who(p["email"], p["linkedin"], f"lead {n}")
        company = firm(p["account"], p["company"], p["email"], one)
        for what, group, item in (("sent", wrote, one), ("answered", back, one), ("meeting", met, one), ("sent", firms, company), ("answered", firms, company)):
            if p[what]:
                group.add(item)
    for m in d["messages"]:                                                              # 'in lemlist' alone is no message yet: lemlist says when the first one went out
        if m["state"] == "by hand" and m.get("sent_at"):
            wrote.add(one := who("", m.get("profile"), f"text {m['id']}"))
            firms.add(firm(m.get("account_id"), m.get("company"), "", one))
    for r in d["replies"]:
        if r.get("kind") != "away":
            back.add(one := who(r.get("email"), r.get("linkedin"), f"answer {r.get('id')}"))
            firms.add(firm(r.get("account_id"), r.get("company"), r.get("email"), one))
    held = [m for m in d["meetings"] if m["state"] != "cancelled"]
    live = {c["id"] for c in d["campaigns"] if c["status"] == "running"}
    return {"sent": len(wrote | back), "answered": len(back), "firms_sent": len(firms), "meeting": max(len(held), len(met)), "held": sum(m["state"] == "held" for m in held),
            "messages": sum(p["sent"] for p in d["campaign_people"]), "bounced": sum(p["bounced"] > 0 for p in d["campaign_people"]), "stopped": sum(p["stopped"] > 0 for p in d["campaign_people"]),
            "running": len(live), "next": sum(not p["sent"] and p["campaign_id"] in live for p in d["campaign_people"]), "open": sum(r["state"] == "open" for r in d["replies"])}


def runs_of(db, agent: str, limit: int) -> list[dict]:
    return [{"id": r["id"], "agent": r["agent"], "started": str(r["started"])[:19], "ended": str(r["ended"] or "")[:19], "numbers": json.loads(r["numbers"] or "{}")} for r in db.execute("select * from runs where agent = ? or ? = '' order by id desc limit ?", (agent, agent, limit))]


def work(db, today: dt.date) -> dict:
    """Messages, answers, states, meetings and results. Small, so it is counted again after every button."""
    from agents import crm, lemlist, pusher
    from .company import faces
    links, open_steps = linkedin.profiles(db), {m["id"] for m in linkedin.queue(db, today)}
    photos, says = faces(db, slugs := sorted({s for x in links.values() if (s := slug(x))})), who_.profiles(db, slugs)
    firms = {r["id"]: r["name"] for r in db.execute("select id, name from accounts where id in (select account_id from messages union select account_id from replies union select account_id from talks union select account_id from meetings)")}
    lines = {r["account_id"]: json.loads(r["line"]) for r in db.execute("select account_id, line from outreach where account_id in (select account_id from messages union select account_id from meetings union select account_id from replies)")}
    texts, replies = [dict(r) for r in db.execute("select * from messages order by id desc")], [dict(r) for r in db.execute("select * from replies order by at desc, id")]
    meetings = [dict(r) for r in db.execute("select * from meetings order by day desc, id desc")]
    inside = collections.defaultdict(list)
    for r in db.execute("select account_id, person, what from contacts where kind = 'campaign' and account_id in (select account_id from replies where state = 'open') order by person"):
        inside[r["account_id"]].append(f"{r['person'] or 'Somebody'} in “{r['what']}”")
    hold = message.on_hold(db)
    show, have, sent = [], message.addresses(db), {(r["message_id"], str(r["approved_at"])): r for r in db.execute("select * from launches")}
    for m in texts:
        c, go = json.loads(m["given"]), sent.get((m["id"], str(m["approved_at"])))        # a press counts only for the texts that were approved then
        no_mail = m["state"] == "approved" and m["route"] == "email" and m["person"] not in have
        show.append({**{k: m[k] for k in ("id", "account_id", "state", "route", "note", "sent_at", "linkedin", "team", "country", "lead_id")}, "made_at": str(m["made_at"]), "campaign": lemlist.CFG["campaigns"].get(lemlist.GROUP.get(m["kind"], ""), {}).get("name", ""), "company": firms.get(m["account_id"], ""), "who": f"{c['person']['first']} {c['person']['last']}".strip(), "title": c["person"]["title"],
                     "hold": m["id"] in hold, **({"note": message.WAITS_FOR_LINE} if m["id"] in hold else {}), "waits": (m["note"] == lemlist.WAITS or lemlist.CFG["by_hand"] and m["state"] == "approved") and not no_mail and m["id"] not in hold, "no_mail": no_mail, "address": m["person"] in have, "found": have.get(m["person"], ""), "kind": m["kind"], "profile": links.get((m["account_id"], m["person"]), ""), "way": message.way_of(c), "ways": _can(c, links.get((m["account_id"], m["person"]), "")), "slug": (who := slug(links.get((m["account_id"], m["person"]), "")) or ""), "face": photos.get(who, "") if m["state"] != "old" else "", "told": who_.told(says[who], firms.get(m["account_id"], ""), c["person"]["title"]) if who in says and m["state"] != "old" else {}, "open_step": m["id"] in open_steps, "approved_at": str(m["approved_at"])[:10], "seen": max(str(m["approved_at"]), have.get(m["person"], "")), "person": m["person"], "changed": m["fields"] != m["first"], "idea": c.get("idea_id", 0), "own": (c.get("campaign") or {}).get("name", ""), "launch": go["state"] if go else "", "launch_say": go["say"] if go else "", "marks": [u["sentence"] for u in json.loads(m["uses"]) if u.get("sentence")] if m["state"] != "old" else [], "facts": c["facts"], "position": c.get("position", ""), "careful": c.get("careful", ""), "fields": json.loads(m["fields"]), "problems": (p := json.loads(m["problems"])), "small": m["state"] == "needs pat" and not m["sent_at"] and message.only_style(json.loads(m["fields"]), c, p)})
    wrote_to = collections.defaultdict(list)
    for m in reversed(texts):
        if m["sent_at"]:
            t = json.loads(m["fields"])
            wrote_to[m["account_id"]].append({"at": m["sent_at"][:10], "subject": t.get("sigSubject", ""), "text": t.get("sigBody1") or t.get("liMessage", "")})
    whole, talk_of, pages = collections.defaultdict(list), {}, {r["mail_id"]: r["page"] for r in db.execute("select mail_id, page from pages")}
    for r in db.execute("select id, contact_id, side, way, at, subject, text from mails order by at, id"):
        whole[r["contact_id"]].append({**{k: r[k] for k in ("side", "way", "at", "subject", "text")}, "said": talks.body(r["text"]), "page": pages.get(r["id"], "")})
        talk_of[r["id"]] = r["contact_id"]
    # one look at the people for all answers together: there are 50,000 of them, and this runs after every button
    wrote_back = "lower(email) in (select lower(email) from replies where email <> '')"
    known = db.execute(f"select lower(email), title, country from people where {wrote_back} order by id desc").fetchall()
    home, titles = {r[0]: r[2] for r in known}, {r[0]: r[1] for r in known if r[1]}
    titles.update({r[0]: r[1] for r in db.execute(f"select lower(email), title from campaign_people where title <> '' and {wrote_back} order by last_at")})
    lands, state = {r[0]: r[1] for r in db.execute("select id, country from accounts where id in (select account_id from replies)")}, {r["account_id"]: (r["state"], r["next_at"]) for r in db.execute("select account_id, state, next_at from talks")}
    boxes = {r["reply_id"]: r["email"] for r in db.execute("select * from boxes")}
    answers = [{"box": boxes.get(r["id"], ""), "contact": talk_of.get(r["id"], ""), "thread": whole[talk_of[r["id"]]] if r["id"] in talk_of else [], "wrote": wrote_to[r["account_id"]][-2:] if r["account_id"] else [], **{k: r[k] for k in ("id", "account_id", "first", "last", "email", "campaign", "channel", "at", "preview", "text", "kind", "state", "note")}, "company": firms.get(r["account_id"]) or r["company"], "known": bool(r["account_id"]), "linkedin": r["linkedin"], "title": titles.get((r["email"] or "").lower(), ""), "country": lands.get(r["account_id"]) or "", "talk": state.get(r["account_id"], ("", ""))[0], "next_at": state.get(r["account_id"], ("", ""))[1],
                "signal": {k: (lines.get(r["account_id"]) or {}).get(k, "") for k in ("happened", "link", "date")}, "gist": talks.gist(r["text"] or r["preview"]),
                "answer": talks.answer(r["kind"], r["first"], home.get((r["email"] or "").lower(), ""), (lines.get(r["account_id"]) or {}).get("offer", "")), "inside": inside[r["account_id"]][:12] if r["account_id"] and r["kind"] != "away" else []} for r in replies]
    said, wrote = (collections.defaultdict(list) for _ in range(2))
    for r in reversed(replies):
        said[r["account_id"]].append(r)
    for m in reversed(texts):
        wrote[m["account_id"]].append(m)
    prepared = [{**{k: m[k] for k in ("id", "account_id", "person", "name", "day", "clock", "state", "notes", "crm")}, "company": firms.get(m["account_id"], ""), "log": crm.note(db, m), "prep": talks.prepare(m, lines.get(m["account_id"]), said[m["account_id"]], wrote[m["account_id"]]) if m["state"] == "booked" else None} for m in meetings]
    states = [{**{k: r[k] for k in ("account_id", "state", "next_at", "why", "by_who")}, "company": firms.get(r["account_id"], ""), "due": talks.due(r, today) == "due", "quiet": talks.due(r, today) == "quiet"} for r in db.execute("select * from talks order by next_at = '', next_at, account_id")]
    sending = [{**dict(r), "at": str(r["at"]), "over": lemlist.over(r)} for r in db.execute("select * from sending order by kind, sent desc, value")]
    by_hand = db.execute("select count(distinct person) from contacts where kind = 'written' and source = 'Messages page' and date = ?", (today.isoformat(),)).fetchone()[0]
    return {"linkedin_today": by_hand, "decided": {r["account_id"]: dict(r) for r in db.execute("select * from decisions")}, **signatures(db), "ways": {r["account_id"]: (r["person"], r["way"]) for r in db.execute("select account_id, person, way from ways")}, "messages": show, "replies": answers, "talks": states, "meetings": prepared, "sending": sending, "results": results(texts, replies, meetings, firms), "plans": plans.saved(db), "pushed": pusher.last(db), "placed": {str(r["message_id"]): r["campaign_id"] for r in db.execute("select message_id, campaign_id from placed where linkedin = 1")}, **ideas.every(db), "adding": lemlist.CFG["on"] and not lemlist.CFG["by_hand"], "logging": crm.CFG["on"]}


def signatures(db) -> dict:
    """Pat's signature under replies and the footer under the campaign emails, and where each came from."""
    own = {k: next((r[0] for r in db.execute("select value from settings where name = ?", (k,))), "") for k in ("footer", "signature", "footer_from", "signature_from")}
    if own["footer_from"] == own["signature_from"] == "lemlist":                         # one signature. An older footer was kept as plain text, until the engine reads lemlist again
        own["footer"] = own["signature"]
    if own["footer"] and not re.search(r"<\w", own["footer"]):                          # saved as plain text before 30 December 2026
        own["footer"] = html.escape(own["footer"], quote=False).replace("\n", "<br>")
    return own


def _can(c: dict, profile: str) -> list[str]:
    return message.ways({"linkedin": profile, "email": "x", "email_state": "Verified", "country": c["person"]["country"]} if c["route"] == "email" else {"linkedin": profile}, c["country"])


def campaigns_of(db) -> dict:
    """The lemlist campaigns that run or were stopped, and everyone in them."""
    whole = {r["id"]: r["text"] for r in db.execute("select id, text from replies where text <> ''")}                     # what Pat pasted is more than the first words
    known = {r[0] for r in db.execute("select id from accounts where id in (select account_id from campaign_people)")}
    people = []
    for r in db.execute("select * from campaign_people order by last_at desc, last, first, lead_id"):
        events = [{**{k: e[k] for k in ("what", "way", "at", "step", "subject")}, "words": whole.get(e["_id"], e["words"]) if e["what"] in ("answered", "away") else ""} for e in json.loads(r["events"])]
        n = collections.Counter(e["what"] for e in events)
        people.append({**{k: r[k] for k in ("campaign_id", "lead_id", "company", "title", "email", "linkedin", "result", "last_at")}, "name": f"{r['first']} {r['last']}".strip() or r["email"] or "No name", "account": r["account_id"] if r["account_id"] in known else "", "events": events,
                       **{k: n[k] for k in ("sent", "opened", "clicked", "answered", "bounced", "stopped", "meeting", "invited", "accepted")}})
    return {"campaigns": [dict(r) for r in db.execute("select id, name, status, created_at, at from campaigns order by case status when 'running' then 0 when 'errors' then 1 when 'paused' then 2 else 3 end, created_at desc, name")], "campaign_people": people}


COUNTED = ("sent", "opened", "clicked", "answered", "bounced", "stopped", "meeting")


def _numbers(people: list[dict]) -> dict:
    """People, not emails. mails: how many emails or messages went out."""
    return {"people": len(people), "mails": sum(p["sent"] for p in people), **{k: sum(p[k] > 0 for p in people) for k in COUNTED}}


def totals(db) -> list[tuple[str, dict]]:
    """One line per campaign for the log. Counts only, no people."""
    d, by = campaigns_of(db), collections.defaultdict(list)
    for p in d["campaign_people"]:
        by[p["campaign_id"]].append(p)
    return [(f"{c['name']} ({c['status']})", _numbers(by[c["id"]])) for c in d["campaigns"]]


def _steps(people: list[dict]) -> list[dict]:
    """What each email of the sequence brought. An answer belongs to the email it came after."""
    out = collections.defaultdict(lambda: collections.defaultdict(set))
    for i, p in enumerate(people):
        for e in p["events"]:
            if e["step"] and not e["way"] and e["what"] in COUNTED:
                out[e["step"]][e["what"]].add(i)
    subject = {n: collections.Counter(e["subject"] for p in people for e in p["events"] if e["step"] == n and e["what"] == "sent" and e["subject"]).most_common(1) for n in out}
    return [{"step": n, "subject": subject[n][0][0] if subject[n] else "", **{k: len(c[k]) for k in COUNTED}} for n, c in sorted(out.items())]


def results(texts: list[dict], replies: list[dict], meetings: list[dict], firms: dict) -> dict:
    """From the text to the meeting, by signal, position and country. It counts companies, because one answer stops the whole company."""
    names, out = {k: v["name"] for k, v in score.CFG["kinds"].items()}, {}
    sent = {}
    for m in texts:                                                                 # newest first, so the first message to a company wins here
        if m["sent_at"] and m["state"] in ("in lemlist", "by hand"):
            sent[m["account_id"]] = m
    after = lambda rows, a, field: [r for r in rows if r["account_id"] == a and str(r[field])[:10] >= sent[a]["sent_at"][:10]]
    row = {a: {"sent": 1, "answered": int(any(r["kind"] != "away" for r in after(replies, a, "at"))), "open door": int(any(r["kind"] in talks.WANTS for r in after(replies, a, "at"))),
               "meeting": int(any(m["state"] != "cancelled" for m in after(meetings, a, "day"))), "held": int(any(m["state"] == "held" for m in after(meetings, a, "day")))} for a in sent}
    from agents import lemlist
    for title, group in (("Campaign", lambda m: lemlist.CFG["campaigns"].get(lemlist.GROUP.get(m["kind"], ""), {}).get("name", "Not known")), ("Signal", lambda m: names.get(m["kind"], "Not known")), ("Position", lambda m: m["team"] or "Not known"), ("Country", lambda m: m["country"] or "Not known"), ("Way", lambda m: message.PLAN["ways"][message.way_of({"route": m["route"], **json.loads(m["given"])})]["name"])):
        n = collections.defaultdict(collections.Counter)
        for a, m in sent.items():
            n[group(m)].update(row[a])
        out[title] = [{"name": k, **{x: c[x] for x in ("sent", "answered", "open door", "meeting", "held")}} for k, c in sorted(n.items(), key=lambda x: (-x[1]["held"], -x[1]["meeting"], -x[1]["open door"], -x[1]["sent"]))]
    done = [m for m in texts if m["approved_at"] or m["sent_at"]]
    return {"groups": out, "total": {x: sum(r[x] for r in row.values()) for x in ("sent", "answered", "open door", "meeting", "held")}, "written": len(texts), "approved": len(done), "as_written": sum(m["fields"] == m["first"] for m in done)}


NONE = []                                                                              # one empty list for all of them. Nobody writes into it


def _once(d: dict) -> dict:
    """The same short text stands in thousands of rows: a country, a kind, the name of a company. It is kept once, and new numbers share it with the old ones that are shown while it counts. With ten times as many signals that decides if the website still fits into its memory."""
    for k, v in d.items():
        if type(v) is str and len(v) < 120:
            d[k] = sys.intern(v)
    return d


def _pairs(pairs: list) -> dict: return _once({sys.intern(k): v for k, v in pairs})


def _some(db, sql: str, key: str, first=0, size: int = 4000):
    """The rows of a long table, some at a time in the order of 'key', so that they never stand in the memory all at once."""
    while True:
        got = db.execute(f"{sql} where {key} > ? order by {key} limit {size}", (first,)).fetchall()
        yield from got
        if len(got) < size:
            return
        first = got[-1][0]


def buttons(s, state: str) -> list[str]:
    """What a person may do with a source on Searches. A site that said no is not asked sooner, and a source that the rules took out stays out."""
    if s["reader"] == "inbox":
        return []
    if not s["active"]:
        return [] if s["last_state"] == "retired" else ["on"]
    return ["off"] if state in ("no", "never") else ["again", "off"]


def places_read(db, by_source: dict, now: dt.datetime) -> dict:
    """Every source with its state, and the numbers above the list on Searches"""
    from agents import searcher
    day_ago = (now - dt.timedelta(hours=24)).isoformat(timespec="seconds")
    sources, states, why = [], collections.Counter(), collections.Counter()
    for s in map(dict, db.execute("select s.id, s.name, s.reader, s.address, s.account_id, s.country, s.kind, s.every_hours, s.active, s.next_at, s.last_at, s.last_state, s.read_count, s.find_count, (select l.fits from lines l where l.account_id = s.account_id) as fits from sources s")):
        state, reason = source_state(s["last_state"], s["last_at"], int(s["read_count"] or 0))
        if s["active"]:                                                                  # those that nobody reads any more say nothing about how well it works
            states[state] += 1
            if reason:
                why[state, reason] += 1
        found = by_source[s["id"]]
        group = s["kind"] or ("Company pages" if s["account_id"] else READER_NAMES.get(s["reader"], "Job pages"))
        sources.append({"id": s["id"], "name": s["name"], "reader": s["reader"], "address": s["address"], "group": group, "country": s["country"] or "", "every_hours": s["every_hours"], "hours": searcher.pause(s, False), "active": bool(s["active"]), "next_at": s["next_at"], "last_at": s["last_at"] or "",
                        "state": state if s["active"] else "off", "can": buttons(s, state), "why": reason, "items": int(s["read_count"] or 0), "finds": int(s["find_count"] or 0), "signals": found})
    sources.sort(key=lambda s: (-s["signals"], -s["finds"], -s["items"], s["name"]))
    groups = {}
    for s in sources:
        g = groups.setdefault(s["group"], collections.Counter())
        g.update(all=1, day=s["last_at"] >= day_ago, items=s["items"], finds=s["finds"], signals=s["signals"], read=s["state"] == "read")
    rhythm = collections.Counter(s["hours"] for s in sources if s["active"])
    return {"source_rows": sources, "sources": {k: states[k] for k in ("read", "empty", "never", "no", "failed")}, "source_why": [{"state": s, "why": w, "n": n} for (s, w), n in why.most_common()],
            "groups": [{"name": k, **g} for k, g in sorted(groups.items(), key=lambda x: -x[1]["all"])], "rhythm": [{"hours": h, "n": n} for h, n in sorted(rhythm.items())], "plan": plan(sources, now), "items": sum(s["items"] for s in sources)}


def places_now(db) -> dict:
    """The same right after a button on Searches"""
    return places_read(db, collections.Counter({r[0]: int(r[1]) for r in db.execute("select source_id, count(*) from signals where source_id is not null group by source_id")}), dt.datetime.now())


def collect(db, today=None, env=os.environ, now=None) -> dict:
    from agents import leads, searcher
    date = today or dt.date.today()
    now = now or dt.datetime.combine(date, dt.datetime.now().time())
    today, day_ago = date.isoformat(), (now - dt.timedelta(hours=24)).isoformat(timespec="seconds")
    one = lambda q: db.execute(q).fetchone()[0] or 0
    stand = mark(db, date)                                                              # first, so that a change while it counts is seen afterwards

    second = {r[0] for r in db.execute("select distinct signal_id from proofs")}
    rows, by_source, reviewed = [], collections.Counter(), one("select count(*) from signal_reviews")
    for r in _some(db, "select s.id, s.account_id, a.name, a.country, a.sector, a.people, a.website, a.origin, substr(s.body, 1, 1500) as body, s.signal, s.title, s.proof, s.link, s.published, s.sure, s.how, s.fits, s.fits_why, s.points, s.state, s.source_id, s.saved_at, c.state as page, c.note as page_note, c.words as page_words from signals s join accounts a on a.id = s.account_id left join checks c on c.signal_id = s.id", "s.id"):
        own, c = r["source_id"] is not None, {"state": r["page"], "note": r["page_note"], "words": r["page_words"]} if r["page"] else None
        p = score.points({"short": r["signal"], "date": r["published"], "proof": "Page opened" if c and c["state"] == "named" else ""}, date)
        fits, why = (r["fits"] or "unknown", r["fits_why"] or "") if own else enrich.target({"name": r["name"], "country": r["country"], "sector": r["sector"], "people": r["people"]}, p["base"])
        link = r["link"] or ""
        link = link if link.startswith("http") and " " not in link else first_link(link)
        by_source[r["source_id"]] += own
        body, title, new = r["body"] or "", tender_name(r["title"]), demand.fresh(r["published"] or "", date)
        tags = demand.tag(r["name"], r["signal"], title, body if own else "") if new else {k: NONE for k in demand.FIELDS}
        rows.append(_once({**tags, "tagged": new, "account_id": r["account_id"], "website": r["website"] or "", "new": r["origin"] == "found by the Searcher", "long": len(body) >= 200, "body": body if own else "", "group": group_of(p["kind"], r["signal"]), "company": r["name"], "country": r["country"] or "", "sector": r["sector"] or "", "people": r["people"], "signal": r["signal"], "title": title, "words": r["proof"] or (c["words"] if c else ""), "link": link, "date": r["published"] or "",
                     "sure": r["sure"], "how": r["how"], "fits": fits, "why": why, "points": round((r["points"] if own else p["points"]) or 0), "kind": p["kind"], "second": r["id"] in second, "from": "engine" if own else "sheet", "by": "search" if r["source_id"] == FOUND_BY else "sources" if own else "sheet",
                     "check": "" if own else c["state"] if c else "waiting" if link else "no link", "note": c["note"] if c else "", "trust": trust(own, r["sure"], c["state"] if c else "waiting" if link else "no link"), "saved": str(r["saved_at"])[:19], "future": (r["published"] or "") > today, "id": r["id"]}))
    rows.sort(key=lambda r: (-r["points"], r["future"], r["date"] == "", [-ord(x) for x in r["date"]], r["id"]))

    places = places_read(db, by_source, now)

    finds = {r["state"]: int(r["n"]) for r in db.execute("select state, count(*) n from finds group by state")}
    runs = runs_of(db, "", 40)
    last = {a: next(iter(runs_of(db, a, 1)), None) for a in MAIN}
    clock, newest, today_runs = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None), max((r["id"] for r in runs), default=0), runs_of(db, "", 300)
    checked, known = one("select max(checked_at) from company_checks") or "", leads.about(db)
    lines = outreach.sort([json.loads(r["line"], object_pairs_hook=_pairs) for r in _some(db, "select account_id, line from outreach", "account_id", "")])
    return {
        "as_of": max((r["ended"] or r["started"] for r in runs), default=""), "today": today, "rows": rows, **places, "runs": runs,
        "run_at": [str(r[0])[:19] for r in db.execute("select started from runs where agent = 'searcher' order by id desc limit 80")],
        "mark": stand, "alarms": [*alarm.agents(db), *alarm.broken(db), *alarm.quiet(db), *alarm.sources(db), *alarm.emptied(db), *alarm.disk(db)], "agents": {a: {**_stage(r, newest, clock), **day_of(today_runs, a, clock), "last": r} for a, r in last.items()},
        "stages": {**{a: _stage(r, newest, clock) for a, r in last.items()}, "timer": {"tone": "good", "say": "Runs on the server"} if env.get("RENDER") else {"tone": "off", "say": "Started by hand"}},
        "batch": searcher.CFG["batch"], "checker": searcher.CFG["checker"],
        "finds": {"matched": finds.get("matched", 0), "new": finds.get("new company", 0), "reader": finds.get("needs reader", 0), "line": finds.get("waiting", 0) + finds.get("taken", 0), "dropped": finds.get("dropped", 0)},
        "total": {"all": len(rows), "companies": len({r["company"] for r in rows}), "accounts": one("select count(*) from accounts"), "fits": sum(r["fits"] == "yes" for r in rows)},
        "trust": {"link": sum(r["link"].startswith("http") for r in rows), "date": sum(bool(r["date"]) for r in rows), "words": sum(bool(r["words"]) for r in rows), "size": sum(r["fits"] != "unknown" for r in rows), "second": sum(r["second"] for r in rows), "reviewed": reviewed},
        "states": {**{k: 0 for k in ("ok", "read", "gone", "closed", "waiting")}, **collections.Counter(r["trust"] for r in rows)}, "future": sum(r["future"] for r in rows),
        "left_out": [dict(r) for r in db.execute("select link, title, source, country, published from left_out order by day desc, link limit 40")],
        "patterns": order(db, date), "lines": lines, "ai": ai_use(db, date), "activity": activity.by_hour(db, date), "imports": imports(rows, lines), "contacts": known["people"], "mails": known["verified"], "leads": known, "matched": one("select count(*) from same_company"), "blocks_at": checked, **work(db, date), **campaigns_of(db), "looked": "Pipedrive and lemlist" if json.loads((HERE.parent / "config" / "guard.json").read_text())["pipedrive"] else "lemlist",
    }


def part(db, d: dict, account: str = "") -> dict:
    """What one button on another page changed: the line of this company, or without a company the numbers of the lead database. The rest is counted behind the page."""
    from agents import leads
    if not account:
        return {"leads": leads.about(db)}
    r = db.execute("select line from outreach where account_id = ?", (account,)).fetchone()
    return {"lines": outreach.sort([x for x in d["lines"] if x["account_id"] != account] + ([json.loads(r[0])] if r else []))}


BY_CLOCK = {"stamp", "mark", "plan", "agents", "stages", "rows"}                                   # they change by themselves, or are long and have their counts in 'total', 'trust' and 'states'


def same(a: dict, b: dict) -> bool:
    """True when an open page has nothing new to show, so it does not load again."""
    return all(a.get(k) == b.get(k) for k in {*a, *b} - BY_CLOCK)


def decision(d: dict, line: dict) -> str:
    """A decision counts only for the person who was shown when it was made."""
    x = d["decided"].get(line["account_id"])
    return x["decision"] or "none" if x and x["person"] == (line["person"] or {}).get("contact_id", "") else "none"


def way(d: dict, line: dict) -> dict:
    """How the person on this line can be written to, and how they will be."""
    can = message.ways(line["person"], line["country"]) if line["person"] else []
    who, chosen = d["ways"].get(line["account_id"], ("", ""))
    return {"ways": can, "way": chosen if can and who == line["person"].get("contact_id") and chosen in can else next(iter(can), "")}


STEPS = ["wait", "going", "mail", "read", "hand", "launch", "soon", "out", "answered"]                              # what is open for a person in a campaign box, in the order of the page. Everybody has exactly one


def box_step(m: dict, lead: dict | None, answered: bool) -> str:
    """wait: a click is missing. going: the next run adds them. mail: only a checked email address is missing. read: the texts are not approved. hand: only LinkedIn, by hand. launch: in lemlist, but not launched from here. soon: launched, the first email comes on its day. out: written to."""
    if answered:
        return "answered"
    if m["state"] == "by hand":
        return "out"
    if m["state"] == "in lemlist":
        return "out" if lead and any(lead[k] for k in ("sent", "bounced", "stopped")) else "soon" if m.get("launch") == "done" or m.get("launch") == "asked" and not m.get("launch_say") else "launch"
    if m["state"] == "approved":
        return "hand" if m["route"] != "email" else "mail" if m.get("no_mail") else "wait" if m["waits"] else "going"
    return "out" if m["sent_at"] and m["state"] != "sending" else "read"


def steps_of(d: dict) -> dict:
    """{box: {way: steps}}. Boxes that share a campaign in lemlist share its steps."""
    return {g: plans.of(d.get("plans") or {}, k) for g, k in keys_of(d).items()}


def keys_of(d: dict) -> dict:
    """{box: whose steps it has}. A box that was put into lemlist from here has its own, the others share those of the campaign they go into."""
    shared, own = ((d["agents"]["lemlist"]["last"] or {}).get("numbers") or {}).get("shared") or {}, d.get("pushed") or {}
    return {g: g if own.get(g, {}).get("own") else shared.get(g, g) for g in BOXES}


def by_lemlist(lead: dict | None) -> dict:
    """How far lemlist is with the LinkedIn steps of a person whose campaign has them. open_step: somebody still has to do something, here lemlist itself."""
    done = [e["what"] for e in (lead or {}).get("events", []) if e["way"] == "LinkedIn"]
    at = "written2" if done.count("sent") > 1 else "written" if "sent" in done else "invited" if "invited" in done or "accepted" in done else ""
    return {"linkedin": at, "open_step": at != "written2"}


def stands(m: dict, step: str, mails: int, over: bool, all_: int = 5) -> list[str]:
    """Which steps of the campaign this person waits at: the next email, and the next LinkedIn step. start: not in lemlist yet. accept: invited, no yes so far. end: got all emails."""
    if step == "answered":
        return ["answered"]
    if step in ("wait", "going", "mail", "read"):
        return ["start"]
    mail = "" if m["state"] != "in lemlist" or over else "end" if mails >= all_ else f"sigBody{mails + 1}"
    return [x for x in (mail, {"": "liInvite", "helper": "liInvite", "invited": "accept", "written": "liMessage2"}.get(m["linkedin"], "") if m["open_step"] else "") if x]


def last_day(m: dict) -> str:
    """The last day on which texts that wait can still go in. The day after, agents/writer.py calls them old."""
    d = message.last_day(m["approved_at"] or m["made_at"], m.get("route", ""), m.get("address", True), m.get("found", ""))
    return d.isoformat() if d else ""


def _todo(p: dict, now: dict) -> list[str]:
    from agents import pusher
    return [] if pusher.mark(p["plan"]) == pusher.mark(now) else ["The steps on this page changed since. Put them into lemlist again, then new people get the new steps"]


def _push(p: dict | None, now: dict) -> dict:
    """What the button Put into lemlist did for this box, and what lemlist looks for at the fork. live: people go into a campaign that was made here. ready: into the newest one."""
    from agents import pusher
    fork = {w: next((s["delay"] for s in pusher.branch(now[w]) if s["type"] == "conditional"), 0) for w in now}
    p = p or {}
    return {"fork": fork, "steps": {w: len(now[w]) for w in now}, "on": pusher.CFG["on"] and not pusher.lemlist.CFG["by_hand"], "state": p.get("state", ""), "say": p.get("say", ""), "name": p.get("name", ""), "campaign": p.get("campaign_id", ""), "at": str(p.get("asked_at", ""))[:10], "ready": bool(p.get("live")), "live": bool(p.get("old")), "same": bool(p) and pusher.mark(p["plan"]) == pusher.mark(now)}


def sequences(d: dict) -> list[dict]:
    """The campaign boxes, each with its people and what is open for them. 'state' is what the last lemlist run saw, and empty when nobody looked."""
    from agents import lemlist, pusher
    last = (d["agents"]["lemlist"]["last"] or {}).get("numbers") or {}
    seen, shared, waits, ways = last.get("campaigns") or {}, last.get("shared") or {}, last.get("waits") or {}, steps_of(d)
    keys, pushed, runs = keys_of(d), d.get("pushed") or {}, last.get("runs") or {}
    answered, met, people = {}, {m["account_id"]: m["state"] for m in reversed(d["meetings"]) if m["state"] != "cancelled"}, collections.defaultdict(list)
    leads, status = {p["lead_id"]: p for p in d["campaign_people"] if p.get("lead_id")}, {c["id"]: c for c in d["campaigns"]}
    for r in d["replies"]:
        if r["kind"] != "away":
            answered.setdefault(r["account_id"], r["at"][:10])                          # newest first
    for m in d["messages"]:
        if m["state"] == "old" and not m["sent_at"] or m.get("hold"):
            continue
        out, back, lead = bool(m["sent_at"]), answered.get(m["account_id"], ""), leads.get(m.get("lead_id") or "-")
        back = back if out and back >= m["sent_at"][:10] else ""
        step, fact = box_step(m, lead, bool(back)), (m["facts"] or [{}])[0]
        g_of = lemlist.GROUP.get(m["kind"], "") or next(iter(BOXES))
        if str(m["id"]) in (d.get("placed") or {}):                                           # lemlist does the LinkedIn steps of this person
            m = {**m, **by_lemlist(lead), "by_hand": False}
        mails = max((e["step"] for e in lead["events"] if e["what"] == "sent" and not e["way"]), default=0) if lead else 0
        at = stands(m, step, mails, bool(lead and (lead["bounced"] or lead["stopped"])), plans.mails(ways[g_of]))
        texts = m["fields"] if step in ("wait", "going", "mail", "read", "hand", "launch", "soon") else {}      # who was written to has the whole contact on the page of the company
        people[lemlist.GROUP.get(m["kind"], "")].append({**{k: m[k] for k in ("id", "account_id", "company", "who", "title", "country", "kind", "way", "state", "route", "linkedin", "profile", "sent_at", "approved_at", "seen", "launch", "launch_say", "problems", "own", "slug", "face", "person", "told")}, "does": people_.CFG["why_team"].get(people_.team(m["title"], m["team"]), ""), "fits": people_.CFG["why_kind"].get(m["kind"], ""), "open_step": m["open_step"] and m.get("by_hand", True),
            "step": step, "at": at, "mails": mails, "until": last_day(m) if step in ("wait", "mail", "read", "hand") and m["state"] != "again" else "", "subject": m["fields"].get("sigSubject", "") if m["way"] != "linkedin" else "", "texts": {f: texts[f] for _, f, _ in ways[g_of][m["way"]] if texts.get(f)},
            "fact": {k: fact.get(k, "") for k in ("kind", "text", "exact_words", "link", "reported_on")}, "more": max(0, len(m["facts"]) - 1), "marks": m["marks"] if texts else [], "answered": back, "meeting": met.get(m["account_id"], "") if out else "",
            "lead": {**{k: lead[k] for k in ("sent", "opened", "clicked", "bounced", "stopped")}, "last_at": lead["last_at"][:10], "campaign": status[lead["campaign_id"]]["name"], "status": status[lead["campaign_id"]]["status"]} if lead else None})
    done = {m["account_id"] for m in d["messages"] if m["state"] != "old" or m["sent_at"]}
    coming = collections.Counter(BOX_OF_NAME.get(x["kind"], "") for x in d["lines"] if x["state"] == "Ready" and x["account_id"] not in done and decision(d, x) in ("none", "approve"))
    rows = []
    for g, name in [*((g, c["name"]) for g, c in lemlist.CFG["campaigns"].items()), ("", "No campaign for this signal")]:
        who = people[g]
        if g or who:
            who.sort(key=lambda p: (STEPS.index(p["step"]), p["until"]))                   # who waits for a click stands first, and there the one whose texts get old first
            n = collections.Counter(p["step"] for p in who)
            rows.append({"id": g, "name": name, "say": BOXES.get(g, {}).get("say", ""), "shares": "" if keys.get(g) == g else BOXES.get(shared.get(g), {}).get("name", ""), "kinds": [score.CFG["kinds"][k]["name"].lower() for k in lemlist.CFG["campaigns"].get(g, {}).get("kinds", [])], "state": seen.get(g, ""), "to": shared.get(g, g) if seen.get(g) else "", "key": keys.get(g, g), "plans": ways.get(g, message.PLAN["plans"]), "own_steps": keys.get(g, g) in (d.get("plans") or {}) or "all" in (d.get("plans") or {}), "todo": _todo(pushed.get(g), ways.get(g)) if (pushed.get(g) or {}).get("old") else plans.against(ways[g], waits[shared.get(g, g)]) if g and waits.get(shared.get(g, g)) else None,
                         "runs": runs.get(g, ""), "push": _push(pushed.get(g), ways[g]) if g else None, "mark": pusher.mark(ways[g]) if g else "",
                         "mails": message.CFG["shown"] if g else [], "coming": coming[g],
                         "at": collections.Counter(x for p in who for x in p["at"]), "got": {**{f"sigBody{i}": sum(p["mails"] >= i for p in who) for i in range(1, 6)}, "liInvite": sum(p["linkedin"] in ("invited", "written", "written2") for p in who), "liMessage": sum(p["linkedin"] in ("written", "written2") for p in who), "liMessage2": sum(p["linkedin"] == "written2" for p in who)}, "people": who[:BOX_SHOWS],
                         "count": {"all": len(who), **{s: n[s] for s in STEPS}, "linkedin": sum(bool(p["open_step"]) for p in who), "met": sum(bool(p["meeting"]) for p in who)}})
    return rows


def own_campaigns(d: dict, q: dict) -> dict:
    """The page Your own campaign: all of them with their numbers, and the plan of one with everybody who fits it."""
    lines, texts, inside = {x["account_id"]: x for x in d["lines"]}, collections.defaultdict(list), collections.defaultdict(list)
    for m in d["messages"]:
        texts[m["account_id"]].append(m)
    for a, p in d["idea_people"].items():
        inside[p["idea_id"]].append((a, p["person"]))
    wrote_back = collections.defaultdict(str)
    for r in d["replies"]:
        if r["kind"] != "away":
            wrote_back[r["account_id"]] = max(wrote_back[r["account_id"]], r["at"][:10])

    def stands_at(a: str, person: str, idea: int) -> dict:
        m = next((m for m in texts[a] if m["person"] == person and m["idea"] == idea and m["state"] not in ("again", "old")), None) or next((m for m in texts[a] if m["person"] == person and m["idea"] == idea and m["sent_at"]), None)
        x = lines.get(a) or {}
        who, name = (x.get("person") or {}) if (x.get("person") or {}).get("contact_id") == person else {}, m["who"] if m else ""
        step = "waits" if not m else "answered" if m["sent_at"] and wrote_back[a] >= m["sent_at"][:10] else "sent" if m["sent_at"] else "read" if m["state"] in TO_READ else "mail" if m["no_mail"] else "ready" if m["waits"] else "going"
        return {"account_id": a, "company": (m or x).get("company", "") or a, "who": name or who.get("name", ""), "title": m["title"] if m else who.get("title", ""), "step": step}
    all_ = []
    for i in d["ideas"]:
        people = [stands_at(a, p, i["id"]) for a, p in inside[i["id"]]]
        n = collections.Counter(p["step"] for p in people)
        all_.append({**i, "people": people, "count": {"all": len(people), "written": len(people) - n["waits"], "sent": n["sent"] + n["answered"], "answered": n["answered"]}})
    one, w = next((i for i in all_ if str(i["id"]) == q.get("id")), None), next(a for a in d["ai"]["agents"] if a["id"] == "writer")
    fit = [x for x in d["lines"] if one and ideas.fits(one["plan"], x)]
    rows = [{**{k: x[k] for k in ("account_id", "company", "country", "sector", "people", "happened", "date", "score", "kind")}, "who": x["person"]["name"], "title": x["person"]["title"], "id": f"{x['account_id']}|{x['person']['contact_id']}", "start": x["start"],
             "held": ideas.held(x, d["decided"].get(x["account_id"]), texts[x["account_id"]], d["idea_people"].get(x["account_id"]), one["id"])} for x in fit if x["state"] == "Ready" and x["person"]]
    rows.sort(key=lambda r: bool(r["held"]))                                           # still in the order of the score, who can go in stands first
    return {"ideas": [{k: v for k, v in i.items() if k not in ("words", "people")} for i in all_], "one": one and {**one, "check": ideas.check(one["plan"])}, "can": ideas.choices(d["lines"]), "fit": rows[:IDEA_SHOWS], "fit_all": len(rows), "free": sum(not r["held"] for r in rows),
            "later": collections.Counter(x["state"] for x in fit if x["state"] != "Ready"), "price": round(w["cost"] / w["done"], 3) if w["done"] else 0.05, "most": ideas.CFG["most"], "max_chars": ideas.CFG["max_chars"], "speech": ideas.CFG["speech"], "example": ideas.CFG["example"], "ai": bool(os.environ.get("ANTHROPIC_API_KEY"))}


def seen(rows: list[dict]) -> str:
    """The newest approval among those who wait for Send. The button sends nobody who came in after that."""
    return max((m["seen"] for m in rows if m["state"] == "approved" and m["waits"]), default="")


def small(d: dict) -> dict:
    """The texts in which the checks found only style: how many, and the newest one that the page shows."""
    rows = [m["made_at"] for m in d["messages"] if m.get("small")]
    return {"n": len(rows), "until": max(rows, default="")}


def no_address(d: dict) -> int:
    """Everybody with texts for emails who has no checked address, also when a check still holds the texts back."""
    return sum(m.get("route") == "email" and not m.get("address") and m["state"] in (*TO_READ, "approved", "again") for m in d["messages"])


def this_week(d: dict) -> int:
    """How many people went into lemlist in the last seven days: the same count as in agents/lemlist.py, which stops at per_week."""
    since = (dt.date.fromisoformat(d["today"]) - dt.timedelta(days=6)).isoformat()
    return sum(m["state"] in ("in lemlist", "sending") and m["sent_at"][:10] >= since for m in d["messages"])


SIGNAL_FILTERS = {"stage": "stage", "fits": "fits", "reason": "kind", "signal": "signal", "country": "country", "trust": "trust", "by": "by", **{k: k for k in demand.FIELDS}}
SOURCE_FILTERS = {"group": "group", "state": "state"}


def _filter(rows: list[dict], q: dict, filters: dict, text: tuple) -> tuple[list[dict], dict]:
    """-> (what is left, for every filter its choices with a count). The counts follow the other filters, so no choice leads to an empty list. A signal can have several needs or technologies: then each of them counts."""
    find = q.get("q", "").lower().split()
    rows = [r for r in rows if all(any(w in str(r[t]).lower() for t in text) for w in find)] if find else rows
    on = {name: q[name] for name in filters if q.get(name)}
    each = lambda x: x if isinstance(x, list) else [x or "Not known"]
    fits = lambda r, but=None: all(v in each(r[filters[n]]) for n, v in on.items() if n != but)
    return [r for r in rows if fits(r)], {n: collections.Counter(x for r in rows if fits(r, n) for x in each(r[f])).most_common() for n, f in filters.items()}


def _cut(rows: list, q: dict, name: str) -> dict:
    size = PER_PAGE[name]
    pages = max(1, -(-len(rows) // size))
    n = min(max(1, int(q["page"]) if q.get("page", "").isascii() and q.get("page", "").isdigit() and len(q["page"]) < 7 else 1), pages)
    return {"rows": rows[(n - 1) * size:n * size], "found": len(rows), "page": n, "pages": pages, "size": size}


def view(name: str, d: dict, q: dict) -> dict:
    """Only what this page shows. 9,000 signals would be too much for one page, so the server filters and cuts."""
    has = lambda *k: {x: d[x] for x in k}
    out = {**has("as_of", "today"), "q": q, "box_of": message.BOXES, "counts": counts(d), "stamp": d.get("stamp", ""), "alarms": alarm.silent(d["as_of"], dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)) + d["alarms"]}
    if name == "overview":
        new = sorted((r for r in d["rows"] if r["from"] == "engine" and r["fits"] != "no"), key=lambda r: (r["saved"], r["points"]), reverse=True)
        chain = {"ready": sum(x["state"] == "Ready" for x in d["lines"]), "approved": sum(decision(d, x) == "approve" for x in d["lines"]), **reached(d)}
        base = {"accounts": d["total"]["accounts"], "contacts": d["contacts"], "mails": d["mails"], "emails": d["leads"]["emails"], "checked": len(d["lines"]), "opened": sum(r["check"] not in ("", "waiting", "no link") for r in d["rows"]), "waiting": sum(r["check"] == "waiting" for r in d["rows"])}
        days = [(dt.date.fromisoformat(d["today"]) - dt.timedelta(days=n)).isoformat() for n in range(13, -1, -1)]
        mine, fit = (collections.Counter(r["saved"][:10] for r in d["rows"] if r["from"] == "engine" and (r["fits"] == "yes" or all_)) for all_ in (True, False))
        week = [r for r in d["rows"] if r["from"] == "engine" and r["saved"][:10] >= days[7]]
        out.update(days=[{"day": x, "all": mine[x], "fits": fit[x]} for x in days], groups=[{"id": k, "name": GROUPS[k][0], "n": n} for k, n in collections.Counter(r["group"] for r in week).most_common()], week=len(week), run_at=d["run_at"], found_at=[[r["saved"], r["fits"] == "yes", r["by"] == "search"] for r in d["rows"] if r["from"] == "engine" and r["saved"][:10] >= days[-3]],
                   from_engine=sum(r["from"] == "engine" for r in d["rows"]), waits=sum(m["state"] == "approved" and m.get("route") == "email" and not m.get("no_mail") and not m.get("hold") for m in d["messages"]), by_hand=sum(bool(m.get("open_step")) for m in d["messages"]), ai=round(sum(a["cost"] for a in d["ai"]["agents"]), 2))
        new = [r for r in new if r["group"] != "tender"] or new
        return {**out, **has("total", "sources", "items", "agents"), "fresh": [{k: r[k] for k in r if k != "body"} for r in new[:6]], "count": out["counts"], "chain": chain, "base": base, **standing(d, stages(d)), "steps": FLOW["steps"], "next": d["plan"][0]}
    if name == "outreach":
        now = {(m["account_id"], m["person"]): box_step(m, None, False) for m in reversed(d["messages"]) if m["state"] != "old" and m.get("person")}      # the newest set counts
        lines = [{**x, "step": now.get((x["account_id"], (x["person"] or {}).get("contact_id", "")), ""), "box": BOX_OF_NAME.get(x["kind"], ""), "reachable": x["start"] or "", "decision": decision(d, x), **way(d, x), "note": d["decided"].get(x["account_id"], {}).get("note", "")} for x in d["lines"]]
        tab = q.get("state") if q.get("state") in outreach.ORDER else next((s for s in outreach.ORDER if any(x["state"] == s for x in lines)), "Ready")
        rows, choices = _filter([{**x, "who": " ".join((x[p] or {}).get("name", "") for p in ("person", "second"))} for x in lines if x["state"] == tab], q, {"kind": "kind", "country": "country", "decision": "decision"}, ("company", "who"))
        rows.sort(key=lambda x: x["decision"] != "none")                                # still in the order of the score, the open ones first
        w = next(a for a in d["ai"]["agents"] if a["id"] == "writer")
        out["price"] = round(w["cost"] / w["done"], 3) if w["done"] else 0.05                 # what one set of texts did cost lately
        out["open"] = [f"{x['account_id']}|{x['person']['contact_id']}" for x in rows if x["decision"] == "none" and x["person"]] if tab == "Ready" else []
        return {**out, "plan": message.PLAN, "plans": steps_of(d), "tab": tab, "to_find": d["leads"]["to_find"] if tab == "Ready" else 0, "tabs": {s: sum(x["state"] == s for x in lines) for s in outreach.ORDER}, "approved": sum(x["decision"] == "approve" for x in lines), "contacts": d["contacts"], "mails": d["mails"], "matched": d["matched"], "blocks_at": d["blocks_at"], "looked": d["looked"], "days": score.CFG["blocks_valid_days"], "choices": choices, "list": _cut(rows, q, "lines")}
    if name == "messages":
        from agents import lemlist
        rows = d["messages"]
        tabs = {"To read": lambda m: m["state"] in TO_READ, "Approved": lambda m: m["state"] == "approved" and m["route"] == "email" and not m["no_mail"], "No address": lambda m: m["no_mail"], "LinkedIn": lambda m: m["open_step"],
                "Sent": lambda m: m["state"] in ("in lemlist", "by hand"), "Old": lambda m: m["state"] in ("old", "again")}
        tab = q.get("state") if q.get("state") in tabs else next((t for t, f in tabs.items() if any(map(f, rows))), "To read")
        if tab == "LinkedIn":                                                            # who said yes to an invitation is first, then the strongest reasons
            best = {x["account_id"]: x["score"] for x in d["lines"]}
            rows = sorted(rows, key=lambda m: (m["linkedin"] != "invited", m["linkedin"] == "helper", -best.get(m["account_id"], 0)))
        ready = {x["account_id"] for x in d["lines"] if x["state"] == "Ready" and decision(d, x) == "approve"}
        return {**out, "footer": d["footer"], "footer_from": d["footer_from"], "tab": tab, "tabs": {t: sum(bool(f(m)) for m in rows) for t, f in tabs.items()}, "fields": message.CFG["names"], "plan": message.PLAN, "plans": steps_of(d), "helper": {"waiting": sum(m["open_step"] and not m["linkedin"] for m in rows), "given": sum(m["open_step"] and m["linkedin"] == "helper" for m in rows)}, "today": d["linkedin_today"], "waiting": len(ready - {m["account_id"] for m in rows if m["state"] != "old"}), "to_push": sum(m["state"] == "approved" and m["route"] == "email" and m["waits"] for m in rows), "small": small(d), "to_find": d["leads"]["to_find"], "seen": seen(rows), "launches": lemlist.CFG["send_launches"], "adding": d["adding"], "by_hand": lemlist.CFG["by_hand"], "list": _cut([m for m in rows if tabs[tab](m)], q, "messages")}
    if name == "sequences":
        from agents import lemlist
        return {**out, "small": small(d), "no_address": no_address(d), "to_find": d["leads"]["to_find"], "file": next(iter(d["leads"]["files"]), None), "per_run": lemlist.CFG["per_run"], "per_week": lemlist.CFG["per_week"], "plan": message.PLAN, "fields": message.CFG["names"], "week": this_week(d), "read_hours": lemlist.CFG["read_hours"], "adding": d["adding"], "by_hand": lemlist.CFG["by_hand"], "launches": lemlist.CFG["send_launches"], "seen": seen(d["messages"]), "campaigns": sequences(d), "asked": (d["agents"]["lemlist"]["last"] or {}).get("ended", "")}
    if name == "ideas":
        return {**out, **own_campaigns(d, q)}
    if name == "conversations":
        cut = [r for r in d["replies"] if r["state"] == "open"]
        read = max((r["ended"] for r in d["runs"] if r["agent"] == "lemlist" and r["ended"]), default="")
        firms = sorted({(x["account_id"], x["company"]) for k in ("replies", "talks", "messages") for x in d[k] if x["account_id"] and x["company"]}, key=lambda x: x[1].lower())
        return {**out, "signature": d["signature"], "signature_from": d["signature_from"], "pen": {"send": letter.CFG["send"] and bool(os.environ.get("LEMLIST_API_KEY")), "ai": bool(os.environ.get("ANTHROPIC_API_KEY")), "tones": {k: v["name"] for k, v in letter.CFG["tones"].items()}, "wishes": letter.CFG["wishes"], "name": letter.NAME}, "replies": cut[:40], "read_at": read, "open": len(cut), "done": [r for r in d["replies"] if r["state"] == "done"][:40], "kinds": {k: [v["name"], v["say"]] for k, v in talks.CFG["kinds"].items()}, "states": {k: v["about"] for k, v in talks.CFG["states"].items()},
                "talks": d["talks"][:200], "due": sum(t["due"] for t in d["talks"]), "quiet": sum(t["quiet"] for t in d["talks"]), "meetings": d["meetings"][:30], "firms": firms, "logging": d["logging"]}
    if name == "campaigns":
        one = next((c for c in d["campaigns"] if c["id"] == q.get("id")), None)
        names, by = {c["id"]: c for c in d["campaigns"]}, collections.defaultdict(list)
        for p in d["campaign_people"]:
            by[p["campaign_id"]].append(p)
        inside = by[one["id"]] if one else d["campaign_people"]
        rows, choices = _filter(inside, q, {"result": "result"}, ("name", "company", "title", "email"))
        cut = _cut(rows, q, "people")
        cut["rows"] = [{**p, "campaign": names[p["campaign_id"]]["name"]} for p in cut["rows"]]
        return {**out, "one": one, "campaigns": [{**c, **_numbers(by[c["id"]])} for c in d["campaigns"]], "total": _numbers(inside), "steps": _steps(inside) if one else [], "choices": choices, "list": cut}
    if name == "results":
        from agents import lemlist
        return {**out, **has("results", "sending"), "lines": lemlist.CFG["stop_at"], "blocks": lemlist.CFG["stop_blocks"], "days": lemlist.CFG["days"], "min_sent": lemlist.CFG["min_sent"]}
    if name == "leads":
        return {**out, **has("leads")}
    if name == "activity":
        return {**out, **has("activity")}
    if name == "ai":
        return {**out, **has("ai"), "free": [[a[1], s["name"]] for s in FLOW["steps"] for a in s["agents"] if a[0] not in AI["agents"]], "total": AI["days"]}
    if name == "searches":
        rows, choices = _filter(d["source_rows"], q, SOURCE_FILTERS, ("name", "address", "country"))
        if q.get("gave"):
            rows = [r for r in rows if r["signals"]]
        return {**out, "about": KINDS, **has("imports", "total", "stages", "agents", "finds", "states", "blocks_at", "looked", "sources", "source_why", "groups", "rhythm", "plan", "batch", "runs", "items"), "choices": choices, "ready": sum(x["state"] == "Ready" for x in d["lines"]), "list": _cut(rows, q, "sources")}
    if name == "signals":
        # a link that asks for one kind of signal or for the newest gets all of them, everybody else starts with the reasons to write
        tab = q.get("group") if q.get("group") in (*GROUPS, "best", "all") else "all" if any(q.get(k) for k in ("q", "signal", "reason", "trust", "fits", "stage", "sort", *demand.FIELDS)) else "best"
        tabs, of = collections.Counter(r["group"] for r in d["rows"]), stages(d)
        out.update(standing(d, of), tab=tab, tabs=[{"id": "best", "name": "All reasons", "say": "Every reason to write, the strongest first. Tenders are apart.", "n": len(d["rows"]) - tabs["tender"]}, *({"id": k, "name": GROUPS[k][0], "say": GROUPS[k][1], "n": tabs[k]} for k in GROUPS)])
        for r in d["rows"]:
            r["stage"] = of[r["account_id"]]
        rows, choices = _filter([r for r in d["rows"] if tab in ("all", r["group"]) or (tab == "best" and r["group"] != "tender")], q, SIGNAL_FILTERS, ("company", "title", "words", "signal"))
        if q.get("sort") == "new":
            rows = sorted(rows, key=lambda r: (not r["future"], r["date"]), reverse=True)
        return {**out, **has("total"), "names": d["patterns"]["names"], "needs": {k: v["name"] for k, v in demand.NEEDS.items()}, "topics": {k: v["name"] for k, v in demand.TOPICS.items()}, "choices": choices, "list": _cut(rows, q, "signals")}
    if name == "patterns":
        return {**out, **d["patterns"], "order_days": score.CFG["patterns"]["days"], "stages": FLOW["stages"], "demand": demand.summary(d["rows"], d["today"], stages(d), q)}
    if name == "checks":
        doubt = sorted((r for r in d["rows"] if r["trust"] == "read"), key=lambda r: (r["fits"] != "yes", r["sure"] != "check"))
        return {**out, **has("trust", "states", "future", "total", "checker"), "doubt": doubt[:50], "doubts": len(doubt), "left_out": d["left_out"]}
    from agents import searcher
    looks = collections.defaultdict(list)
    for s, (k, _) in score.CFG["signals"].items():
        looks[k].append(s)
    return {**out, **has("batch", "checker", "total", "sources", "looked"), "steps": FLOW["steps"], "more": [FLOW["book"], FLOW["room"]], "story": FLOW["story"], "per_run": searcher.CFG["per_run"], "kinds": [{"id": k, "name": v["name"], "ask": v["ask"], "signals": looks[k]} for k, v in score.CFG["kinds"].items()]}


def page(path: str, d: dict, query: str = "") -> str:
    name, title = PAGES[path]
    q = {k: v[0][:200].strip() for k, v in up.parse_qs(query).items()}
    data = json.dumps(view(name, d, q), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")          # a headline can hold </script>
    html = (HERE / "base.html").read_text().replace("<!--LOOK-->", LOOK)                                              # it stands there more than once
    for mark, text in {"<!--TITLE-->": title, "<!--BAR-->": bar(path), "<!--CRUMBS-->": crumbs(path), "<!--GUIDE-->": guide(path), "<!--ONWARD-->": onward(path), "<!--LIVE-->": LIVE, "<!--PAGE-->": (HERE / f"{name}.html").read_text(), "<!--DATA-->": data}.items():
        html = html.replace(mark, text, 1)
    return html


LOOK = hashlib.sha256(b"".join(f.read_bytes() for f in (*(HERE / "assets" / n for n in ("brand.css", "live.js", "favicon.svg", "favicon.ico", "apple-touch-icon.png", "share.png")), *sorted((HERE.parent / "web" / "static").iterdir())) if f.is_file())).hexdigest()[:8]            # a changed look gets a new address, so no browser keeps the old one for a day


LIVE = (HERE / "assets" / "live.js").read_text()


def assets() -> dict[str, tuple[bytes, str]]:
    kinds = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".woff2": "font/woff2", ".webp": "image/webp", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}
    return {f"/assets/{f.name}": (f.read_bytes(), kinds[f.suffix]) for f in (HERE / "assets").iterdir() if f.suffix in kinds and f.name != "polish.js"}          # engine/polish.py gives that one out, with its words
