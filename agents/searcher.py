"""Agent 1, the Searcher. Takes the sources that are due, reads them, keeps only what is new and matters, and puts it in 'finds' for the Matcher.
It never decides which company something belongs to, unless the source is the company's own page. It uses no AI, so a day of searching costs nothing in tokens."""
import collections
import concurrent.futures as cf
import datetime as dt
import itertools
import json
import re
import threading
import zlib

from engine import enrich, facts
from engine.enrich import COUNTRIES
from engine.text import employer_site, like, tender_name

from . import advert_line, articles, careers, roundups, store
from .readers import BOARD_READERS, JOB_READERS, OWN_WORDS, PUBLIC_BUYER, READERS, TENDER_READERS, Refused, Web, advert_text, bamboohr_text, near, oracle_text

CFG = json.loads((store.ROOT / "config" / "look_for.json").read_text())
NEVER, NOT_SO = re.compile(CFG["never"], re.I), re.compile(CFG["not_so"], re.I)
NEWS, KNOWN = ([(r["signal"], [re.compile(x, re.I) for x in r["all"]], re.compile(r["not"], re.I) if r.get("not") else None, r.get("title_only", False)) for r in CFG[k]] for k in ("news", "news_known"))
J = {k: re.compile(v, re.I) if isinstance(v, str) else v for k, v in CFG["jobs"].items()}
TOPIC, NOT_TENDER = re.compile(CFG["tender_topic"], re.I), re.compile(CFG["tender_never"], re.I)
STOP = re.compile(r"[.!?:•*\n](?=\s|$)")                                              # the end of a sentence
OLD_NEWS_DAYS = CFG["news_days"]
FEED = {k: re.compile(v, re.I) for k, v in CFG["tender_feed"].items()}
NEAR = re.compile(CFG["near"]["words"], re.I)
EMPLOYERS = {k: re.compile(v, re.I) if isinstance(v, str) else v for k, v in CFG["employers"].items()}


def sentence(text: str, spots: list[int]) -> str:
    """The words on the page that prove it."""
    a, b = max(0, min(spots) - 90), max(spots) + 160
    return ("…" if a else "") + text[a:b].strip() + ("…" if b < len(text) else "")


def news(title: str, body: str) -> list[tuple[str, str]]:
    """-> [(signal, proof)], at most two. The title decides first. The summary counts only when the title names one half of it."""
    if NEVER.search(title):
        return []
    text, out = f"{title}. {body[:900]}", []
    opposite = bool(NOT_SO.search(title))                                              # 'has no plans to replace', 'scraps its takeover'
    for name, need, no, title_only in [*NEWS, *KNOWN]:
        if no and no.search(title) or name in {n for n, _ in out} or opposite and name not in CFG["even_so"]:
            continue
        hits = [n.search(title if title_only else text) for n in need]
        if all(hits) and any(h.start() < len(title) for h in hits) and max(h.start() for h in hits) - min(h.start() for h in hits) < 320:
            out.append((name, sentence(text, [h.start() for h in hits])))
    return out[:2]


def only_known(title: str, body: str, signal: str) -> bool:
    """Did only a wide rule (news_known) take this headline? It counts for companies that we know, and nobody asks who else it could be."""
    return any(n == signal for n, _ in news(title, body)) and not any(name == signal and not (no and no.search(title)) and all(n.search(title if title_only else f"{title}. {body[:900]}") for n in need) for name, need, no, title_only in NEWS)


def age(day: str, today) -> int | None:
    try:
        return (today - dt.date.fromisoformat(day)).days
    except ValueError:
        return None


def is_tech(title: str) -> bool:
    return bool(J["tech_title"].search(title)) and not J["not_title"].search(title) and (not J["not_soft"].search(title) or bool(J["clear"].search(title)))


def about_tech(title: str) -> bool:
    """Not a developer, but somebody who works on the same systems: the business analyst for a new core system says more about it than three developers."""
    return bool(J["also_title"].search(title)) and not J["not_title"].search(title) and not J["not_soft"].search(title)


def in_reach(place: str, home: str = "") -> bool:
    """Is this job in Europe? 'Cambridge, MA' and 'London, Ontario' are not. Only 'Remote' means the country of the company, and without one nobody knows."""
    if not place or J["remote"].fullmatch(place.strip()):
        return not place or home in COUNTRIES
    parts = [(len(J["place"].findall(x)), J["place_not"].search(x)) for x in re.split(r"[;|•]| / | or ", place)]
    return any(n and (n > 1 or not away) for n, away in parts)


def in_body(rx, body: str, own: bool = False):
    """The first place that describes the work. 'Experience with legacy systems' is a wish for the person, not news about the company. 'No external agencies, please' and 'no mainframe' say the opposite.
    own: it has to be about the company itself, so 'the legacy systems of our customers' does not count."""
    def good(m):
        before = body[max(0, m.start() - 110):m.start()]
        a = max((x.end() for x in STOP.finditer(body, max(0, m.start() - 250), m.start())), default=max(0, m.start() - 250))
        end = STOP.search(body, m.end())
        line = body[a:end.start() if end else m.end() + 200]
        return not J["wish"].search(before) and not J["wish_after"].search(body[m.end():m.end() + 60]) and not J["none"].search(before) and not J["not_us"].search(line) and not (own and J["theirs"].search(line))
    return next(filter(good, rx.finditer(body)), None)


def jobs(items: list[dict], today, home: str = "") -> list[dict]:
    """One company's job list -> a few signals about the company, not one per advert."""
    sure = lambda i: is_tech(i["title"]) or bool(i.get("tech")) and not J["not_title"].search(i["title"]) and not J["not_soft"].search(i["title"])          # tech: the board itself sorts it under IT
    tech = [i for i in items if sure(i) and in_reach(i.get("place") or "", home)]         # only jobs in our markets
    wide = tech + [i for i in items if i["body"] and not sure(i) and about_tech(i["title"]) and in_reach(i.get("place") or "", home)]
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
    for key, signal, where in (("outside", "Works with outside teams", "body"), ("old_system", "Replacing an old system", "body"), ("rebuild", "Rebuilding the software", "body"), ("data", "Data project", "body"), ("contract", "Looks for contractors", "title"), ("leader", "Looks for a leader", "title")):
        g = [(i, in_body(J[key], i["body"], key in ("old_system", "rebuild", "data")) if where == "body" else J[key].search(i["title"])) for i in (wide if key in ("old_system", "rebuild", "data") else tech)]
        g = [(i, m) for i, m in g if m]
        if g:
            i, m = g[0]
            say = {"outside": "A job advert says the team works with outside suppliers", "old_system": "A job advert names an old system or a move", "rebuild": "A job advert says that software is built new", "data": "A job advert names a new data platform", "contract": "Looks for people on a contract or for a fixed time", "leader": "Looks for a technology leader"}[key]
            add(signal, [x for x, _ in g], f"{say}: {names([x for x, _ in g])}.", sentence(i[where], [m.start(), m.end()]) if where == "body" else i["title"])
    return out


FEW = threading.Semaphore(CFG["careers_at_once"])                  # the lists of large employers are big files, and the server is small


def own_jobs(web, s: dict) -> list[dict]:
    """The career page of a company, whatever system is behind it (agents/careers.py). have: the adverts that we opened before, so each one is opened once."""
    with FEW:
        return careers.read(web, s["address"], is_tech, lambda text: bool(J["place"].search(text)), s.get("have") or {}, CFG["career_pages"])[0]


READERS["careers"] = own_jobs
LISTED = {k: READERS[k] for k in ("smartrecruiters", "oracle", "bamboohr")}
TEXT_OF = {"smartrecruiters": advert_text, "oracle": oracle_text, "bamboohr": bamboohr_text}


def with_texts(web, s: dict, reader: str = "smartrecruiters") -> list[dict]:
    """SmartRecruiters, Oracle and BambooHR give a list without texts, and BambooHR without dates too. The jobs that matter are opened, each one once and some on one visit, so that outside teams and old systems named in them are seen too.
    Without 'have' somebody only asks if the list works (agents/watcher.py)."""
    items, have, left = LISTED[reader](web, s), s.get("have"), CFG["career_pages"]
    if have is None:
        return items
    for i in items:
        if i["item"] in have:
            i["body"], i["published"] = have[i["item"]].get("body") or "", i["published"] or have[i["item"]].get("published") or ""
        elif left and is_tech(i["title"]) and in_reach(i["place"], near(s)):
            left -= 1
            try:
                text = TEXT_OF[reader](web, s["address"], i["item"])
                i["body"], i["published"] = text if isinstance(text, tuple) else (text, i["published"])
            except Refused:                                                                        # the list itself is good
                left = 0
            except Exception:                                                                      # one advert that is gone may not cost the others
                pass
    return items


READERS["smartrecruiters"] = with_texts
READERS["oracle"] = lambda web, s: with_texts(web, s, "oracle")
READERS["bamboohr"] = lambda web, s: with_texts(web, s, "bamboohr")
LINKS = READERS["page"]


def news_page(web, s: dict) -> list[dict]:
    """A news page by its links. When it holds no link, or none with a day, the links are mostly the menu, and the newest articles come from the site's list for search engines (agents/articles.py)."""
    items = LINKS(web, s)
    if s.get("have") is None or any(i["published"] for i in items) or items and s.get("kind") not in CFG["articles"]["kinds"]:
        return items
    try:
        with FEW:
            more = articles.read(web, s["address"], s["have"], dt.date.today(), CFG["articles"])
    except Exception:                                                                              # the page itself was open, and what it shows still counts
        if not items:
            raise
        more = []
    there = {i["item"] for i in more}
    return more + [i for i in items if i["item"] not in there]


READERS["page"] = news_page
READERS["roundup"] = lambda web, s: roundups.read(web, s["address"], dt.date.today())
OPENED_ONCE = {"careers", "smartrecruiters", "oracle", "bamboohr", "page"}                                            # what they opened is kept in the table 'adverts'


def employers(items: list[dict], today) -> list[dict]:
    """The job feed of a whole country -> the same signals as from the job page of each employer. Firms that rent out people, and public offices, are left out."""
    by, out = collections.defaultdict(list), []
    for i in items:
        if i["company"]:
            by[i["company"]].append(i)
    for name, own in by.items():
        if EMPLOYERS["not"].search(name) or EMPLOYERS["public"].search(name) or sum(bool(EMPLOYERS["client"].search(i["body"])) for i in own) >= len(own) * EMPLOYERS["client_share"]:
            continue
        site = next((x for x in (employer_site(i.get("site", "")) for i in own) if x), "") or next((x for i in own for x in map(employer_site, i.get("sites", [])) if x and like(name, x)), "")
        size = max(filter(None, (facts.people(i["body"]) for i in own)), default=None)
        lands = collections.Counter(i["country"] for i in own if i["country"])                       # an employer with adverts in two countries is one company, and most of its jobs say where
        own = [{**i, "country": lands.most_common(1)[0][0]} for i in own] if lands else own
        about = (f"Employer website: {site} . " if site else "") + (f"{size[1]} . " if size else "")
        out += [{**s, "body": about + s["body"]} for s in jobs(own, today)]
    return out


def board(source) -> bool:
    """A job board with adverts of many employers"""
    return source["reader"] in BOARD_READERS or source["reader"] == "rss" and source["kind"] == "Job adverts"


def who(i: dict) -> str:
    """The employer of an advert on a job board: 'Java Developer @ Northmoor [50.000 €]', or 'Northmoor • High Street 1' at the start of the text. '' when the board does not say it."""
    if " @ " in i["title"]:
        return re.sub(r"\s*\[[^\]]*\]?\s*$", "", i["title"].rsplit(" @ ", 1)[1]).strip()
    name = i["body"][:90].split(" • ")[0].strip() if " • " in i["body"][:90] else ""
    return name if len(name) <= 60 else ""


def look(source: dict, items: list[dict], known, today) -> tuple[list[dict], list[str]]:
    """-> (finds, items seen for the first time)"""
    fresh = [i for i in items if i["item"] not in known and i["title"]]
    first_visit = not known
    if source["reader"] in JOB_READERS:
        return jobs(items, today, near(source)), [i["item"] for i in fresh]
    if source["reader"] == "jobtech" and source["address"].startswith("field:"):
        return employers(items, today), [i["item"] for i in fresh]
    if board({"kind": "", **source}):                                                        # every advert counts each time, so that several of one employer are seen together
        return employers([{**i, "company": i["company"] or who(i), "title": i["title"].rsplit(" @ ", 1)[0]} for i in items], today), [i["item"] for i in fresh]
    no_date = [i for i in items if not i["published"]]
    moved = len(no_date) >= 10 and sum(not i["published"] for i in fresh) > len(no_date) * 0.6          # nearly every link is new: the page was built again, and old news stands under new addresses
    out = []
    dated = [i for i in items if source["reader"] == "page" and i["published"] and i["title"] and i["item"] in known]          # seen before its day was known. One find is never saved twice
    for i in fresh + dated:
        if source["reader"] == "roundup":                                                          # the paragraph itself says what it is and when. Without a day it counts only when it was not there on the visit before
            a = age(i["published"], today)
            if a is None and not first_visit or a is not None and -2 <= a <= CFG["roundups"]["days"]:
                out.append(i)
            continue
        if source["reader"] in TENDER_READERS:
            end = re.search(r"Closing date: (\d{4}-\d{2}-\d{2})", i["body"])
            if NOT_TENDER.search(i["title"]) or not enrich.CFG["public_bodies"]["tenders"] and enrich.institution(i["company"], "", PUBLIC_BUYER in i["body"]):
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
            if i["company"] and is_tech(i["title"]):
                hit = next(((n, m) for k, n in (("outside", "Works with outside teams"), ("old_system", "Replacing an old system")) if (m := in_body(J[k], i["body"], k == "old_system"))), None)
                if hit:
                    out.append(dict(i, signal=hit[0], proof=sentence(i["body"], [hit[1].start(), hit[1].end()])))
            continue
        if end := FEED["deadline"].search(i["body"]):                                              # a notice of a purchase, not news. The feed does not say which country it is from
            if FEED["topic"].search(i["title"]) and not NOT_TENDER.search(i["title"]) and not FEED["never"].search(i["title"]) and dt.date(int(end[3]), int(end[2]), int(end[1])) >= today:
                out.append(dict(i, title=tender_name(i["title"]), signal="Open tender", proof=i["title"]))
            continue
        a = age(i["published"], today)
        if a is not None and not -2 <= a <= OLD_NEWS_DAYS or a is None and (first_visit or moved):            # no date on a first visit: it may be years old
            continue
        out += [dict(i, signal=s, proof=p) for s, p in news(i["title"], i["body"])]
    return out, [i["item"] for i in fresh]


def left_out(source: dict, items: list[dict], finds: list[dict], new: list[str], today) -> list[dict]:
    """Fresh news that no rule took although the title sounds like our topics. Only to look at, nothing else uses it."""
    if source["reader"] not in ("rss", "page") or source.get("kind") == "Job adverts":
        return []
    took, first = {f["title"] for f in finds}, set(new)
    return [i for i in items if i["item"] in first and i["title"] not in took and NEAR.search(i["title"]) and not NEVER.search(i["title"]) and (a := age(i["published"], today)) is not None and -2 <= a <= OLD_NEWS_DAYS]


SORT = json.loads((store.ROOT / "config" / "sorter.json").read_text())


def to_sort(source: dict, items: list[dict], finds: list[dict], new: list[str], known, today) -> list[dict]:
    """Fresh news that no rule took, for the Sorter. Without a date only from the company's own page, and only what was not there before."""
    if source["reader"] not in OWN_WORDS or source.get("kind") in SORT["kinds_out"] or source["name"] in SORT["skip"]:
        return []
    took, first, out = {f["link"] for f in finds}, set(new), []
    no_date = [i for i in items if i["item"] in first and not i["published"]]
    fine = bool(known) and bool(source["account_id"]) and len(no_date) <= max(10, len(items) * 0.6)          # nearly everything new: the page was built again
    for i in items:
        a = age(i["published"], today)
        if i["item"] in first and i["link"] and i["link"] not in took and len(i["title"]) >= SORT["min_title"] and not NEVER.search(i["title"]) and (fine if a is None else -2 <= a <= SORT["days"]):
            out.append(i)
    return out[:SORT["per_source"]]


STILL = """insert into still_open(signal_id, at) select s.id, ? from signals s join finds f on f.id = s.find_id where s.source_id = ? and s.signal = ? and f.source_id = ? and coalesce(f.company, '') = ?
  on conflict (signal_id) do update set at = excluded.at where still_open.at <> ?"""


def for_reader(db, s: dict, items: list[dict], finds: list[dict], today) -> int:
    """Adverts of a company that fits whose words no rule understood wait for the Advert reader. What is gone from the list goes here too, and what it found stays as fresh as the advert."""
    if not s["account_id"] or s["reader"] not in JOB_READERS or not items:
        return 0
    here, had = {i["item"] for i in items}, {r["item"]: r["state"] for r in db.execute("select item, state from to_read where source_id = ?", (s["id"],))}
    db.executemany("delete from to_read where source_id = ? and item = ?", [(s["id"], i) for i in had if i not in here])
    for i in (i for i, state in had.items() if state == "found" and i in here):
        db.execute("update still_open set at = ? where signal_id in (select g.id from signals g join finds f on f.id = g.find_id where f.source_id = ? and f.item = ?)", (today.isoformat(), s["id"], f"read:{i}"[:400]))
    if s.get("fits") not in advert_line.CFG["fits"] or not advert_line.needed(db):
        return 0
    wanted = lambda i: (is_tech(i["title"]) or about_tech(i["title"])) and in_reach(i.get("place") or "", near(s))
    return db.executemany("insert or ignore into to_read(source_id, item, title, body, link, published) values (?,?,?,?,?,?)", [(s["id"], i["item"], i["title"][:300], i["body"], i["link"], i["published"] or "") for i in advert_line.waiting(items, finds, set(had), wanted, today)]).rowcount


def lists(source) -> bool:
    """A source that shows every open advert each time, so an advert that is gone is filled."""
    return source["reader"] in JOB_READERS or source["reader"] == "jobtech" and source["address"].startswith("field:") or board(source)


def pick(rows, limit: int) -> list[dict]:
    """One batch out of the line. Some sites allow only a few questions at a time: the rest of theirs waits for the next batch and takes no place in this one.
    New sources stand first in the line. So that hundreds of new ones don't keep away those that we read already, these have at least half of the places of their site."""
    rows, part = [dict(r) for r in rows], collections.defaultdict(list)
    for r in rows:
        if shy := next((site for site in CFG["per_run"] if site in r["address"] or site == r["reader"]), None):
            part[shy].append(r)
    wait = set()
    for shy, own in part.items():
        most = CFG["per_run"][shy]
        again = [r for r in own if r.get("last_at")]
        first = again[:max(most // 2, most - (len(own) - len(again)))]
        go = {r["id"] for r in first + [r for r in own if not r.get("last_at")][:most - len(first)]}
        wait |= {r["id"] for r in own} - go
    return [r for r in rows if r["id"] not in wait][:limit]


def pause(source, found: bool, empty: bool = False) -> int:
    """Hours until the next visit. A company's own page that never gave a signal is read less often."""
    if source["account_id"] and not found and not source["find_count"]:
        return max(min(source["every_hours"], CFG["batch"]["fit_hours"]) if source.get("fits") == "yes" else source["every_hours"], CFG["batch"]["quiet_hours"])
    if empty and "news.google.com" in source["address"] and not source["read_count"]:                  # a news search that never had an answer keeps its place, but once a week is enough
        return max(source["every_hours"], 24 * 7)
    return min(source["every_hours"], CFG["batch"]["fit_hours"]) if source["account_id"] and source.get("fits") == "yes" else source["every_hours"]


def turn(source_id: str, now: dt.datetime, wait: int) -> str:
    """The next visit. Each source has its own hour of the day, so that they come all day long and not in one wave: up to 12 hours sooner or later than the wait."""
    if wait < 24:
        return (now + dt.timedelta(hours=wait)).isoformat(timespec="seconds")
    start, minute = now + dt.timedelta(hours=wait - 12), zlib.crc32(source_id.encode()) % 1440
    at = start.replace(hour=minute // 60, minute=minute % 60, second=0, microsecond=0)
    return (at if at >= start else at + dt.timedelta(days=1)).isoformat(timespec="seconds")


def due(db, now: str, limit: int, readers: list[str] | None = None) -> list[dict]:
    q, a = "select s.*, (select l.fits from lines l where l.account_id = s.account_id) as fits from sources s where s.active = 1 and s.next_at <= ?", [now]
    if readers:
        q += f" and s.reader in ({','.join('?' * len(readers))})"
        a += readers
    return pick(db.execute(q + " order by s.next_at, s.every_hours", a), limit)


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


def sooner(db) -> int:
    """The pages of companies that fit are read at least every fit_hours. One that waits longer, because the lead database said once a week or a month, gets its turn sooner. One that failed or said no keeps its wait."""
    most, n = CFG["batch"]["fit_hours"], 0
    for s in db.execute("""select s.id, s.last_at, s.next_at from sources s join lines l on l.account_id = s.account_id
      where s.active = 1 and l.fits = 'yes' and s.every_hours > ? and s.last_state = 'read' and s.last_at is not null""", (most,)).fetchall():
        at = turn(s["id"], dt.datetime.fromisoformat(s["last_at"]), most)
        if at < s["next_at"]:
            db.execute("update sources set next_at = ? where id = ?", (at, s["id"]))
            n += 1
    return n


def moved(db, rows) -> int:
    """A source that got another address in config/sources.json is read there from the next run on. What was seen before stays known."""
    want = {r[0]: r[3] for r in rows}
    new = [(want[r[0]], r[0]) for r in db.execute("select id, address from sources where account_id is null").fetchall() if r[0] in want and want[r[0]] != r[1]]
    db.executemany("update sources set address = ?, last_state = '', last_at = null, fails = 0, next_at = '1970-01-01' where id = ?", new)
    return len(new)


def home(source: dict) -> str:
    """The country of a find when the item says none. A paper or a news search writes about companies from everywhere, so there it stays open: its own country says nothing about them. A list of jobs or purchases is about its own country."""
    news = source["reader"] in (*OWN_WORDS, "roundup") and not source["account_id"] and source["kind"] not in ("Job adverts", "Tenders")
    return "" if news else near(source)


def retire(db, gone: list[str]) -> int:
    """Sources that config/sources.json does not want any more. Their finds stay."""
    n = 0
    for i in range(0, len(gone), 200):
        part = gone[i:i + 200]
        n += db.execute(f"update sources set active = 0, last_state = 'retired', fails = 0 where active = 1 and id in ({','.join('?' * len(part))})", part).rowcount
    return n


def silent(db, s: dict, ok: bool, items: list[dict]) -> None:
    """Counts how often in a row a source opened but showed nothing at all, although it did before. Mostly the site was built again. A job list may be empty. Shown by engine/alarm.py."""
    if items:
        db.execute("delete from silent where source_id = ?", (s["id"],))
    elif ok and s["read_count"] and s["reader"] in OWN_WORDS and "news.google.com" not in s["address"]:
        db.execute("insert into silent(source_id, times) values (?, 1) on conflict (source_id) do update set times = silent.times + 1", (s["id"],))


def line(db, now: dt.datetime | None = None) -> dict:
    """What waits after this run, for the log. An empty Searcher is fine only when nothing is due."""
    now = now or dt.datetime.now()
    at = lambda hours: (now + dt.timedelta(hours=hours)).isoformat(timespec="seconds")
    turns = [r[0] for r in db.execute("select next_at from sources where active = 1 order by next_at")]
    return {"active": len(turns), "due now": sum(t <= at(0) for t in turns), "due in 6 hours": sum(t <= at(6) for t in turns), "due in 24 hours": sum(t <= at(24) for t in turns), "open but never held anything": db.execute("select count(*) from sources where active = 1 and last_state = 'read' and read_count = 0").fetchone()[0], "switched off after failures": db.execute("select count(*) from sources where active = 0 and fails > 0 and (last_state like 'failed%' or last_state like 'said no%')").fetchone()[0],
            "next": next((t for t in turns if t > at(0)), ""), "last read": db.execute("select max(last_at) from sources").fetchone()[0] or "",
            "rhythm": {f"{r[0]} h": r[1] for r in db.execute("select every_hours, count(*) from sources where active = 1 group by every_hours order by every_hours")}}


def run(db, limit=None, readers=None, web=None, today=None, workers=40, say=print) -> dict:
    today, web = today or dt.date.today(), web or Web()
    now = dt.datetime.now().isoformat(timespec="seconds")
    with db:
        earlier = sooner(db)
    run_id, todo, n = store.start(db, "searcher"), due(db, now, limit or CFG["batch"]["sources"], readers), collections.Counter()
    known = {s["id"]: {r[0]: str(r[1]) for r in db.execute("select item, first_at from seen where source_id = ?", (s["id"],))} for s in todo}
    long_ago = (today - dt.timedelta(days=CFG["forget_days"])).isoformat()

    for s in todo:
        if s["reader"] in OPENED_ONCE:
            s["have"] = {r[0]: json.loads(r[1]) for r in db.execute("select item, data from adverts where source_id = ?", (s["id"],))}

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
            s, state, finds, new, items, k, waits = jobs_.pop(f), "read", [], [], [], k + 1, False
            busy = False                                                                               # 'slow down' is about how fast we ask, not about this source
            try:
                items = f.result()
                finds, new = look(s, items, known[s["id"]], today)
            except Refused as e:
                state, waits, busy = f"said no: {e}", not e.asked, e.code == 429 or "answered 429" in str(e)
            except Exception as e:
                state = f"failed: {type(e).__name__} {str(e)[:80]}"
            if waits:                                                                                  # others on the same site were refused, this one was never asked: it is not its fault and it comes again soon
                with db:
                    db.execute("update sources set next_at = ? where id = ?", (turn(s["id"], dt.datetime.now(), CFG["batch"]["retry_hours"]), s["id"]))
                n["sources that wait for a busy site"] += 1
                continue
            ok = state == "read"
            again = state.startswith("failed") and not s["fails"] and not str(s["last_state"] or "").startswith("failed")          # the first time it is mostly a hiccup: once more soon, and only then it counts
            wait = pause(s, bool(finds), not items) if ok else max(24, s["every_hours"]) if busy else CFG["batch"]["retry_hours"] if again else min(24 * 7, s["every_hours"] * 2 ** min(s["fails"] + 1, 4))
            with db:                                                                                   # one source, one step: seen and finds are saved together
                db.executemany("insert or ignore into seen(source_id, item) values (?, ?)", [(s["id"], i) for i in new])
                if items:                                                                              # what has not stood there for so long does not come back, and if it does, 'finds' still knows it
                    here = {i["item"] for i in items}
                    old = [(s["id"], i) for i, first in known[s["id"]].items() if first < long_ago and i not in here]
                    db.executemany("delete from seen where source_id = ? and item = ?", old)
                    n["old items forgotten"] += len(old)
                if s["reader"] in OPENED_ONCE and ok:                                                    # only what stands there today
                    db.execute("delete from adverts where source_id = ?", (s["id"],))
                    db.executemany("insert or ignore into adverts(source_id, item, data) values (?,?,?)", [(s["id"], i["item"], json.dumps(i, ensure_ascii=False)) for i in items if i["body"] or s["reader"] == "careers"])
                saved = 0
                for x in left_out(s, items, finds, new, today):
                    if n["rejected, kept to look at"] < CFG["near"]["per_run"]:
                        n["rejected, kept to look at"] += db.execute("insert or ignore into left_out(link, title, source, country, published, day) values (?,?,?,?,?,?)", (x["link"], x["title"][:300], s["name"], s["country"] or "", x["published"], today.isoformat())).rowcount
                for x in to_sort(s, items, finds, new, known[s["id"]], today):
                    n["for the Sorter"] += db.execute("insert or ignore into to_sort(link, source_id, title, body, published) values (?,?,?,?,?)", (x["link"], s["id"], x["title"][:300], (x["body"] or "").strip("- ")[:SORT["body"]], x["published"] or "")).rowcount
                if ok:
                    n["adverts for the AI"] += max(0, for_reader(db, s, items, finds, today))
                if s["reader"] == "ted" and ok:                                                        # notices from before the whole text was read get it now
                    db.executemany("update signals set body = ? where source_id = ? and link = ? and length(coalesce(body, '')) < 60", [(i["body"][:3000], s["id"], i["link"]) for i in items if len(i["body"]) >= 60])
                for x in finds:
                    saved += db.execute("insert or ignore into finds(source_id, item, title, body, link, published, company, company_country, signal, proof) values (?,?,?,?,?,?,?,?,?,?)", (s["id"], x["item"], x["title"], x["body"][:3000], x["link"], x["published"], x["company"], x["country"] or home(s), x["signal"], x["proof"][:600])).rowcount
                if ok and lists(s):                                                                    # these adverts stand there today, so what they say is as fresh as today
                    for x in finds:
                        n["still open"] += db.execute(STILL, (today.isoformat(), s["id"], x["signal"], s["id"], x["company"] or "", today.isoformat())).rowcount
                db.execute("update sources set last_at = ?, last_state = ?, next_at = ?, fails = case when ? then 0 else fails + ? end, active = case when ? or fails < 5 then active else 0 end, read_count = read_count + ?, find_count = find_count + ? where id = ?",
                           (now, state, turn(s["id"], dt.datetime.now(), wait), ok, int(not again and not busy), ok or busy, len(items), saved, s["id"]))
                silent(db, s, ok, items)
            n["sources read" if ok else "sources that said no" if state.startswith("said") else "sources that failed"] += 1
            n["items"] += len(items)
            n["new items"] += len(new)
            n["finds"] += saved
            if k % 250 == 0:
                say(k, dict(n), flush=True)
    with db:
        db.execute("delete from left_out where day < ?", ((today - dt.timedelta(days=CFG["near"]["days"])).isoformat(),))
    if earlier:
        n["pages of companies that fit, read sooner"] = earlier
    store.finish(db, run_id, n)
    return dict(n)
