"""Reads an employer's own job site, whatever system is behind it. Most of them publish two things for search engines: a list of all pages (sitemap)
and the advert with its real date (schema.org JobPosting). We read only that. No job boards, and robots.txt always counts."""
import html
import json
import re
import urllib.parse as up

from .readers import READERS, Refused, item

PAGES, LISTS = 60, 12                                  # the most adverts and lists read on one visit to one company
JOB = re.compile(r"/(?:jobs?|vacanc(?:y|ies)|careers?|positions?|openings?|stellen\w*|karriere|ledige\w*|stillinger?|jobb?|rekry|tyopaikat|oferty|job-?details?|requisitions?)(?:[-/]|$)", re.I)
LOCALE = re.compile(r"^[a-z]{2}(?:[-_][a-z]{2})?$", re.I)
# systems with an open feed, which the engine reads already -> (what the address looks like, reader, what the reader wants)
KNOWN = [(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)", "greenhouse", "{}"), (r"jobs\.ashbyhq\.com/([^/?#]+)", "ashby", "{}"), (r"jobs\.eu\.lever\.co/([\w-]+)", "lever", "eu:{}"), (r"jobs\.lever\.co/([\w-]+)", "lever", "{}"),
         (r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)", "smartrecruiters", "{}"), (r"([\w-]+)\.teamtailor\.com", "teamtailor", "https://{}.teamtailor.com"), (r"([\w-]+)\.jobs\.personio\.(?:de|com)", "personio", "https://{}.jobs.personio.de"), (r"([\w-]+)\.recruitee\.com", "recruitee", "https://{}.recruitee.com"), (r"apply\.workable\.com/([\w-]+)", "workable", "{}")]


def known_system(url: str) -> tuple[str, str] | None:
    for look, reader, say in KNOWN:
        m = re.search(look, url, re.I)
        if m:
            return reader, say.format(up.unquote(m[1]))
    return None


def words(url: str) -> str:
    """The readable part of an address: '/job/london/senior-java-developer/49841' -> 'job london senior java developer 49841'"""
    return re.sub(r"[-_/+.]+", " ", up.unquote(up.urlparse(url).path)).strip()


def same_advert(url: str) -> str:
    """One advert often has an address per language. Without the language they are the same."""
    p = up.urlparse(url)
    return p.netloc.lower() + "/" + "/".join(x for x in p.path.split("/") if x and not LOCALE.match(x)).lower()


def adverts(page: str, url: str) -> list[dict]:
    """The JobPosting data inside a page -> items. Nothing is guessed: without a date the date stays empty."""
    out = []
    for block in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            data = json.loads(block.strip(), strict=False)
        except ValueError:
            continue
        todo = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for x in todo:
            kind = x.get("@type") if isinstance(x, dict) else None
            if "JobPosting" not in (kind if isinstance(kind, list) else [kind]):
                continue
            places = []
            for p in x["jobLocation"] if isinstance(x.get("jobLocation"), list) else [x.get("jobLocation")]:
                a = p.get("address") if isinstance(p, dict) else p
                if isinstance(a, dict):
                    land = a.get("addressCountry")
                    places += [str(v) for v in (a.get("addressLocality"), land.get("name") if isinstance(land, dict) else land) if v]
                elif a:
                    places.append(str(a))
            form = x.get("employmentType") or ""
            short = re.search(r"CONTRACTOR|TEMPORARY", " ".join(form) if isinstance(form, list) else str(form), re.I)
            boss = x.get("hiringOrganization")
            out.append(item(same_advert(url), str(x.get("title") or "") + (" (contract)" if short else ""), str(x.get("description") or ""), url, x.get("datePosted"), (boss.get("name") or "") if isinstance(boss, dict) else str(boss or ""), place=" ".join(places)))
    return out


def lists(web, site: str) -> list[str]:
    """Where the site says its lists are. A site with many job sites on one server names one list per employer: take ours."""
    base, path = "/".join(site.split("/")[:3]), up.urlparse(site).path.strip("/")
    try:
        text = web.get(base + "/robots.txt")[0].decode("utf8", "replace")
    except Refused:
        raise
    except Exception:
        text = ""
    found = [up.urljoin(base, x) for x in re.findall(r"(?im)^\s*sitemap:\s*(\S+)", text)]
    if "myworkdayjobs.com" in base:
        name = next((x for x in path.split("/") if x and not LOCALE.match(x)), "")
        return [x for x in found if name and f"/{name.lower()}/" in x.lower()]
    return found or [base + "/sitemap.xml"]


def addresses(web, site: str) -> list[str]:
    """Every page in the lists of the site that looks like an advert."""
    todo, done, out = lists(web, site), set(), {}
    while todo and len(done) < LISTS:
        x = todo.pop(0)
        if x in done or not web.allowed(x):
            continue
        done.add(x)
        try:
            text = web.get(x)[0].decode("utf8", "replace")
        except Refused:
            raise
        except Exception:
            continue
        locs = [html.unescape(u) for u in re.findall(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", text)]
        if "<sitemapindex" in text[:3000].lower():
            todo = sorted(locs, key=lambda u: not re.search(r"job|career|vacanc|stelle|position", u, re.I)) + todo
            continue
        for u in locs:
            if JOB.search(up.urlparse(u).path):
                out.setdefault(same_advert(u), u)
    return list(out.values())


def links(web, site: str) -> list[str]:
    """For a site without a list: the adverts linked on its job page."""
    if not web.allowed(site):
        raise Refused("robots.txt says no")
    data, r = web.get(site)
    here, out = getattr(r, "url", None) or site, {}
    for h in re.findall(r"href=[\"']([^\"'#]+)", data.decode("utf8", "replace")):
        u = up.urljoin(here, html.unescape(h))
        if u.startswith("http") and JOB.search(up.urlparse(u).path) and same_advert(u) != same_advert(here):
            out.setdefault(same_advert(u), u)
    return list(out.values())


def read(web, site: str, wanted, near, have: dict | None = None) -> tuple[list[dict], dict]:
    """-> (adverts that are open now, how it went). wanted(title) says which adverts are worth opening, near(text) puts our markets first.
    have: adverts from earlier visits by address. They are not opened again, so a second visit costs the site very little."""
    have = have or {}
    known = known_system(site)
    if known:
        got = READERS[known[0]](web, {"address": known[1]})
        return got, {"way": known[0], "listed": len(got), "opened": 0}
    listed, way = addresses(web, site), "list for search engines"
    if not listed:
        listed, way = links(web, site), "links on the job page"
        other = next((k for k in map(known_system, listed) if k), None)
        if other:
            got = READERS[other[0]](web, {"address": other[1]})
            return got, {"way": other[0], "listed": len(got), "opened": 0}
    good = sorted((u for u in listed if wanted(words(u))), key=lambda u: not near(words(u)))
    out, opened, empty = [], 0, 0
    for u in good:
        k = same_advert(u)
        if k in have:
            out.append(have[k])
            continue
        if opened >= PAGES or (empty >= 5 and not out) or not web.allowed(u):                # five pages without advert data: this site does not publish it
            continue
        opened += 1
        try:
            found = adverts(web.get(u)[0].decode("utf8", "replace"), u)
        except Refused:
            raise
        except Exception:
            found = []
        empty += not found
        out += found[:1]
    return out, {"way": way, "listed": len(listed), "wanted": len(good), "opened": opened, "without data": empty}
