"""Reads an employer's own job site, whatever system is behind it. Most of them publish two things for search engines: a list of all pages (sitemap)
and the advert with its real date (schema.org JobPosting). We read only that. No job boards, and robots.txt always counts."""
import datetime as dt
import html
import json
import re
import urllib.parse as up

from .readers import LOOK, READERS, Refused, item, parse_feed, plain

PAGES, LISTS = 60, 12                                  # the most adverts and lists read on one visit to one company
CFG = LOOK["careers"]
JOB, DEEPER, NOT_DEEPER, APPLY, NO_ADVERT, NO_PATH, NOT_HERE, GENDER = (re.compile(CFG[k], re.I) for k in ("advert_path", "deeper", "not_deeper", "apply", "no_advert", "no_advert_path", "boards", "gender"))
RENTED = re.compile(rf"(?:^|\.)(?:{CFG['rented']})$", re.I)
FRAME = re.compile(r"<iframe\b[^>]*?\bsrc=[\"']([^\"']+)", re.I)
LINK = re.compile(r"<a\b[^>]*?href=[\"']([^\"'#]+)[^>]*>(.*?)</a>", re.S | re.I)
HEADS = [re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.S | re.I), re.compile(r'<meta[^>]*property="og:title"[^>]*content="([^"]+)"', re.I)]
TEXT = re.compile(r"<(?:p|li|h2|h3)\b[^>]*>(.*?)</(?:p|li|h2|h3)>", re.S | re.I)
LOCALE = re.compile(r"^[a-z]{2}(?:[-_][a-z]{2})?$", re.I)
# systems with an open feed, which the engine reads already -> (what the address looks like, reader, what the reader wants)
KNOWN = [(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)", "greenhouse", "{}"), (r"jobs\.ashbyhq\.com/([^/?#]+)", "ashby", "{}"), (r"jobs\.eu\.lever\.co/([\w-]+)", "lever", "eu:{}"), (r"jobs\.lever\.co/([\w-]+)", "lever", "{}"),
         (r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)", "smartrecruiters", "{}"), (r"([\w-]+)\.teamtailor\.com", "teamtailor", "https://{}.teamtailor.com"), (r"([\w-]+)\.jobs\.personio\.(?:de|com)", "personio", "https://{}.jobs.personio.de"), (r"([\w-]+)\.recruitee\.com", "recruitee", "https://{}.recruitee.com"), (r"apply\.workable\.com/([\w-]+)", "workable", "{}"),
         (r"([\w-]+)\.pinpointhq\.com", "pinpoint", "{}"), (r"([\w-]+)\.bamboohr\.com", "bamboohr", "{}"), (r"([\w-]+)\.dvinci-hr\.com", "dvinci", "{}"),
         (r"([\w.-]+\.oraclecloud\.(?:com|eu)(?::443)?/hcmUI/CandidateExperience/[\w-]+/sites/[\w-]+)", "oracle", "https://{}")]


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


def marked(page: str, url: str) -> list[dict]:
    """The older way to publish the same data, as marks inside the page. SAP SuccessFactors does it like this."""
    if "schema.org/JobPosting" not in page:
        return []

    def mark(name):
        m = re.search(rf'<meta[^>]*itemprop="{name}"[^>]*content="([^"]*)"', page) or re.search(rf'<(\w+)[^>]*itemprop="{name}"[^>]*>(.*?)</\1>', page, re.S)
        return html.unescape(m[m.lastindex]) if m else ""
    day = mark("datePosted")
    try:
        day = dt.datetime.strptime(re.sub(r" [A-Z]{3,4} (?=\d{4}$)", " ", day), "%a %b %d %H:%M:%S %Y").date().isoformat()
    except ValueError:
        pass                                                                              # another way to write a date: item() reads it or leaves it empty
    m = re.search(r'itemprop="description"[^>]*>(.*)', page, re.S)
    place = " ".join(mark(x) for x in ("addressLocality", "addressCountry")).strip() or plain(mark("jobLocation")) or mark("streetAddress")
    title = plain(mark("title"))
    return [item(same_advert(url), title, m[1][:20000] if m else "", url, day, mark("hiringOrganization"), place=place)] if title else []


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
                where = p.get("address") if isinstance(p, dict) else p
                for a in where if isinstance(where, list) else [where]:
                    if isinstance(a, dict):
                        land = a.get("addressCountry")
                        places += [str(v) for v in (a.get("addressLocality"), land.get("name") if isinstance(land, dict) else land) if v]
                    elif a:
                        places.append(str(a))
            form = x.get("employmentType") or ""
            short = re.search(r"CONTRACTOR|TEMPORARY", " ".join(form) if isinstance(form, list) else str(form), re.I)
            boss = x.get("hiringOrganization")
            out.append(item(same_advert(url), str(x.get("title") or "") + (" (contract)" if short else ""), str(x.get("description") or ""), url, x.get("datePosted"), (boss.get("name") or "") if isinstance(boss, dict) else str(boss or ""), place=" ".join(places)))
    return out or marked(page, url)


def plain_advert(page: str, url: str, wanted, label: str = "") -> list[dict]:
    """An advert on a page without data for search engines. It counts only when its headline is a job that we look for and the page asks people to apply. The date and the place are not known, so they stay empty.
    Some sites write 'Career opportunities' over every advert. Then its own address says which job it is, and where that is only a number the words on the link that led here (label)."""
    title = next((t for rx in HEADS if (m := rx.search(page)) and (t := plain(m[1]))), "")
    if not wanted(title) and NO_ADVERT.search(title or "jobs"):
        own = [x for x in re.split(r"[-_+.\s]+", up.unquote(up.urlparse(url).path.rstrip("/").rsplit("/", 1)[-1])) if x and not re.search(r"\d", x)]
        title = " ".join(own).capitalize() if len(own) > 1 else label if len(label) <= 80 else ""
    if NO_PATH.search(up.urlparse(url).path) or not 8 <= len(title) <= 120 or not wanted(title) or NO_ADVERT.search(title) or not APPLY.search(plain(page)):
        return []
    text = " ".join(p for p in map(plain, TEXT.findall(page)) if len(p) >= 30)
    return [item(same_advert(url), title, text, url)] if len(text) >= CFG["min_text"] else []


def company_of(url: str) -> str:
    """The name inside an address: https://www.northmoor.co.uk/careers -> northmoor"""
    parts = up.urlparse(url).netloc.lower().split(":")[0].split(".")[:-1]                     # without the country, or com
    while len(parts) > 1 and parts[-1] in ("co", "com", "org", "gov", "ac", "net"):
        parts.pop()
    return parts[-1] if parts else ""


def deeper(page: str, url: str) -> list[str]:
    """Most career pages only tell how nice it is to work there, and the list stands one click further. -> the pages that are most likely the list, the best first.
    Another website counts only when our name stands in its address, as in northmoor.peoplehr.net, so that we never read the jobs of another company."""
    ours, out, home = company_of(url), {}, up.urlparse(url).netloc.lower().removeprefix("www.")
    for h, label in [*LINK.findall(page), *((h, "") for h in FRAME.findall(page))]:
        try:
            u = up.urljoin(url, html.unescape(h).strip())
            p = up.urlparse(u)
        except ValueError:                                                                # an address that is none
            continue
        label = plain(label)
        if p.scheme not in ("http", "https") or same_advert(u) == same_advert(url) or NOT_HERE.search(p.netloc) or ours not in (p.netloc + p.path + "?" + p.query).lower() or len(ours) < 3 and not (p.netloc.lower() == home or p.netloc.lower().endswith("." + home)):
            continue
        own_site = bool(re.match(r"(?:jobs?|careers?|karriere|kariera|vacancies|stellen|rekry)\b", p.netloc, re.I)) and p.netloc != up.urlparse(url).netloc
        points = 2 * bool(DEEPER.search(p.path)) + 2 * bool(DEEPER.search(label) and len(label) <= 60) + 2 * own_site + (company_of(u) != ours)
        if points >= 2 and not NOT_DEEPER.search(p.path + " " + label):
            out[u] = max(points, out.get(u, 0))
    return sorted(out, key=lambda u: (-out[u], len(u)))[:CFG["deeper_pages"]]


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


def titled(url: str, label: str) -> bool:
    """Do the words on a link say that it is an advert, although its address does not? On a system that companies rent every job title counts, on the website itself only a title with (m/w/d) or the like."""
    p = up.urlparse(url)
    return 8 <= len(label) <= 150 and p.scheme in ("http", "https") and not NO_PATH.search(p.path) and not NOT_HERE.search(p.netloc) and (bool(RENTED.search(p.netloc.split(":")[0])) or bool(GENDER.search(label)))


def links(page: str, site: str, labels: dict | None = None, wanted=None) -> list[str]:
    """The adverts linked on the job page, for a site without a list. labels takes the words on each link: some addresses hold only a number. wanted: with it, links that only their words give away count too."""
    out = {}
    if labels is not None:
        for h, label in LINK.findall(page):
            try:
                u = up.urljoin(site, html.unescape(h).strip())
            except ValueError:                                                            # an address that is none
                continue
            label = plain(label)[:150]
            labels.setdefault(same_advert(u), label)
            if wanted and wanted(label) and titled(u, label):
                out.setdefault(same_advert(u), u)
    for h in re.findall(r"href=[\"']([^\"'#]+)", page):
        u = up.urljoin(site, html.unescape(h))
        if u.startswith("http") and JOB.search(up.urlparse(u).path) and same_advert(u) != same_advert(site) and not re.search(r"\.(?:css|js|ico|png|jpe?g|svg|rss|xml)(?:\?|$)|/wp-json/", u):
            out.setdefault(same_advert(u), u)
    return list(out.values())


def leads_to(page: str, site: str) -> str:
    """Many job pages only point at the real job system: a feed on the same site, or a system we know. -> its address, or ''"""
    at, server = re.search(r"/sites/(CX_\w+)", up.urlparse(site).path), re.search(r"https?://([\w.-]+\.oraclecloud\.(?:com|eu))", page)
    if at and server and "oraclecloud." not in site:                                       # Oracle Cloud under the own name of the company
        return f"https://{server[1]}/hcmUI/CandidateExperience/en/sites/{at[1]}"
    m = re.search(r"href=[\"']([^\"']*/jobs\.rss)[\"']", page)
    if m:
        return up.urljoin(site, m[1])
    for u in re.findall(r"https?://[\w.-]+\.(?:greenhouse\.io|ashbyhq\.com|lever\.co|teamtailor\.com|jobs\.personio\.(?:de|com)|recruitee\.com|workable\.com|smartrecruiters\.com|pinpointhq\.com|bamboohr\.com|dvinci-hr\.com|oraclecloud\.(?:com|eu)/hcmUI)[^\s\"'<>]*", page):
        k = known_system(html.unescape(u))
        if k and not re.search(r"(?:^|/|\.)(?:app|www|api|assets|static|cdn|support|help|embed|j)(?:$|\.|/)", k[1]) and "embed" not in k[1]:
            return u
    m = re.search(r"https?://[\w-]+\.wd\d+\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?[\w-]+", page)
    return m[0] if m else ""


def read(web, site: str, wanted, near, have: dict | None = None, most: int = PAGES, go_on: bool = True) -> tuple[list[dict], dict]:
    """The adverts of one company. When its career page shows none, the pages behind it are tried too. go_on: False on such a page, so that it ends there. See read_one."""
    got, how = read_one(web, site, wanted, near, have, most)
    if got or not go_on or known_system(site) or "myworkdayjobs.com" in site or not web.allowed(site):
        return got, how
    try:
        data, r = web.get(site)
    except Refused:
        raise
    except Exception:                                                                     # its list could be read, only the page is gone
        return got, how
    page = data.decode("utf8", "replace")
    other = leads_to(page, site)
    for u in [*([other] if other and not other.endswith(".rss") else []), *deeper(page, getattr(r, "url", "") or site)]:
        try:
            more, way = read(web, u, wanted, near, have, most, False)
        except Refused:                                                                   # this page says no, and we stop there. The career page itself was open
            continue
        except Exception:
            continue
        if more:
            return more, {**way, "way": f"one page further, {way['way']}"}
    return got, how


def read_one(web, site: str, wanted, near, have: dict | None = None, most: int = PAGES) -> tuple[list[dict], dict]:
    """-> (adverts that are open now, how it went). wanted(title) says which adverts are worth opening, near(text) puts our markets first.
    have: adverts from earlier visits by address. They are not opened again, so a second visit costs the site very little. most: how many adverts are opened on one visit, the next visit goes on from there."""
    have = have or {}
    known = known_system(site)
    if known:
        got = READERS[known[0]](web, {"address": known[1]})
        return got, {"way": known[0], "listed": len(got), "opened": 0}
    listed, way, labels = addresses(web, site), "list for search engines", {}
    first = next((x for x in up.urlparse(site).path.split("/") if x and not LOCALE.match(x)), "")
    ours = [u for u in listed if first and f"/{first.lower()}/" in u.lower()]                   # one server, many employers: only the ones under our name
    listed = ours if ours and not JOB.search(f"/{first}/") else listed
    if not any(wanted(words(u)) for u in listed) and "myworkdayjobs.com" not in site:
        if not web.allowed(site):
            raise Refused("robots.txt says no")
        text = web.get(site)[0].decode("utf8", "replace")
        other = leads_to(text, site)
        if other.endswith(".rss") and web.allowed(other):
            got = parse_feed(web.get(other)[0])
            return got, {"way": "feed", "listed": len(got), "opened": 0}
        if other and up.urlparse(other).netloc != up.urlparse(site).netloc:
            try:
                got, how = read_one(web, other, wanted, near, have, most)
                if got:
                    return got, how
            except Refused:
                raise
            except Exception:                                                             # the address is an old one, as after a change of the system. The links on the page still count
                pass
        more = links(text, site, labels, wanted)
        listed, way = (more, "links on the job page") if len(more) > len(listed) else (listed, way)
    good = sorted((u for u in listed if wanted(words(u)) or wanted(labels.get(same_advert(u), ""))), key=lambda u: not near(words(u)))
    out, opened, empty = [], 0, 0
    for u in good:
        k = same_advert(u)
        if k in have:
            out.append(have[k])
            continue
        if opened >= most or (empty >= 5 and not out) or not web.allowed(u):                # five pages without advert data: this site does not publish it
            continue
        opened += 1
        try:
            page = web.get(u)[0].decode("utf8", "replace")
            found = adverts(page, u) or plain_advert(page, u, wanted, labels.get(k, ""))
        except Refused:
            raise
        except Exception:
            found = []
        empty += not found
        out += found[:1]
    out = list({(i["title"], i["published"], i["place"]): i for i in reversed(out)}.values())[::-1]        # the same advert under a second address, such as one per language
    return out, {"way": way, "listed": len(listed), "wanted": len(good), "opened": opened, "without data": empty}
