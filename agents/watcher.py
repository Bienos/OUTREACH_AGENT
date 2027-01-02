"""Agent helper, the Watcher. A company that fits should not be found once and then be forgotten. It opens the website of the company, looks for its job list, its news feed and its profiles,
and puts what can be read on the source list. From then on the Searcher reads it like every other source. New companies come first, then those with a signal, then the rest of the companies that fit.
It uses no AI. Profiles on LinkedIn and the like are only kept as a link, the engine never opens them (config/watch.json)."""
import collections
import concurrent.futures as cf
import csv
import datetime as dt
import hashlib
import html
import io
import json
import re
import urllib.parse as up

import requests

from engine import enrich, outreach
from engine.devsites import slugs
from engine.text import domain

from . import careers, checker, store
from .readers import JOB_READERS, READERS, Refused, Web, letters, parse_feed, plain
from .searcher import J

CFG = json.loads((store.ROOT / "config" / "watch.json").read_text())
R = {k: re.compile(CFG[k], re.I) for k in ("job_words", "more_jobs", "news_words", "other_systems")}
NO = {k: re.compile(CFG[f"no_{k}"], re.I) for k in ("jobs", "news")}
NEVER = {k: re.compile(CFG[f"never_{k}"], re.I) for k in NO}
PROFILES = {k: re.compile(v, re.I) for k, v in CFG["profiles"].items()}
OPEN = {"greenhouse": "{}", "ashby": "{}", "lever": "{}", "teamtailor": "https://{}.teamtailor.com", "personio": "https://{}.jobs.personio.de", "recruitee": "https://{}.recruitee.com"}      # job systems that say in the open what a company looks for
SHOWN = {"greenhouse": "https://boards.greenhouse.io/{}", "ashby": "https://jobs.ashbyhq.com/{}", "lever": "https://jobs.lever.co/{}", "smartrecruiters": "https://jobs.smartrecruiters.com/{}", "workable": "https://apply.workable.com/{}"}
FAILED = (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, SyntaxError)              # SyntaxError: XML that is broken


DEAD = "s.last_state = 'read' or s.last_state like 'failed%' and s.fails > 0"                  # it answers and holds nothing, or it failed twice. A site that said no is not looked for somewhere else
EMPTY = f"(s.active = 1 and s.read_count = 0 and ({DEAD}) and (s.id like 'jobs:%' and s.reader <> 'careers' or s.id like 'news:%'))"       # a list that never held one advert: mostly a test account, or another company with that name. Or a news page that was only a guess, such as news.northmoor.example


class Shut(Exception):
    """The most pages for one website are used up."""


class Visit:
    """Opens pages of one website, a few at most, and only where its rules allow it."""
    def __init__(self, web): self.web, self.left = web, CFG["pages"]

    def open(self, url: str) -> tuple[str, str]:
        if self.left < 1:
            raise Shut
        self.left -= 1
        if not self.web.allowed(url):
            raise Refused("robots.txt says no")
        data, r = self.web.get(url)
        return letters(data, r), getattr(r, "url", "") or url


def anchors(page: str, base: str) -> list[tuple[str, str]]:
    out = []
    for h, words in re.findall(r"<a\b[^>]*href=[\"']([^\"'#]+)[^>]*>(.*?)</a>", page, re.S | re.I):
        try:
            u = up.urljoin(base, html.unescape(h).strip())
        except ValueError:                                                                 # an address that is none
            continue
        if u.startswith("http"):
            out.append((u, plain(words)))
    return out


def feed_of(page: str, base: str, sites: set[str]) -> str:
    """The news feed that the page names, on a website of the company or in a known newsroom (news_hosts). Another address there is a counter of visits or a tool. The feed of the comments is none."""
    for tag in re.findall(r"<link\b[^>]*>", page, re.I):
        if re.search(r"application/(?:rss|atom)\+xml", tag, re.I) and not re.search(r"comment|kommentar", tag, re.I) and (m := re.search(r"href=[\"']([^\"']+)", tag)):
            try:
                feed = up.urljoin(base, html.unescape(m[1]))
                host = up.urlparse(feed).hostname or ""
            except ValueError:                                                             # an address that is none
                continue
            if any(host == s or host.endswith("." + s) for s in {*sites, *CFG["news_hosts"]} - {""}):
                return feed
    return ""


def proven(adverts: list[dict], name: str, site: str) -> bool:
    """A job list that we asked for by name can belong to another company with that name. It counts when the adverts hold the website of ours, or its name and a place in our markets. A name of one word has to stand in at least half of them."""
    if any(re.search(rf"(?<![\w-]){re.escape(site)}(?![\w-])", f"{a['body']} {a['link']}", re.I) for a in adverts):
        return True
    ways = checker.spelled(name)
    named = sum(any(p.search(f"{a['title']} {a['body']}") for p in ways) for a in adverts)
    return bool(named) and any(J["place"].search(a["place"] or "") for a in adverts) and (len(re.findall(r"\w+", re.sub(r"\(.*?\)", "", name))) > 1 or named * 2 >= len(adverts))


def system_of(visit: Visit, page: str, url: str) -> tuple[str, str] | None:
    """-> (reader, what it wants) of the open job system that this page is, or leads to"""
    if k := careers.known_system(url):
        return k
    to = careers.leads_to(page, url)
    return ("teamtailor", to.removesuffix("/jobs.rss")) if to.endswith("/jobs.rss") else careers.known_system(to) if to else None


def works(web, reader: str, wants: str) -> bool:
    try:
        READERS[reader](web, {"address": wants})
        return True
    except (Refused, *FAILED):
        return False


def no_list(what: str, u: str) -> bool:
    """Is this certainly no list of jobs or news? Such as a page about building sites ('Baustellen'), school holidays ('vacances'), an imprint ('Impressum') or one single article."""
    return bool(NEVER[what].search(u)) or "myworkdayjobs.com" not in u and not careers.known_system(u) and up.urlparse(u).path.rstrip("/").rsplit("/", 1)[-1].count("-") > CFG["article_words"]


def wrong(what: str, u: str) -> bool:
    """A page that is not followed: no list, a job board, or a page to write to the press."""
    return no_list(what, u) or bool(NO[what].search(u))


def job_list(web, visit: Visit, links: list[tuple[str, str]], name: str, site: str) -> list[dict]:
    """The job page of the company, and its open list when there is one: first by the links on the website, then by asking the open job systems for the name."""
    first = list(dict.fromkeys(u for u, words in links if not wrong("jobs", u) and (R["job_words"].search(up.urlparse(u).netloc + up.urlparse(u).path) or len(words) < 40 and R["job_words"].search(words))))[:3]
    out, found, other = [{"kind": "Job page", "address": first[0]}] if first else [], None, ""
    todo = list(first)
    while todo and not found:
        u = todo.pop(0)
        if (k := careers.known_system(u)) and works(web, *k):
            found = k
            break
        try:
            page, url = visit.open(u)
        except Shut:
            break
        except (Refused, *FAILED):
            continue
        k = system_of(visit, page, url)
        if k and works(web, *k):
            found = k
        elif m := re.search(rf"https?://[\w.-]*(?:{CFG['other_systems']})[^\s\"'<>]*", page, re.I):
            other = other or html.unescape(m[0])
        if u in first:
            todo += [v for v, words in anchors(page, url) if v not in first and R["job_words"].search(f"{v} {words}") and R["more_jobs"].search(f"{v} {words}")][:1]
    if not found:
        for s in [s for s in slugs(name, site) if len(s) >= 4][:2]:
            for reader, form in OPEN.items():
                try:
                    adverts = READERS[reader](web, {"address": form.format(s)})
                except (Refused, *FAILED):
                    continue
                if adverts and proven(adverts, name, site):
                    found = reader, form.format(s)
                    break
            if found:
                break
    if found:
        out.append({"kind": "Job list", "address": found[1], "reader": found[0]})
    elif other:
        out.append({"kind": "Job system", "address": other})
    return out


def deep(u: str) -> tuple[int, int]:
    """How far down a page stands. The list of all news stands above its articles: /news comes before /news/2026/we-grow."""
    path = up.urlparse(u).path.strip("/")
    return len([x for x in path.split("/") if x and not careers.LOCALE.match(x)]), path.count("-")


def look(web, a: dict) -> tuple[str, list[dict]]:
    """One company -> (read | said no | no answer, what we found: kind, address, and the reader when the engine can read it)"""
    site, visit, state, page = domain(a["website"]), Visit(web), "no answer", ""
    if not site:
        return "no answer", []
    for u in (f"https://www.{site}/", f"https://{site}/"):
        try:
            page, url = visit.open(u)
            break
        except Refused:
            state = "said no"
        except (Shut, *FAILED):
            pass
    if not page:
        return state, []
    links, out = anchors(page, url), []
    for kind, rx in PROFILES.items():
        if m := next((m for u, _ in links if (m := rx.match(u))), None):
            out.append({"kind": kind, "address": m[0]})
    news = min((u for u, words in links if domain(u).endswith(site) and not wrong("news", u) and (R["news_words"].search(up.urlparse(u).path) or len(words) < 30 and R["news_words"].search(words))), key=deep, default="")
    sites = {site, domain(url)}                                                                # a website can send us on to the one it uses today
    feed = feed_of(page, url, sites)
    if news:
        out.append({"kind": "News page", "address": news})
        if not feed:
            try:
                feed = feed_of(*visit.open(news), sites)
            except (Refused, Shut, *FAILED):
                pass
    if feed:
        try:
            if web.allowed(feed) and parse_feed(web.get(feed)[0]):
                out.append({"kind": "News feed", "address": feed, "reader": "rss"})
        except (Refused, *FAILED):
            pass
    return "read", out + job_list(web, visit, links, a["name"], site)


WORDS = hashlib.sha256("|".join(CFG[k] for k in ("job_words", "more_jobs", "news_words")).encode()).hexdigest()[:12]


def since_words(db) -> str:
    """Since when the Watcher works with the words of today. Noted with the first run that has them."""
    row = db.execute("select value, at from settings where name = 'watch words'").fetchone()
    if not row or row[0] != WORDS:
        with db:
            db.execute("insert into settings(name, value) values ('watch words', ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (WORDS,))
        row = db.execute("select value, at from settings where name = 'watch words'").fetchone()
    return str(row[1])[:19]


def pick(db, today: dt.date) -> list[dict]:
    """Companies that fit, with a website and without a job list that we read, or with a news page that never worked. A list that never held an advert is none. New ones first, then the ones with the best score, then those without a reason yet, our main group first."""
    ago, tenders = lambda days: (today - dt.timedelta(days=days)).isoformat(), sorted(outreach.TENDERS)
    rows = db.execute(f"""select a.id, a.name, a.country, a.sector, a.people, a.website, a.origin, max(case when s.signal in ({','.join('?' * len(tenders))}) then null else s.points end) as points, max(o.score) as score
      from accounts a left join signals s on s.account_id = a.id left join outreach o on o.account_id = a.id where coalesce(a.website, '') <> '' and (not exists (select 1 from sources s where s.id = 'jobs:' || a.id and s.active = 1 and not {EMPTY}) or exists (select 1 from sources s where s.id = 'news:' || a.id and {EMPTY}))
        and not exists (select 1 from watched w where w.account_id = a.id and (w.at > ? or (w.state = 'read' and w.at > ?)) and not (w.at < ? and w.state = 'read' and a.country in ({','.join('?' * len(CFG['new_words']))}))) group by a.id, a.name, a.country, a.sector, a.people, a.website, a.origin""", (*tenders, ago(CFG["failed_days"]), ago(CFG["again_days"]), since_words(db), *CFG["new_words"])).fetchall()
    out = []
    for r in map(dict, rows):
        new, fits = str(r["origin"]).startswith("found"), enrich.target(r)[0]
        if fits in CFG["look_at"] or fits == "unknown" and new and r["points"] is not None:
            out.append({**r, "new": new, "fits": fits})
    return sorted(out, key=lambda r: (not r["new"], -(r["score"] or 0), CFG["look_at"].index(r["fits"]) if r["fits"] in CFG["look_at"] else 99, r["id"]))


BY_HAND = "switched off by hand"                        # the button on Searches (agents/desk.py)
MOVE = "update sources set reader = ?, address = ?, last_state = '', last_at = null, fails = 0, next_at = '1970-01-01' where id = ?"


def save(db, a: dict, state: str, found: list[dict]) -> collections.Counter:
    """What can be read becomes a source. A source that is there and works stays as it is, and one list is never read for two companies."""
    n = collections.Counter()
    with db:
        for p in found:
            source = ""
            if reader := p.get("reader"):
                what = "jobs" if reader in JOB_READERS else "news"
                source = f"{what}:{a['id']}"
                old = db.execute(f"select s.active, s.reader, s.address, s.last_state, case when {EMPTY} then 1 else 0 end as empty from sources s where s.id = ?", (source,)).fetchone()
                if db.execute("select 1 from sources where reader = ? and address = ? and active = 1 and id <> ?", (reader, p["address"], source)).fetchone():
                    source = ""
                elif not old:
                    db.execute("insert into sources(id, name, reader, address, account_id, country, kind, every_hours) values (?,?,?,?,?,?,?,?)", (source, f"{a['name']}, {what}", reader, p["address"], a["id"], a["country"] or "", "Company jobs" if what == "jobs" else "Company news", CFG["hours"][what]))
                    n["job lists" if what == "jobs" else "news feeds"] += 1
                elif not old["active"] and old["last_state"] == BY_HAND:                     # a person switched it off, and that wins
                    source = ""
                elif not old["active"]:
                    db.execute("update sources set reader = ?, address = ?, active = 1, fails = 0, next_at = '1970-01-01' where id = ?", (reader, p["address"], source))
                    n["sources that work again"] += 1
                elif old["empty"] and (old["reader"], old["address"]) != (reader, p["address"]):
                    db.execute(MOVE, (reader, p["address"], source))
                    n["empty job lists replaced" if what == "jobs" else "dead news pages replaced"] += 1
            else:
                n["links kept"] += 1
            db.execute("insert into places(account_id, kind, address, source_id) values (?,?,?,?) on conflict (account_id, address) do update set kind = excluded.kind, source_id = excluded.source_id", (a["id"], p["kind"], p["address"][:1000], source))
        db.execute("insert into watched(account_id, state) values (?, ?) on conflict (account_id) do update set state = excluded.state, at = current_timestamp", (a["id"], state))
    n[state] += 1
    return n


def follow(db) -> collections.Counter:
    """Pages for jobs and news that we know and did not read yet become sources. A career page without a list that we know is read by agents/careers.py, and a blog or news page without a feed by its links. Only on the website of the company or its own job site, never a job board."""
    n, has = collections.Counter(), {r[0] for r in db.execute(f"select s.id from sources s where (s.id like 'jobs:%' or s.id like 'news:%') and not {EMPTY}")}
    empty = {r[0] for r in db.execute(f"select s.id from sources s where {EMPTY}")}                # their own career page is better
    has |= {f"{'jobs' if r[0] == 'Job list' else 'news'}:{r[1]}" for r in db.execute("select kind, account_id from places where kind in ('Job list', 'News feed')")}          # we know the real list, and when it is not read here another company of the group has it
    blind = {r[0] for r in db.execute("select id from sources where id like 'jobs:%' and active = 1 and reader = 'careers' and last_state = 'read' and read_count = 0")}          # a career page that shows us nothing, while the real list is known
    taken, best = {(r[0], r[1]) for r in db.execute("select reader, address from sources where active = 1")}, {}
    shared = {(r[0].split(":")[0], r[1]) for r in db.execute(f"select s.id, p.address from places p join sources s on s.account_id = p.account_id and s.active = 1 and not {EMPTY} where s.id like 'jobs:%' and p.kind in ('Job system', 'Job page') or s.id like 'news:%' and p.kind = 'News page'")}          # one page is never read for two companies
    rank = {"Job system": 0, "Job page": 1, "News page": 2}
    for r in map(dict, db.execute("""select p.account_id, p.kind, p.address, a.name, a.country, a.sector, a.people, (select max(points) from signals g where g.account_id = a.id) as points
      from places p join accounts a on a.id = p.account_id where p.kind in ('Job system', 'Job page', 'News page') and coalesce(p.source_id, '') = ''""").fetchall()):
        what, u = "news" if r["kind"] == "News page" else "jobs", r["address"]
        known = careers.known_system(u) if r["kind"] == "Job system" else None
        if f"{what}:{r['account_id']}" in has and not (known and f"jobs:{r['account_id']}" in blind) or r["kind"] == "Job system" and "myworkdayjobs.com" not in u and not known or wrong(what, u):
            continue
        if (k := (r["account_id"], what)) not in best or rank[r["kind"]] < rank[best[k]["kind"]]:
            best[k] = r
    with db:
        for (account, what), r in best.items():
            reader, r["page"] = "careers" if what == "jobs" else "page", r["address"]
            if r["kind"] == "Job system" and (known := careers.known_system(r["address"])):
                reader, r["address"] = known
            if (reader, r["address"]) in taken or (what, r["address"]) in shared or enrich.target(r, 34)[0] == "no":
                continue
            taken.add((reader, r["address"]))
            if f"{what}:{account}" in empty | blind:
                db.execute(MOVE, (reader, r["address"], f"{what}:{account}"))
            else:
                db.execute("insert into sources(id, name, reader, address, account_id, country, kind, every_hours) values (?,?,?,?,?,?,?,?)", (f"{what}:{account}", f"{r['name']}, {what}", reader, r["address"], account, r["country"] or "", "Company jobs" if what == "jobs" else "Company news", CFG["hours"][what]))
            db.execute("update places set source_id = ? where account_id = ? and address = ?", (f"{what}:{account}", account, r["page"]))
            n["career pages to follow" if what == "jobs" else "blogs and news pages to follow"] += 1
    return n


def rest(db) -> int:
    """Companies that turned out not to fit, for example when their size came in, are not read any more. Only sources that the Watcher added."""
    rows = db.execute("select s.id, a.country, a.sector, a.people, (select max(points) from signals g where g.account_id = a.id) as points from places p join sources s on s.id = p.source_id join accounts a on a.id = p.account_id where s.active = 1").fetchall()
    gone = [(r["id"],) for r in rows if enrich.target(dict(r), 34)[0] == "no"]                 # 34: a small company counts when its signal is strong, and it may get one
    with db:
        db.executemany("update sources set active = 0, last_state = 'retired' where id = ?", gone)
    return len(gone)


def tidy(db) -> int:
    """Takes out pages that older rules took for a list of jobs or news. The company is looked at again with the rules of today. What gave a signal stays."""
    rows = [r for r in db.execute("select id, address, account_id from sources where active = 1 and reader in ('careers', 'page') and find_count = 0 and (id like 'jobs:%' or id like 'news:%')").fetchall() if no_list("jobs" if r["id"].startswith("jobs:") else "news", r["address"])]
    with db:
        for r in rows:
            if db.execute("select 1 from places where source_id = ?", (r["id"],)).fetchone() and not db.execute("select 1 from signals where source_id = ?", (r["id"],)).fetchone():
                db.execute("delete from seen where source_id = ?", (r["id"],))
                db.execute("delete from adverts where source_id = ?", (r["id"],))
                db.execute("update places set source_id = '' where source_id = ?", (r["id"],))
                db.execute("delete from sources where id = ?", (r["id"],))
                db.execute("delete from watched where account_id = ?", (r["account_id"],))
            else:
                db.execute("update sources set active = 0, last_state = 'retired', fails = 0 where id = ?", (r["id"],))
    return len(rows)


def run(db, today: dt.date | None = None, web=None) -> dict:
    if not CFG["on"]:
        return {"watcher": "off"}
    today, web, n, run_id = today or dt.date.today(), web or Web(), collections.Counter(), store.start(db, "watcher")
    try:
        if gone := rest(db):
            n["do not fit any more"] = gone
        if out := tidy(db):
            n["no list of jobs or news, taken out"] = out
        line = pick(db, today)
        todo = line[:CFG["per_run"]]
        with cf.ThreadPoolExecutor(CFG["workers"]) as pool:                                   # only the websites are asked side by side, the database stays with one
            jobs = {pool.submit(look, web, a): a for a in todo}
            for f in cf.as_completed(jobs):
                try:
                    state, found = f.result()
                except Exception as e:                                                         # one strange website may not stop the others
                    print("Watcher ", jobs[f]["id"], type(e).__name__, str(e)[:100], flush=True)
                    state, found = "no answer", []
                n += save(db, jobs[f], state, found)
        n += follow(db)
        n["companies"], n["still in the line"] = len(todo), len(line) - len(todo)
        return dict(n)
    finally:
        store.finish(db, run_id, n)


# ---- the list for people: as a file on the website, and as a tab in the Google Sheet ----

def table(db) -> list[dict]:
    """Every page of a company that we read or keep as a link, in the columns of config/watch.json."""
    sent = {r["ours"]: r["theirs"] for r in db.execute("select ours, theirs from sheet_rows where tab = 'accounts'")}
    signals = {r[0]: r[1] for r in db.execute("select source_id, count(*) from signals where source_id is not null group by source_id")}
    added = {r[0]: r[1] for r in db.execute("select source_id, min(at) from places where source_id <> '' group by source_id")}          # one question, and not one for each source: that read the whole table 7,000 times in a run
    firm = "a.id as account, a.name, a.country, a.website"
    rows = [(r, "Job list" if r["reader"] in JOB_READERS else "News feed" if r["reader"] == "rss" else "News page", SHOWN.get(r["reader"], "{}").format(r["address"].removeprefix("eu:")), "Yes", str(r["last_at"] or "")[:10], signals.get(r["id"], 0), str(added.get(r["id"]) or "")[:10])
            for r in db.execute(f"select {firm}, s.id, s.reader, s.address, s.last_at from sources s join accounts a on a.id = s.account_id where s.active = 1")]
    read = {(r["account"], where) for r, _, where, *_ in rows}
    rows += [(r, r["kind"], r["address"], "No, only the link", "", "", str(r["at"])[:10]) for r in db.execute(f"select {firm}, p.kind, p.address, p.at from places p join accounts a on a.id = p.account_id where p.source_id = ''") if (r["account"], r["address"]) not in read]
    out = [dict(zip(CFG["columns"], (sent.get(r["account"], r["account"]), r["name"], r["country"] or "", r["website"] or "", *rest_))) for r, *rest_ in rows]
    return sorted(out, key=lambda r: (r["Company"].lower(), r["Account ID"], r["Read by the engine"] != "Yes", r["What it is"], r["Address"]))


def file(db) -> str:
    safe = lambda t: "'" + t if t[:1] in tuple("=+-@") else t                                  # a name must not become a formula in Excel
    f = io.StringIO()
    w = csv.DictWriter(f, CFG["columns"])
    w.writeheader()
    w.writerows({k: safe(str(v)) for k, v in r.items()} for r in table(db))
    return "\ufeff" + f.getvalue()                                                               # the mark tells Excel that ä and ł are written in UTF-8
