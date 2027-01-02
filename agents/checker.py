"""Agent helper, the Checker. Opens the links of the signals that came from the sheet, a small share in every run, and writes down whether the page still opens and names the company.
Companies that wait only because nobody opened their link come first. A page on the company's own website counts as theirs when it also holds the fact.
A company that the engine found by its name in a headline can be another one with the same name. There the page has to give the full name and lead to the company's own website. Pat chose this on 30 December 2026.
Signals that the engine found with only a headline get the text of their page too, so that a person and the Writer have something to read. A page that says its own date fills in a missing date. Nothing that is already there is replaced.
It uses no AI. What it saw goes into the table 'checks', and which pages were fetched for their text into 'texts'."""
import collections
import concurrent.futures as cf
import datetime as dt
import json
import re
import urllib.parse as up

import requests

from engine import facts, limits, score
from engine.company import NO_SITE
from engine.text import GENERIC, LEGAL, domain, first_link, key, like, names
from engine.text import plain as bare

from . import inbox, store
from .readers import Refused, Web, plain
from .searcher import CFG, sentence

C = CFG["checker"]
WAITS = "Open the link"                                                                # how engine/outreach.py says that a company waits for this
LOOKED = "Not in the text, the description or the address of the page, also not as a short name"               # rows without this note are from before the Checker looked there
BEFORE = ("", "Not in the text, the description or the address of the page")             # notes of older checks: a company that waits is looked at once more


def spelled(name: str) -> list[re.Pattern]:
    """The ways a page may write the company: with or without 'plc', and the name in brackets. One word alone has to be written as a name, so that 'tide' is not 'Tide'."""
    out = []
    for n in [re.sub(r"\([^)]*\)", " ", name)] + re.findall(r"\(([^)]{4,})\)", name):
        words = re.findall(r"\w+", n)
        while len(words) > 1 and re.fullmatch(LEGAL, words[-1].lower()):
            words.pop()
        words = next((words[:i] for i in range(1, len(words)) if key(" ".join(words[:i])) == key(" ".join(words))), words)          # forms of two words, such as A/S
        if words and len("".join(words)) > 1:
            one = len(words) == 1
            say = "(?:" + "|".join(dict.fromkeys(re.escape(w) for w in (words[0], words[0].upper()))) + ")" if one else r"\W{1,3}".join(re.sub("ue|ü", "(?:ue|ü)", re.sub("oe|ö", "(?:oe|ö)", re.sub("ae|ä", "(?:ae|ä)", re.escape(w)))) for w in words)
            out.append(re.compile(rf"(?<!\w){say}(?!\w)", 0 if one else re.I))
    return out


def shorter(name: str, fact: str, taken: set[str]) -> list[str]:
    """Shorter names that our own words about this page use for the company: 'Tarnhelm' for 'Grupa Tarnhelm', 'Amber Quill' for 'Amber Quill Feather', 'DLX' for a name with (DLX).
    Only when the short name belongs to no other company that we know, and is more than an everyday word, a place or a kind of company. A town or a state is never shortened: its name stands on every page about the place."""
    if re.search(C["no_short"], name, re.I):
        return []
    words, out = re.findall(r"[\w&]+", re.sub(r"\([^)]*\)", " ", name)), re.findall(r"\(([A-ZÄÖÜÅÆØ]{3,})\)", name)
    for n in range(len(words) - 1, 0, -1):
        for i in range(len(words) - n + 1):
            w = words[i:i + n]
            plain_ = [x for x in w if x.lower() not in GENERIC and x.lower() not in C["around"] and not re.fullmatch(LEGAL, x.lower())]
            if plain_ and w[0][0].isupper() and len("".join(plain_)) >= 4 and key(" ".join(w)) not in taken:
                out.append(" ".join(w))
    for s in out:
        m = re.search(rf"(?<!\w){re.escape(s)}(?!\w)", fact, re.I)
        if m and m[0][0].isupper() and key(s) not in taken:
            return [m[0]]                                                              # as our words write it, 'Tarnhelm' for 'TARNHELM Group'
    return []


PARAGRAPH = re.compile(r"<(?:p|li|h2|h3)\b[^>]*>(.*?)</(?:p|li|h2|h3)>", re.S | re.I)
BANNER = re.compile(r"\bcookies?\b|\bkakor\b|outdated browser|(?:enable|activate|aktivieren Sie) JavaScript|\bcmp_\w+", re.I)          # a page says this about itself. It is no text about the company
DATE = re.compile(r"""(?:property|name|itemprop)=["'](?:article:published_time|datePublished|date|dc\.date)["'][^>]*content=["'](\d{4}-\d\d-\d\d)|"datePublished"\s*:\s*"(\d{4}-\d\d-\d\d)""", re.I)


def story(web, link: str, title: str, most: int = 0, whole: bool = False) -> tuple[str, str, str, str]:
    """-> (state and why as in look, the text of the page, its date). Only whole paragraphs, menus and buttons are short. whole: everything, because numbers often stand in small boxes."""
    try:
        if not web.allowed(link):
            return "said no", "Its rules (robots.txt) say no", "", ""
        data, r = web.get(link)
    except Refused as e:
        return "said no", str(e)[:120], "", ""
    except requests.HTTPError as e:
        code = getattr(e.response, "status_code", 0)
        return "gone" if code in (404, 410) else "no answer", f"Answered {code}", "", ""
    except Exception as e:
        return "no answer", type(e).__name__, "", ""
    if "html" not in (r.headers.get("Content-Type") or "text/html").lower():
        return "no answer", "Not a page that we can read", "", ""
    t = data.decode(r.encoding or "utf8", "replace")
    parts, day = list(dict.fromkeys(p for p in map(plain, PARAGRAPH.findall(t)) if len(p) >= 60 and not (len(p) < 900 and BANNER.search(p)))), DATE.search(t)
    if whole:
        parts = [x for x in [plain(re.sub(r"<(nav|header|footer|script|style)\b.*?</\1>|<[^>]+>", " ", t, flags=re.S | re.I))] if len(x) >= 60]
    return "read" if parts else "no answer", "" if parts else "No text on the page", " ".join(parts)[:most or C["story"]], (day[1] or day[2]) if day else ""


def thin(db, today: dt.date, limit: int) -> list[dict]:
    """New signals of the engine that hold little more than a headline. Google News links lead through its own page, so they are left out. So are articles about many companies: their text is mostly about the others."""
    rows = [dict(r) for r in db.execute("""select s.id, s.title, s.link, s.published, s.signal from signals s left join texts c on c.signal_id = s.id where s.source_id is not null and length(coalesce(s.body, '')) < ? and s.link like 'http%'
      and s.link not like '%news.google.com%' and s.link not like '%ted.europa.eu%' and not exists (select 1 from sources q where q.id = s.source_id and q.reader = 'roundup') and (c.signal_id is null or (c.state = 'no answer' and c.tries < 3 and c.at < datetime('now', '-10080 minutes'))) order by s.id desc limit ?""", (C["thin"], limit * 4))]
    sites, out = collections.Counter(), []
    for r in rows:
        host = up.urlparse(r["link"]).netloc.lower().removeprefix("www.")
        sites[host] += 1
        if sites[host] <= C["per_site"] and len(out) < limit:
            out.append(r)
    return out


def described(page: str) -> str:
    """What a page says about itself outside its text: the description, the name of the site, and the data for search engines. Job pages often name the company only there."""
    metas = [m for m in re.findall(r"<meta\b[^>]*>", page, re.I) if re.search(r"""(?:name|property)\s*=\s*["'](?:description|author|og:(?:site_name|title|description))["']""", m, re.I)]
    said = [x[1] for m in metas for x in re.findall(r"""content\s*=\s*(["'])(.*?)\1""", m, re.I | re.S)]
    data = re.findall(r"""<script[^>]*application/ld\+json[^>]*>(.*?)</script>""", page, re.I | re.S)
    return plain(" . ".join(said + [x for d in data for x in re.findall(r'"(?:name|legalName|headline|description)"\s*:\s*"((?:[^"\\]|\\.)*)"', d)]))


def holds(text: str, fact: str) -> str:
    """The words of the fact that stand on the page, when there are enough of them. Else ''. A fact in another language is not found, and then the company keeps waiting."""
    want = list(dict.fromkeys(w for w in re.findall(r"[a-z0-9]{5,}", bare(fact)) if w not in C["common_words"]))
    have = set(re.findall(r"[a-z0-9]{5,}", bare(text)))
    found = [w for w in want if w in have]
    return ", ".join(found) if len(found) >= C["fact_words"] and len(found) >= len(want) * C["fact_share"] else ""


def look(web, link: str, names: list[str], site: str = "", fact: str = "") -> tuple[str, str, str]:
    """-> (named | not named | gone | said no | no answer, why, the words on the page)"""
    host = up.urlparse(link).hostname or ""
    if "." not in host or re.fullmatch(r"[\d.]+", host):
        return "no answer", "Not a web address", ""
    try:
        if not web.allowed(link):
            return "said no", "Its rules (robots.txt) say no", ""
        data, r = web.get(link)
    except Refused as e:
        return "said no", str(e)[:120], ""
    except requests.HTTPError as e:
        code = getattr(e.response, "status_code", 0)
        return ("gone", f"Answered {code}", "") if code in (404, 410) else ("no answer", f"Answered {code}", "")
    except Exception as e:
        return "no answer", type(e).__name__, ""
    kind = (r.headers.get("Content-Type") or "text/html").lower()
    if not any(k in kind for k in ("html", "text", "xml", "json")):
        return "no answer", "Not a page that we can read: " + kind[:40], ""
    page = data.decode(r.encoding or "utf8", "replace")
    text = plain(page)
    about = described(page)
    for part, where in ((text, ""), (about, "Named in the description of the page")):
        for n in names:
            for p in spelled(n):
                m = p.search(part)
                if m:
                    return "named", where, sentence(part, [m.start()])[:400]
    there = domain(getattr(r, "url", "") or link)                                      # where we ended up, because an old address often leads to somebody else's page
    if site and (there == site or there.endswith("." + site)):
        words = holds(f"{text} {about}", fact)
        if words:
            return "named", "On the company's own website, and the fact is there", f"Words of the fact on the page: {words}"[:400]
    return "not named", LOOKED, ""


BY_PERSON = ("Two companies in the headline", inbox.WAIT)                                # this check cannot clear these. The second is for inbox.confirm
TWO = "Two companies in the headline"                                                  # how agents/matcher.py says it. Which of the two it is about, no link can tell


def sure_of(web, link: str, name: str, site: str, found: list | None = None) -> tuple[str, str, str]:
    """The strict check for a company found in a headline: its full name on the page, and a link to its own website or the page itself is there.
    A new company came out of this very page. When nobody knows its website yet, a link there that carries its name tells it, and goes into 'found'. None for a company that we knew before."""
    pages = []
    class Keep:
        allowed = staticmethod(web.allowed)
        @staticmethod
        def get(url):
            data, r = web.get(url)
            pages.append((data.decode(r.encoding or "utf8", "replace"), getattr(r, "url", "") or url))
            return data, r
    state, why, words = look(Keep, link, [name])
    if state != "named" or why:                                                        # only the text counts here, not what the page says about itself
        return (state, why, words) if state != "named" else ("not named", "The name stands only in the description of the page", "")
    page, there = pages[-1]
    links = re.findall(r"""<a\b[^>]*?href\s*=\s*["'](https?://[^"']+)""", page, re.I)
    if not site and found is None:                                                       # we knew this company before, so a page that leads to some company with this name proves nothing
        return "not named", NO_SITE[0], ""
    if not site:
        own = next((d for d in map(domain, [there, *links]) if d and like(name, d)), "")
        if not own:
            return "not named", NO_SITE[1], ""
        found.append(own)
        site = own
    ours = lambda url: (d := domain(url)) == site or d.endswith("." + site)
    if ours(there) or any(map(ours, links)):
        return "named", "The full name and a link to the company's own website", words
    return "not named", "The name is there, but no link to the company's own website", ""


def waiting(db) -> set[int]:
    """Signals whose company waits only for somebody to open the link, or for that first."""
    out = set()
    for r in db.execute("select line from outreach where state = 'One step missing'"):
        x = json.loads(r[0])
        if x["state_why"].startswith(WAITS) and str(x["signal_id"]).isdigit():
            out.add(int(x["signal_id"]))
    return out


def stuck(db) -> dict:
    """What the Checker saw for the companies that still wait for their link. Only counts."""
    ids, seen = waiting(db), {r[0]: r[1] for r in db.execute("select signal_id, state from checks")}
    rows = {r["id"]: r for r in db.execute("select id, link, how, source_id from signals")}
    def say(i):
        r = rows.get(i)
        what = seen.get(i) or ("no link" if not r or not first_link(r["link"]) else "two companies in the headline" if (r["how"] or "").startswith(TWO) else "not opened yet")
        return what + (", found in a headline" if r and r["source_id"] is not None and what != "two companies in the headline" else "")
    return dict(collections.Counter(map(say, ids)).most_common())


def todo(db, today: dt.date, limit: int) -> list[dict]:
    """Companies that wait for their link first, then the strongest and newest. Only a few per site in one run. A page that did not answer gets three tries, a week apart, or a day when a company waits for it. A site that said no is not asked again. When the first link proved nothing and a second source told the same, that one is opened too, once."""
    first, spare = waiting(db), {}
    for r in db.execute("select p.signal_id, p.link from proofs p left join proof_checks k on k.signal_id = p.signal_id and k.link = p.link where k.signal_id is null and p.link like 'http%' and p.link not like '%news.google.com%' order by p.link desc"):
        spare[r["signal_id"]] = r["link"]
    rows = [dict(r) for r in db.execute("select s.id, s.signal, s.title, s.link, s.published, a.name, a.aliases, a.website, a.origin, s.account_id, s.source_id, s.how, d.text, c.state, c.note, c.tries, c.at < datetime('now', '-1440 minutes') as day, c.at < datetime('now', '-10080 minutes') as week from signals s join accounts a on a.id = s.account_id left join checks c on c.signal_id = s.id left join signal_details d on d.signal_id = s.id "
                                       "where (s.source_id is null or s.sure in ('likely', 'check')) and s.link like '%http%' and (c.signal_id is null or (c.state = 'no answer' and c.tries < 3 and c.at < datetime('now', '-1440 minutes')) or (c.state = 'not named' and (c.note = '' or c.note = ? or c.note = ? and coalesce(a.website, '') <> '')) or (c.state <> 'named' and s.id in (select signal_id from proofs)))", NO_SITE)]
    again = lambda r: r["state"] == "not named" and (r["note"] in BEFORE or r["note"] in NO_SITE and bool(r["website"]) or r["note"] == NO_SITE[0] and r["origin"] == "found by the Searcher")          # the website came later: now the page can prove it
    for r in rows:                                                                     # the first link was opened already: now the page of the second source has its turn
        r["second"] = r["state"] is not None and spare.get(r["id"], "")
    rows = [r for r in rows if r["second"] or r["state"] is None or (r["state"] == "no answer" and r["tries"] < 3 and r["day"]) or again(r)]
    rows = [r for r in rows if r["source_id"] is None or (r["id"] in first and not (r["how"] or "").startswith(BY_PERSON))]        # a headline is opened only when a company waits for it
    rows = [r for r in rows if r["state"] is None or r["id"] in first or (r["state"] == "no answer" and r["week"])]
    rows.sort(key=lambda r: (r["id"] not in first, -score.points({"short": r["signal"], "date": r["published"]}, today)["points"], r["id"]))
    sites, out = collections.Counter(), []
    for r in rows:
        r["link"] = r["second"] or first_link(r["link"])
        host = up.urlparse(r["link"]).netloc.lower().removeprefix("www.")
        if sites[host] < C["per_site"]:
            sites[host] += 1
            out.append(r)
        if len(out) >= limit:
            break
    return out


def run(db, limit=None, web=None, today=None, workers=12) -> dict:
    limit = limits.most(C["per_run"]) if limit is None else limit
    if limit < 1:
        return {"checker": "off"}
    web, n, rows = web or Web(), collections.Counter(), todo(db, today or dt.date.today(), limit)
    short = thin(db, today or dt.date.today(), limits.most(C["stories"]))
    if not rows and not short:
        return {"checker": "nothing left to check"}
    everyone = [(r[0], names(r[1])) for r in db.execute("select id, name from accounts")] if any(r["source_id"] is None for r in rows) else []
    for r in rows:
        r["short"] = shorter(r["name"], f"{r['title']} {r['text'] or ''}", {k for i, ks in everyone if i != r["account_id"] for k in ks}) if r["source_id"] is None else []
    run_id = store.start(db, "checker")
    with cf.ThreadPoolExecutor(workers) as ex:
        jobs = {ex.submit(sure_of, web, r["link"], r["name"], domain(r["website"] or ""), r.setdefault("found", []) if r["origin"] == "found by the Searcher" else None) if r["source_id"] is not None else ex.submit(look, web, r["link"], [r["name"], *json.loads(r["aliases"] or "[]"), *r["short"]], domain(r["website"] or ""), r["text"] or r["title"]): r for r in rows}
        for f in cf.as_completed(jobs):
            state, why, words = f.result()
            if state == "named" and jobs[f].get("found") and not jobs[f]["website"]:
                facts.save(db, jobs[f]["account_id"], {"website": (jobs[f]["found"][0], "The page that names the company leads there", jobs[f]["link"])})
                n["websites found"] += 1
            with db:
                if jobs[f]["second"]:
                    n["second source opened"] += 1
                    db.execute("insert into proof_checks(signal_id, link, state) values (?,?,?) on conflict (signal_id, link) do update set state = excluded.state, at = current_timestamp", (jobs[f]["id"], jobs[f]["link"], state))
                    if state != "named":                                               # what the first link said stays, and so does the day of it
                        continue
                    why = "A second source proves it"
                db.execute("insert into checks(signal_id, state, note, words) values (?,?,?,?) on conflict (signal_id) do update set state = excluded.state, note = excluded.note, words = excluded.words, at = current_timestamp, tries = checks.tries + 1", (jobs[f]["id"], state, why, words))
            n["links opened"] += 1
            n[state] += 1
        jobs = {ex.submit(story, web, r["link"], r["title"]): r for r in short}
        for f in cf.as_completed(jobs):
            (state, why, text, day), r = f.result(), jobs[f]
            late = day and day > (today or dt.date.today()).isoformat()
            with db:
                db.execute("insert into texts(signal_id, state, note) values (?,?,?) on conflict (signal_id) do update set state = excluded.state, note = excluded.note, at = current_timestamp, tries = texts.tries + 1", (r["id"], state, why))
                if text:
                    db.execute("update signals set body = ? where id = ? and length(coalesce(body, '')) < ?", (text, r["id"], C["thin"]))
                if day and not late:
                    db.execute("update signals set published = ? where id = ? and coalesce(published, '') = ''", (day, r["id"]))
            n["texts fetched"] += bool(text)
            n["pages without a text"] += not text
    store.finish(db, run_id, n)
    return dict(n)
