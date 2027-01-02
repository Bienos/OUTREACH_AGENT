"""News pages that a script builds, so that the page itself holds no links. Most of these sites still publish a list of their pages for search engines (sitemap).
We take the newest articles from it and open a few of them, because only the article says its real title and its real date: the date in the list is often the day somebody changed the site."""
import datetime as dt
import html
import re
import urllib.parse as up

from . import careers
from .readers import Refused, date, item, letters, plain

PARAGRAPH = re.compile(r"<(?:p|li|h2|h3)\b[^>]*>(.*?)</(?:p|li|h2|h3)>", re.S | re.I)
LD_DATE = re.compile(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2})')
META_DATE = re.compile(r'<meta[^>]*(?:article:published_time|datePublished|publish(?:ed)?[-_]?date|["\']date["\']|dc\.date)[^>]*content="([^"]{8,40})"', re.I)
TIME = re.compile(r'<time\b[^>]*datetime="(20\d\d-\d\d-\d\d)', re.I)
IN_ADDRESS = re.compile(r"(?<!\d)(20\d\d)[/-](\d\d?)(?:[/-](\d\d?))?(?!\d)")
YEAR = re.compile(r"(?<!\d)(20\d\d)(?!\d)")
TITLE = [re.compile(r'<meta[^>]*property="og:title"[^>]*content="([^"]+)"', re.I), re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.S | re.I), re.compile(r"<title\b[^>]*>(.*?)</title>", re.S | re.I)]


def day_in(url: str) -> str:
    """'/news/2026/12/18/we-grow' -> '2026-12-18', and without the day the first of the month. '' when the address holds no date."""
    m = IN_ADDRESS.search(up.urlparse(url).path)
    try:
        return dt.date(int(m[1]), int(m[2]), int(m[3] or 1)).isoformat() if m else ""
    except ValueError:
        return ""


def listed(web, site: str, cfg: dict, ready: dict | None = None) -> list[tuple[str, str]]:
    """-> [(address of an article, the day in the list)], from a few files at most, those about news first. ready takes the articles whose title and day stand in the list itself, as news sites write them for Google News."""
    news, no = re.compile(cfg["words"], re.I), re.compile(cfg["not"], re.I)
    todo, done, out = careers.lists(web, site)[:cfg["files"]], set(), {}
    while todo and len(done) < cfg["files"]:
        x = todo.pop(0)
        if x in done or not web.allowed(x):
            continue
        done.add(x)
        try:
            text = web.get(x)[0].decode("utf8", "replace")
        except Refused:
            raise
        except Exception:                                                                  # a list that is not there
            continue
        if "<sitemapindex" in text[:3000].lower():
            inside = [html.unescape(u) for u in re.findall(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", text)]
            todo = sorted(inside, key=lambda u: not news.search(u))[:cfg["files"]] + todo
            continue
        for block in re.findall(r"<url>.*?</url>", text, re.S):
            u, d = re.search(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", block), re.search(r"<lastmod>\s*(\d{4}-\d{2}-\d{2})", block)
            u = html.unescape(u[1]) if u else ""
            path = up.urlparse(u).path
            told, day = re.search(r"<news:title>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</news:title>", block, re.S), re.search(r"<news:publication_date>\s*(\d{4}-\d{2}-\d{2})", block)
            if ready is not None and u and told and day:
                ready[u] = item(u, told[1], "", u, day[1])
                continue
            if u and news.search(path) and not no.search(path) and len(re.findall(r"\w+", path.rstrip("/").rsplit("/", 1)[-1])) >= cfg["title_words"]:
                out.setdefault(u, d[1] if d else "")
    return list(out.items())


def fresh(rows: list[tuple[str, str]], today: dt.date, cfg: dict) -> list[str]:
    """The articles that may be new, the newest first. An old year in the address says more than the day in the list. When nearly everything is new in the list, somebody only built the site again, and then only a date in the address counts."""
    since, out = (today - dt.timedelta(days=cfg["days"])).isoformat(), []
    for u, d in rows:
        own, years = day_in(u), YEAR.findall(up.urlparse(u).path)
        if own:
            if own >= since[:8] + "01" and own <= today.isoformat():
                out.append((own, True, u))
        elif d >= since and not (years and max(years) < since[:4]):
            out.append((d, False, u))
    if sum(not sure for _, sure, _ in out) > cfg["most_fresh"]:
        out = [x for x in out if x[1]]
    return [u for *_, u in sorted(out, reverse=True)]


def article(page: str, url: str) -> dict:
    """One article. Without a date of its own it gets no title, so that nothing old is taken for news, and it is not opened again."""
    own = day_in(url)
    day = (LD_DATE.search(page) or [0, ""])[1] or date((META_DATE.search(page) or [0, ""])[1]) or (TIME.search(page) or [0, ""])[1] or (own if own and IN_ADDRESS.search(up.urlparse(url).path)[3] else "")
    title = next((t for rx in TITLE if (m := rx.search(page)) and (t := plain(m[1]))), "")
    text = " ".join(p for p in map(plain, PARAGRAPH.findall(page)) if len(p) >= 60)[:3000]
    return item(url, title if day else "", text or "-", url, day)


def read(web, site: str, have: dict, today: dt.date, cfg: dict) -> list[dict]:
    """-> the newest articles. have: those that were opened before, by address. Only a few new ones are opened on one visit, the next visit goes on."""
    told, left = {}, cfg["open"]
    rows = listed(web, site, cfg, told)
    since = (today - dt.timedelta(days=cfg["days"])).isoformat()
    out = sorted((i for i in told.values() if since <= i["published"] <= today.isoformat()), key=lambda i: i["published"], reverse=True)[:cfg["most_told"]]
    for u in fresh(rows, today, cfg):
        if u in have:
            out.append(have[u])
        elif left and web.allowed(u):
            left -= 1
            try:
                data, r = web.get(u)
                out.append(article(letters(data, r), u))
            except Refused:
                if not out:
                    raise
                break                                                                      # the site had enough, what we have stays
            except Exception:                                                              # one article that is gone may not cost the others
                continue
    return out
