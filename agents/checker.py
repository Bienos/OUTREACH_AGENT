"""Agent helper, the Checker. Opens the links of the signals that came from the sheet, a small share in every run, and writes down whether the page still opens and names the company.
What it saw goes into the table 'checks'. It uses no AI.
Signals that the engine found with only a headline get the text of their page too, so that a person and the Writer have something to read. A page that says its own date fills in a missing date.
Nothing that is already there is replaced."""
import collections
import concurrent.futures as cf
import datetime as dt
import json
import re
import urllib.parse as up

import requests

from engine import score
from engine.text import LEGAL, first_link

from . import store
from .readers import Refused, Web, plain
from .searcher import CFG, sentence

C = CFG["checker"]


def spelled(name: str) -> list[re.Pattern]:
    """The ways a page may write the company: with or without 'plc', and the name in brackets. One word alone has to be written as a name, so that 'tide' is not 'Tide'."""
    out = []
    for n in [re.sub(r"\([^)]*\)", " ", name)] + re.findall(r"\(([^)]{4,})\)", name):
        words = re.findall(r"\w+", n)
        while len(words) > 1 and re.fullmatch(LEGAL, words[-1].lower()):
            words.pop()
        if words and len("".join(words)) > 1:
            one = len(words) == 1
            say = "(?:" + "|".join(dict.fromkeys(re.escape(w) for w in (words[0], words[0].upper()))) + ")" if one else r"\W{1,3}".join(map(re.escape, words))
            out.append(re.compile(rf"(?<!\w){say}(?!\w)", 0 if one else re.I))
    return out


PARAGRAPH = re.compile(r"<(?:p|li|h2|h3)\b[^>]*>(.*?)</(?:p|li|h2|h3)>", re.S | re.I)
DATE = re.compile(r"""(?:property|name|itemprop)=["'](?:article:published_time|datePublished|date|dc\.date)["'][^>]*content=["'](\d{4}-\d\d-\d\d)|"datePublished"\s*:\s*"(\d{4}-\d\d-\d\d)""", re.I)


def story(web, link: str, title: str) -> tuple[str, str, str, str]:
    """-> (state and why as in look, the text of the page, its date). Only whole paragraphs, menus and buttons are short."""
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
    parts, day = list(dict.fromkeys(p for p in map(plain, PARAGRAPH.findall(t)) if len(p) >= 60)), DATE.search(t)
    return "read" if parts else "no answer", "" if parts else "No text on the page", " ".join(parts)[:C["story"]], (day[1] or day[2]) if day else ""


def thin(db, today: dt.date, limit: int) -> list[dict]:
    """New signals of the engine that hold little more than a headline. Google News links lead through its own page, so they are left out."""
    rows = [dict(r) for r in db.execute("""select s.id, s.title, s.link, s.published, s.signal from signals s left join checks c on c.signal_id = s.id where s.source_id is not null and length(coalesce(s.body, '')) < ? and s.link like 'http%'
      and s.link not like '%news.google.com%' and s.link not like '%ted.europa.eu%' and (c.signal_id is null or (c.state = 'no answer' and c.tries < 3 and c.at < datetime('now', '-10080 minutes'))) order by s.id desc limit ?""", (C["thin"], limit * 4))]
    sites, out = collections.Counter(), []
    for r in rows:
        host = up.urlparse(r["link"]).netloc.lower().removeprefix("www.")
        sites[host] += 1
        if sites[host] <= C["per_site"] and len(out) < limit:
            out.append(r)
    return out


def look(web, link: str, names: list[str]) -> tuple[str, str, str]:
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
    text = plain(data.decode(r.encoding or "utf8", "replace"))
    for n in names:
        for p in spelled(n):
            m = p.search(text)
            if m:
                return "named", "", sentence(text, [m.start()])[:400]
    return "not named", "", ""


def todo(db, today: dt.date, limit: int) -> list[dict]:
    """The strongest and newest first. Only a few per site in one run. A page that did not answer gets three tries, a week apart."""
    rows = [dict(r) for r in db.execute("select s.id, s.signal, s.link, s.published, a.name, a.aliases from signals s join accounts a on a.id = s.account_id left join checks c on c.signal_id = s.id "
                                       "where s.source_id is null and s.link like '%http%' and (c.signal_id is null or (c.state = 'no answer' and c.tries < 3 and c.at < datetime('now', '-10080 minutes')))")]
    rows.sort(key=lambda r: (-score.points({"short": r["signal"], "date": r["published"]}, today)["points"], r["id"]))
    sites, out = collections.Counter(), []
    for r in rows:
        r["link"] = first_link(r["link"])
        host = up.urlparse(r["link"]).netloc.lower().removeprefix("www.")
        if sites[host] < C["per_site"]:
            sites[host] += 1
            out.append(r)
        if len(out) >= limit:
            break
    return out


def run(db, limit=None, web=None, today=None, workers=12) -> dict:
    limit = C["per_run"] if limit is None else limit
    if limit < 1:
        return {"checker": "off"}
    web, n, rows = web or Web(), collections.Counter(), todo(db, today or dt.date.today(), limit)
    short = thin(db, today or dt.date.today(), C["stories"])
    if not rows and not short:
        return {"checker": "nothing left to check"}
    run_id = store.start(db, "checker")
    with cf.ThreadPoolExecutor(workers) as ex:
        jobs = {ex.submit(look, web, r["link"], [r["name"], *json.loads(r["aliases"] or "[]")]): r for r in rows}
        for f in cf.as_completed(jobs):
            state, why, words = f.result()
            with db:
                db.execute("insert into checks(signal_id, state, note, words) values (?,?,?,?) on conflict (signal_id) do update set state = excluded.state, note = excluded.note, words = excluded.words, at = current_timestamp, tries = checks.tries + 1", (jobs[f]["id"], state, why, words))
            n["links opened"] += 1
            n[state] += 1
        jobs = {ex.submit(story, web, r["link"], r["title"]): r for r in short}
        for f in cf.as_completed(jobs):
            (state, why, text, day), r = f.result(), jobs[f]
            late = day and day > (today or dt.date.today()).isoformat()
            with db:
                db.execute("insert into checks(signal_id, state, note) values (?,?,?) on conflict (signal_id) do update set state = excluded.state, note = excluded.note, at = current_timestamp, tries = checks.tries + 1", (r["id"], state, why))
                if text:
                    db.execute("update signals set body = ? where id = ? and length(coalesce(body, '')) < ?", (text, r["id"], C["thin"]))
                if day and not late:
                    db.execute("update signals set published = ? where id = ? and coalesce(published, '') = ''", (day, r["id"]))
            n["texts fetched"] += bool(text)
            n["pages without a text"] += not text
    store.finish(db, run_id, n)
    return dict(n)
