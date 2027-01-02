"""How to read each kind of source. Every reader returns the same thing: a list of items
{item, title, body, link, published (YYYY-MM-DD or ''), company, country}. Public feeds and pages only."""
import datetime as dt
import html
import io
import json
import pathlib
import re
import threading
import time
import urllib.parse as up
import urllib.robotparser as robots
import zipfile
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET

import requests

AGENT = "codest-signal-engine/0.1"
PER_SECOND = {"boards-api.greenhouse.io": 4, "api.ashbyhq.com": 4, "api.smartrecruiters.com": 3, "api.lever.co": 3, "api.eu.lever.co": 3, "apply.workable.com": 0.3, "news.google.com": 1, "jobsearch.api.jobtechdev.se": 2, "myworkdayjobs.com": 0.1, "europa.eu": 0.1}
SHARED = ("myworkdayjobs.com",)                        # many employers on one server: together they get one slow line
BIGGEST = 60_000_000
LOOK = json.loads((pathlib.Path(__file__).parent.parent / "config" / "look_for.json").read_text())


def one_line(host: str) -> str:
    return next((x for x in SHARED if host.endswith("." + x)), host)


class Refused(Exception):
    """The site said no or asked us to slow down. We stop there and never look for a way around it.
    no_file: it was a store of files that says so about a robots.txt it does not have. That is still a no, but agents/logos.py may tell the two apart.
    code: the number of the answer, 0 when nobody was asked (robots.txt, or too many noes before).
    asked: False when this address was never asked, because other addresses on the same site got too many noes in this run. That says nothing about this source."""
    no_file, code, asked = False, 0, True


def not_asked(why: str) -> Refused:
    no = Refused(why)
    no.asked = False
    return no


NO_FILE = re.compile(rb"\s*(?:<\?xml[^>]*>\s*)?<Error>\s*<Code>(?:AccessDenied|MissingKey|NoSuchKey)</Code>")        # what the stores of Amazon answer, with 403, for a file that is not there


class Web:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = AGENT
        self.s.mount("https://", requests.adapters.HTTPAdapter(pool_connections=80, pool_maxsize=80))
        self.lock, self.next, self.no, self.rules, self.unwritten = threading.Lock(), {}, {}, {}, set()

    def _wait(self, host):
        host = one_line(host)
        with self.lock:
            if self.no.get(host, 0) >= 4:
                raise not_asked(f"{host} asked us to slow down")
            t = max(self.next.get(host, 0), time.time())
            self.next[host] = t + 1 / PER_SECOND.get(host, 1)
        time.sleep(max(0, t - time.time()))

    def get(self, url, **kw):
        host = up.urlparse(url).netloc
        self._wait(host)
        r = self.s.request(kw.pop("method", "GET"), url, timeout=20, stream=True, **kw)
        if r.status_code in (401, 403, 429):
            if r.status_code == 403 and url.endswith("/robots.txt") and NO_FILE.match(next(r.iter_content(2000), b"")):
                no = Refused("has no robots.txt that we can read")
                no.no_file = True
                raise no
            with self.lock:
                self.no[one_line(host)] = self.no.get(one_line(host), 0) + 1
            no = Refused(f"answered {r.status_code}")
            no.code = r.status_code
            raise no
        r.raise_for_status()
        data = b""
        for part in r.iter_content(65536):
            data += part
            if len(data) > BIGGEST:
                break
        return data, r

    def allowed(self, url) -> bool:
        base = "/".join(url.split("/")[:3])
        if base not in self.rules:
            p = robots.RobotFileParser()
            try:
                data, _ = self.get(base + "/robots.txt")
                t = data.decode("utf8", "replace")
                p.parse([] if "<html" in t[:300].lower() else t.splitlines())
            except Refused as e:
                if not e.asked:                                                             # nobody saw the rules, so this is no answer to remember
                    return False
                p.disallow_all = True
                if e.no_file:
                    self.unwritten.add(base)
            except Exception:
                p.parse([])
            self.rules[base] = p
        return self.rules[base].can_fetch(AGENT, url)

    def heard(self, url) -> bool:
        """Did we see the rules of this site, or could we not even ask for them?"""
        return "/".join(url.split("/")[:3]) in self.rules

    def no_rules(self, url) -> bool:
        """True when this is a store of files without a robots.txt, so that nobody wrote a no. Only for the logos, see config/logos.json."""
        return not self.allowed(url) and "/".join(url.split("/")[:3]) in self.unwritten


def follow_rules(web, url: str) -> None:
    """robots.txt first, for every address that is not the open interface of a service. Only what Pat allowed by name is read without it (read_anyway in config/look_for.json)."""
    if url.startswith(tuple(LOOK["read_anyway"])):
        return
    if not web.allowed(url):
        raise Refused("robots.txt says no") if getattr(web, "heard", lambda u: True)(url) else not_asked(f"{up.urlparse(url).netloc} asked us to slow down")


UNSEEN = re.compile("[\u00ad\u200b-\u200d\u2060\ufeff]")                                  # signs inside a word that nobody sees, such as the place for a hyphen: 'Bereichs|vorstand'. No rule would know the word


def plain(s: str) -> str:
    s = UNSEEN.sub("", html.unescape(html.unescape(s or "")))
    return re.sub(r"\s+", " ", re.sub(r"<(?:script|style).*?</(?:script|style)>|<[^>]+>", " ", s, flags=re.S | re.I)).strip()


def letters(data: bytes, r=None) -> str:
    """The text of a page with the right letters. Many servers don't say that they send UTF-8, and then 'für' would become 'fÃ¼r' and no rule and no name would be found."""
    try:
        return data.decode("utf8")
    except UnicodeDecodeError:
        said = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", data[:3000], re.I)
        for name in (said[1].decode("ascii", "replace") if said else "", getattr(r, "encoding", None) or "", "utf8"):
            try:
                if name:
                    return data.decode(name, "replace")
            except LookupError:                                                               # a name that nobody knows
                continue


def date(s) -> str:
    if not s:
        return ""
    if isinstance(s, (int, float)):
        return dt.datetime.fromtimestamp(s / 1000 if s > 1e11 else s, dt.timezone.utc).date().isoformat()
    m = re.search(r"\d{4}-\d{2}-\d{2}", str(s))
    if m:
        return m[0]
    try:
        return parsedate_to_datetime(str(s).strip()).date().isoformat()
    except Exception:
        return ""


def item(key, title, body="", link="", published="", company="", country="", place=""):
    return dict(item=str(key)[:400], title=plain(title)[:400], body=plain(body)[:6000], link=link, published=date(published), company=company, country=country, place=plain(place))


def parse_feed(data: bytes) -> list[dict]:
    t = data.decode("utf8", "replace") if b"encoding=\"iso" not in data[:200].lower() else data.decode("latin1")
    t = re.sub(r"<!DOCTYPE[^>\[]*(?:\[.*?\])?[^>]*>", "", t, count=1, flags=re.S)          # no entities from outside
    out = []
    for block in re.findall(r"<(?:item|entry)[\s>].*?</(?:item|entry)>", t, re.S):
        def tag(*names):
            for n in names:
                m = re.search(rf"<{n}(?:\s[^>]*)?>(.*?)</{n}>", block, re.S)
                if m:
                    return re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", m[1], flags=re.S).strip()
            return ""
        link = plain(tag("link")) or (re.search(r"<link[^>]+href=[\"']([^\"']+)", block) or [None, ""])[1]
        link = html.unescape(link)
        place = " ".join(re.findall(r"<tt:(?:city|country)>([^<]*)<", block))
        out.append(item(plain(tag("guid", "id")) or link or tag("title"), tag("title"), tag("description", "summary", "content:encoded", "content"), link, plain(tag("pubDate", "published", "updated", "dc:date")), place=place))
    return out


def rss(web, s):
    follow_rules(web, s["address"])
    data, _ = web.get(s["address"])
    out = parse_feed(data)
    if "news.google.com" in s["address"]:                                                       # the title ends with the paper's name, the summary repeats the title
        for x in out:
            x["title"], x["body"] = x["title"].rsplit(" - ", 1)[0], ""
    return out


MONTHS = [(re.compile(rf"(?:{words})$", re.I), n) for n, words in enumerate(LOOK["months"], 1)]
MONTH = "(" + "|".join(f"(?:{words})" for words in LOOK["months"]) + ")"
DAYS = [(re.compile(rf"(?<![\d.])(\d{{1,2}})(?:st|nd|rd|th|er|\.|º)?\s*(?:of |de |di |den )?{MONTH}\.?,?\s+(?:de )?(20\d\d)(?!\d)", re.I), "dmy"), (re.compile(rf"(?<!\w){MONTH}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(20\d\d)(?!\d)", re.I), "mdy"),
        (re.compile(r"(?<![\d./-])(20\d\d)-(\d\d)-(\d\d)(?!\d)"), "ymd"), (re.compile(r"(?<![\d./])(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d\d)(?!\.?\d)"), "dmy"), (re.compile(r"(?<![\d./])(\d{1,2})/(\d{1,2})/(20\d\d)(?!\d)"), "slash")]


def day_in_words(text: str) -> tuple[str, str]:
    """A day that a person wrote -> (the day, the text without it): 'News 22 December 2026 We grow' -> ('2026-12-22', 'News We grow'). 4/5/2026 is May in London and April in Boston, so nobody knows and it stays open."""
    for rx, order in DAYS:
        for m in rx.finditer(text):
            a, b, c = m[1], m[2], m[3]
            if order == "slash":
                order_ = "dmy" if int(a) > 12 or a == b else "mdy" if int(b) > 12 else ""
                if not order_:
                    continue
            else:
                order_ = order
            d, month, y = {"dmy": (a, b, c), "mdy": (b, a, c), "ymd": (c, b, a)}[order_]
            month = int(month) if month.isdigit() else next(n for rx_, n in MONTHS if rx_.match(month))
            try:
                day = dt.date(int(y), month, int(d)).isoformat()
            except ValueError:                                                                # no such day
                continue
            return day, re.sub(r"\s+", " ", text[:m.start()] + " " + text[m.end():]).strip(" |·•–—-,:")
    return "", text


CARD = re.compile(r"<(article|li|tr)\b[^>]*>(.{0,8000}?)</\1>", re.S | re.I)                 # a box that is never closed may not cost minutes
A = re.compile(r"<a\s[^>]*?href=[\"']([^\"'#]+)[^>]*>(.*?)</a>", re.S | re.I)
HEADING = re.compile(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", re.S | re.I)
STAMP = re.compile(r"<time\b[^>]*datetime=[\"'](20\d\d-\d\d-\d\d)", re.I)


def page(web, s):
    """A news page without a feed. We take the links. When the page shows the day of an article, on the link or in the same box, we keep it, and the article counts at once.
    Without a day the first visit is the starting point, and later visits show what is new."""
    follow_rules(web, s["address"])
    data, r = web.get(s["address"])
    t = letters(data, r)
    host, out, had, days = up.urlparse(r.url).netloc.replace("www.", ""), [], set(), {}
    at = lambda href: up.urljoin(r.url, html.unescape(href)).split("?")[0]
    for _, box in CARD.findall(t):                                                             # a box with one article and one day
        inside, found = {h for h, _ in A.findall(box)}, set(STAMP.findall(box))
        if not found:
            day, rest = day_in_words(plain(box))
            found = {d for d in (day, day_in_words(rest)[0]) if d}
        if len(found) == 1 and inside:
            try:
                there = {at(h) for h in inside}
            except ValueError:
                continue
            if len(there) == 1:
                days.setdefault(there.pop(), found.pop())
    for href, text in A.findall(t):
        try:
            u = at(href)
        except ValueError:                                                                     # an address that is none
            continue
        whole, head = plain(text), HEADING.search(text)
        day, title = day_in_words(whole)
        if head and len(plain(head[1])) >= 15:
            title = day_in_words(plain(head[1]))[1]
        day = (STAMP.search(text) or [0, ""])[1] or day or days.get(u, "")
        if 28 <= len(title) <= 260 and up.urlparse(u).netloc.replace("www.", "").endswith(host) and u not in had and u.rstrip("/") != r.url.rstrip("/"):
            had.add(u)
            out.append(item(u, title, whole if head and len(whole) > len(title) + 20 else "", u, day))
    return out


def greenhouse(web, s):
    data, _ = web.get(f"https://boards-api.greenhouse.io/v1/boards/{s['address']}/jobs?content=true")
    return [item(j["id"], j["title"], j.get("content", ""), j["absolute_url"], j.get("first_published") or j.get("updated_at"), place=(j.get("location") or {}).get("name", "")) for j in json.loads(data)["jobs"]]


def ashby(web, s):
    data, _ = web.get(f"https://api.ashbyhq.com/posting-api/job-board/{s['address']}")
    return [item(j["id"], j["title"] + (" (contract)" if j.get("employmentType") in ("Contract", "Temporary") else ""), j.get("descriptionPlain", ""), j["jobUrl"], j.get("publishedAt"), place=" ".join([j.get("location") or "", ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or ""] + [x.get("location", "") for x in j.get("secondaryLocations") or []])) for j in json.loads(data)["jobs"] if j.get("isListed", True)]


def lever(web, s):
    eu, _, name = s["address"].rpartition(":")
    data, _ = web.get(f"https://api.{'eu.' if eu else ''}lever.co/v0/postings/{name}?mode=json")
    return [item(j["id"], j["text"] + (f" ({j['categories'].get('commitment')})" if j.get("categories", {}).get("commitment") else ""), j.get("descriptionPlain", "") + " " + " ".join(x["content"] for x in j.get("lists", [])), j["hostedUrl"], j.get("createdAt"), place=f"{(j.get('categories') or {}).get('location', '')} {j.get('country') or ''}") for j in json.loads(data)]


def smartrecruiters(web, s):
    """A list without texts, 100 adverts on a page. The texts of the jobs that matter are opened in agents/searcher.py."""
    out = []
    for n in range(LOOK["employers"]["list_pages"]):
        data, _ = web.get(f"https://api.smartrecruiters.com/v1/companies/{s['address']}/postings?limit=100&offset={n * 100}")
        d = json.loads(data)
        out += [item(j["id"], j["name"], "", f"https://jobs.smartrecruiters.com/{s['address']}/{j['id']}", j.get("releasedDate"), place=f"{(j.get('location') or {}).get('city', '')} {str((j.get('location') or {}).get('country', '')).upper()}") for j in d["content"]]
        if len(d["content"]) < 100 or len(out) >= (d.get("totalFound") or 0):
            break
    return out


def advert_text(web, company: str, advert: str) -> str:
    """What one advert at SmartRecruiters says about the work. What the company says about itself stands in every advert and is left out."""
    data, _ = web.get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{advert}")
    parts = (json.loads(data).get("jobAd") or {}).get("sections") or {}
    return plain(" ".join((parts.get(k) or {}).get("text") or "" for k in ("jobDescription", "qualifications", "additionalInformation")))[:6000]


ORACLE = re.compile(r"(https://[^/]+)/hcmUI/CandidateExperience/[\w-]+/sites/([\w-]+)")


def oracle(web, s):
    """The open list of a career site on Oracle Cloud, the newest first. Its texts are opened in agents/searcher.py. robots.txt counts here: some employers say no."""
    host, site = ORACLE.match(s["address"]).groups()
    out, most = [], LOOK["employers"]["list_pages"]
    for n in range(most):
        url = f"{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList&finder=findReqs;siteNumber={site},limit=100,offset={n * 100},sortBy=POSTING_DATES_DESC"
        follow_rules(web, url)
        d = json.loads(web.get(url)[0])["items"][0]
        rows = d.get("requisitionList") or []
        out += [item(j["Id"], j["Title"], "", f"{s['address'].rstrip('/')}/job/{j['Id']}", j.get("PostedDate"), place=j.get("PrimaryLocation") or "") for j in rows]
        if not rows or len(out) >= (d.get("TotalJobsCount") or 0):
            break
    return out


def oracle_text(web, address: str, advert: str) -> str:
    """What one advert on Oracle Cloud says about the work"""
    host, site = ORACLE.match(address).groups()
    url = f"{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder=ById;Id=%22{advert}%22,siteNumber={site}"
    follow_rules(web, url)
    d = (json.loads(web.get(url)[0]).get("items") or [{}])[0]
    return plain(" ".join(d.get(k) or "" for k in ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")))[:6000]


def teamtailor(web, s):
    data, _ = web.get(s["address"].rstrip("/") + "/jobs.rss")
    return parse_feed(data)


def personio(web, s):
    data, _ = web.get(s["address"].rstrip("/") + "/xml")
    root = ET.fromstring(re.sub(rb"<!DOCTYPE.*?>", b"", data, flags=re.S))
    return [item(j.findtext("id"), (j.findtext("name") or "") + (" (befristet)" if j.findtext("employmentType") in ("temporary", "freelance") else ""), " ".join(x.text or "" for x in j.iter("value")), f"{s['address'].rstrip('/')}/job/{j.findtext('id')}", j.findtext("createdAt"), place=j.findtext("office") or "") for j in root.iter("position")]


def recruitee(web, s):
    data, _ = web.get(s["address"].rstrip("/") + "/api/offers/")
    return [item(j["id"], j["title"], (j.get("description") or "") + " " + (j.get("requirements") or ""), j["careers_url"], j.get("published_at"), place=f"{j.get('city') or ''} {j.get('country') or ''}") for j in json.loads(data)["offers"]]


def workable(web, s):
    data, _ = web.get(f"https://apply.workable.com/api/v1/widget/accounts/{s['address']}?details=true")
    return [item(j["shortcode"], j["title"], j.get("description", ""), j["url"], j.get("published_on"), place=f"{j.get('city') or ''} {j.get('country') or ''}") for j in json.loads(data)["jobs"]]


def pinpoint(web, s):
    """The open list of a career site at Pinpoint. It does not say since when an advert stands there."""
    url = f"https://{s['address']}.pinpointhq.com/postings.json"
    follow_rules(web, url)
    parts = ("description", "key_responsibilities", "skills_knowledge_expertise")
    return [item(j["id"], j["title"] + (" (contract)" if re.search(r"contract|temporary|fixed", j.get("employment_type") or "", re.I) else ""), " ".join(j.get(k) or "" for k in parts), j["url"], place=(j.get("location") or {}).get("name") or "") for j in json.loads(web.get(url)[0])["data"]]


def bamboohr(web, s):
    """A list without texts and dates. Both stand in the advert, which is opened in agents/searcher.py."""
    url = f"https://{s['address']}.bamboohr.com/careers/list"
    follow_rules(web, url)
    where = lambda j: " ".join(str(v) for k in ("location", "atsLocation") for v in ((j.get(k) or {}).get(x) for x in ("city", "country", "addressCountry")) if v)
    return [item(j["id"], j["jobOpeningName"] + (" (contract)" if re.search(r"contract|temporary|fixed", j.get("employmentStatusLabel") or "", re.I) else ""), "", f"https://{s['address']}.bamboohr.com/careers/{j['id']}", place=where(j)) for j in json.loads(web.get(url)[0])["result"]]


def bamboohr_text(web, company: str, advert: str) -> tuple[str, str]:
    """-> (what one advert says, the day it was put there)"""
    url = f"https://{company}.bamboohr.com/careers/{advert}/detail"
    follow_rules(web, url)
    j = json.loads(web.get(url)[0])["result"]["jobOpening"]
    return plain(j.get("description") or "")[:6000], date(j.get("datePosted"))


def dvinci(web, s):
    """The open list of a career site at d.vinci"""
    url = f"https://{s['address']}.dvinci-hr.com/jobPublication/list.json"
    follow_rules(web, url)
    parts = ("introduction", "tasks", "profile")
    where = lambda j: " ".join(str(v) for x in (j.get("jobOpening") or {}).get("locations") or [] for v in (x.get("name"), (x.get("address") or {}).get("city") if isinstance(x.get("address"), dict) else "", x.get("city")) if v)
    return [item(j["id"], j["position"], " ".join(j.get(k) or "" for k in parts), j.get("jobPublicationURL") or "", j.get("startDate") or (j.get("jobOpening") or {}).get("createdDate"), place=where(j)) for j in json.loads(web.get(url)[0])]


def jobtech(web, s):
    """All public job adverts in Sweden. The address is the words to search for, or field: and the number of a line of work. That brings every advert in it that is open today, the newest first."""
    if s["address"].startswith("field:"):
        out, before = {}, ""
        for _ in range(LOOK["employers"]["parts"]):                                              # the feed answers up to number 2,100, so the older ones are asked for by their day
            full = len(out)
            for n in range(LOOK["employers"]["open_pages"]):
                data, _r = web.get("https://jobsearch.api.jobtechdev.se/search?" + up.urlencode({"occupation-field": s["address"][6:], **({"published-before": before} if before else {}), "limit": 100, "offset": n * 100, "sort": "pubdate-desc"}))
                hits = json.loads(data)["hits"]
                for j in hits:
                    boss, how = j.get("employer") or {}, j.get("application_details") or {}
                    out[str(j["id"])] = {**item(j["id"], j["headline"], (j.get("description") or {}).get("text") or "", j.get("webpage_url") or "", j.get("publication_date"), boss.get("name") or "", "Sweden", "Sweden"), "site": boss.get("url") or "",
                                         "sites": [x for x in (how.get("url"), how.get("email"), *((p or {}).get("email") for p in j.get("application_contacts") or [])) if x]}
                if len(hits) < 100:
                    return list(out.values())
            before = str(hits[-1].get("publication_date") or "")[:19]
            if not before or len(out) == full:
                break
        return list(out.values())
    since = (dt.datetime.now() - dt.timedelta(days=10)).strftime("%Y-%m-%dT00:00:00")
    data, _ = web.get("https://jobsearch.api.jobtechdev.se/search?" + up.urlencode({"q": s["address"], "published-after": since, "limit": 100}))
    return [item(j["id"], j["headline"], (j.get("description") or {}).get("text", ""), j.get("webpage_url", ""), j.get("publication_date"), (j.get("employer") or {}).get("name", ""), "Sweden") for j in json.loads(data)["hits"]]


def full_name(name: str, text: str) -> str:
    """Some adverts on a board carry only the short name of the company in its job system: 'Janestreet'. The advert itself writes it right: 'Jane Street'. '' when it does not name the company, because then nobody knows who it is."""
    if re.search(r"\W", name.strip()):
        return name.strip()
    m = re.search(r"(?<!\w)" + r"[ .&-]?".join(map(re.escape, name.strip())) + r"(?!\w)", text, re.I) if len(name.strip()) > 2 else None
    return m[0] if m else ""


def arbeitnow(web, s):
    """A free board with adverts of many employers, most of them in Germany. The newest first, some pages on one visit. When it asks us to slow down we stop, and what came before counts."""
    out = {}
    for n in range(1, LOOK["employers"]["board_pages"] + 1):
        try:
            rows = json.loads(web.get(f"{s['address']}?page={n}")[0])["data"]
        except Refused:
            if not out:
                raise
            break
        for j in rows:
            text = plain(j.get("description") or "")
            if boss := full_name(j.get("company_name") or "", text):
                out[j["slug"]] = item(j["slug"], j["title"], text, j.get("url") or "", j.get("created_at"), boss, place=j.get("location") or "")
        if not rows:
            break
    return list(out.values())


BOARDS = LOOK["boards"]
LAND = BOARDS["lands"]                                                                         # two letters -> the country


def eures(web, s):
    """EURES, the job portal of the EU: the adverts of the public job offices, with employer and full text. Re-use is allowed when the source is named, and robots.txt asks for ten seconds between two questions (PER_SECOND).
    The address says the country, and #words that only adverts with a word of a need are asked for, where a country has too many to read them all."""
    land, url, cut, c = re.search(r"loc=(\w\w)", s["address"])[1], "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search", re.compile(BOARDS["eures"]["cut"], re.I), BOARDS["eures"]
    asks = c["words"][land] if s["address"].endswith("#words") else [""]
    follow_rules(web, url)
    out = {}
    for words in asks:
        for n in range(1, (c["word_pages"] if words else c["pages"]) + 1):
            body = {"resultsPerPage": 50, "page": n, "sortSearch": "MOST_RECENT", "keywords": [{"keyword": words, "specificSearchCode": "EVERYWHERE"}] if words else [], "occupationUris": [f"http://data.europa.eu/esco/isco/{x}" for x in c["jobs"]], "locationCodes": [land], "sessionId": "1", "requestLanguage": "en", "publicationPeriod": None, "minNumberPost": None,
                    **{k: [] for k in ("skillUris", "requiredExperienceCodes", "positionScheduleCodes", "sectorCodes", "educationAndQualificationLevelCodes", "positionOfferingCodes", "euresFlagCodes", "otherBenefitsCodes", "requiredLanguages")}}
            try:
                d = json.loads(web.get(url, method="POST", json=body)[0])
            except Refused:
                if not out:
                    raise
                return list(out.values())
            for j in d["jvs"]:
                boss, lands = j.get("employer") or {}, [LAND[x.lower()] for x in j.get("locationMap") or {} if x.lower() in LAND]
                if (name := cut.sub("", plain(boss.get("name") or "")).strip(" ,-")) and lands:
                    out[j["id"]] = {**item(j["id"], j["title"], j.get("description") or "", f"https://europa.eu/eures/portal/jv-se/jv-details/{j['id']}?lang=en", j.get("creationDate"), name, LAND[land], ", ".join(lands)), "site": boss.get("website") or "", "tech": True}
            if n * 50 >= (d.get("numberRecords") or 0) or not d["jvs"]:
                break
    return list(out.values())


def smartsearch(web, s):
    """The newest adverts of all employers that use SmartRecruiters, one question for each job title. The list has no texts."""
    out = {}
    for words in BOARDS["smartsearch"]["titles"]:
        url = f"{s['address']}?limit=100&keyword={up.quote(chr(34) + words + chr(34))}"
        follow_rules(web, url)
        try:
            rows = json.loads(web.get(url)[0])["content"]
        except Refused:
            if not out:
                raise
            break
        for j in rows:
            boss, at = j.get("company") or {}, j.get("location") or {}
            if (land := LAND.get((at.get("country") or "").lower())) and boss.get("name"):
                out[j["id"]] = item(j["id"], j["name"], "", j.get("applyUrl") or "", j.get("releasedDate"), boss["name"], land, f"{at.get('city') or ''}, {land}")
    return list(out.values())


def workable_jobs(web, s):
    """Adverts of all employers that use Workable, from the first page for each country and job title. robots.txt allows /search/ without a question mark. Each advert has the employer, its website and the whole text."""
    out = {}
    for land, titles in BOARDS["workable_jobs"]["ask"].items():
        for title in titles:
            url = f"{s['address'].rstrip('/')}/{land}/{title}-jobs"
            follow_rules(web, url)
            try:
                page_ = web.get(url)[0].decode("utf8", "replace")
            except Refused:
                if not out:
                    raise
                return list(out.values())
            at = page_.find('"jobs":[')
            try:
                rows = json.JSONDecoder().raw_decode(page_[at + 7:])[0] if at >= 0 else []
            except ValueError:                                                                 # the page is built in another way now
                rows = []
            for j in rows:
                boss, where = j.get("company") or {}, j.get("location") or {}
                if boss.get("title") and where.get("countryName") in LAND.values():
                    text = " ".join(j.get(k) or "" for k in ("description", "requirementsSection"))
                    out[j["id"]] = {**item(j["id"], j["title"] + (" (contract)" if re.search(r"contract|temporary", j.get("employmentType") or "", re.I) else ""), text, j.get("url") or "", j.get("created"), boss["title"], where["countryName"], f"{where.get('city') or ''}, {where['countryName']}"), "site": boss.get("website") or ""}
    if not out:
        raise ValueError("no adverts on any page")
    return list(out.values())


COUNTRY = {"DEU": "Germany", "AUT": "Austria", "CHE": "Switzerland", "SWE": "Sweden", "DNK": "Denmark", "NOR": "Norway", "FIN": "Finland", "POL": "Poland", "LIE": "Liechtenstein", "ISL": "Iceland"}
TED = {**COUNTRY, "FRA": "France", "NLD": "Netherlands", "BEL": "Belgium", "LUX": "Luxembourg", "IRL": "Ireland", "ITA": "Italy", "ESP": "Spain", "PRT": "Portugal", "CZE": "Czechia", "SVK": "Slovakia", "HUN": "Hungary", "ROU": "Romania", "BGR": "Bulgaria", "GRC": "Greece", "HRV": "Croatia", "SVN": "Slovenia", "EST": "Estonia", "LVA": "Latvia", "LTU": "Lithuania", "CYP": "Cyprus", "MLT": "Malta"}


def _one(v, langs=("eng",)):
    if isinstance(v, dict):
        v = next((v[k] for k in langs if k in v), next(iter(v.values()), ""))
    return v[0] if isinstance(v, list) and v else v or ""


PUBLIC_BUYER = "Buyer: public body."
WEBSITE = "Buyer website: "
PLATFORM = re.compile(LOOK["tenders"]["platforms"], re.I)


def _tender_body(end: str = "", value=None, money: str = "", public: bool = False, site: str = "", what=()) -> str:
    """What a notice says, in one text that is the same for every source: the closing date, the value, who buys and what they want."""
    value = f"{float(value):,.0f} {money}".strip() if re.fullmatch(r"\d+(\.\d+)?", str(value or "")) and float(value) > 1 else ""
    site = re.sub(r"^(?:https?://)+", "https://", site.strip()) if re.match(r"https?://", site.strip()) else f"https://{site.strip()}" if re.fullmatch(r"(?:[\w-]+\.)+[a-z]{2,}/?", site.strip(), re.I) else ""
    return " ".join(x for x in (f"Closing date: {end}." if end else "", f"Value: {value}." if value else "", PUBLIC_BUYER if public else "", f"{WEBSITE}{site} ." if re.fullmatch(r"https?://\S+", site) and not PLATFORM.search(up.urlparse(site).netloc) else "", *dict.fromkeys(x for x in map(plain, what) if x)) if x)


def _tender(key, title, body, link, day, buyer, country, plan: bool) -> dict:
    """plan: they say that they want to buy, or ask what there is. The purchase itself comes later under the same number, and then it is new again."""
    return {**item(f"{key}|plan" if plan else key, title, body, link, day, buyer, country), "plan": plan}


def is_it(*codes) -> bool:
    """72: IT services, 48: software. The numbers that all of Europe uses for purchases (CPV)."""
    return any(re.match(r"(?:72|48)\d{6}", str(c or "")) for c in codes)


LANGS = ("eng", "deu", "swe", "dan", "nor", "nob", "fin", "pol", "fra")


def _tender_text(n: dict, end: str) -> str:
    """One notice of the EU -> its text. pub-undert and its kind are companies that a state or town owns, so they are not called a public body."""
    public = str(_one(n.get("buyer-legal-type"))) in ("cga", "ra", "la", "body-pl", "body-pl-cga", "body-pl-la", "body-pl-ra")
    return _tender_body(end, _one(n.get("estimated-value-proc")), _one(n.get("estimated-value-cur-proc")), public, str(_one(n.get("buyer-internet-address"))), [str(_one(n.get(k), LANGS)) for k in ("description-proc", "description-lot")])


def ted(web, s):
    """EU tenders. The address is the country code, and behind a colon the number of the work when not everything counts: FRA:72 is IT services without software packages."""
    land, _, code = s["address"].partition(":")
    since = (dt.date.today() - dt.timedelta(days=LOOK["tenders"]["days"])).strftime("%Y%m%d")
    q = f"classification-cpv IN ({code.ljust(8, '0') if code else '72000000 48000000'}) AND buyer-country = {land} AND publication-date >= {since} AND notice-type IN (cn-standard cn-social pin-only pin-cfc-standard) SORT BY publication-date DESC"
    fields, out = ["publication-number", "notice-title", "buyer-name", "deadline-receipt-tender-date-lot", "publication-date", "notice-type", "description-proc", "description-lot", "estimated-value-proc", "estimated-value-cur-proc", "buyer-legal-type", "buyer-internet-address"], []
    for n in range(1, LOOK["tenders"]["pages"] + 1):
        data, _r = web.get("https://api.ted.europa.eu/v3/notices/search", method="POST", json={"query": q, "fields": fields, "limit": 100, "page": n})
        found = json.loads(data)["notices"]
        for x in found:
            body = _tender_text(x, date(_one(x.get("deadline-receipt-tender-date-lot"))))
            out.append({**item(x["publication-number"], _one(x.get("notice-title")), body, f"https://ted.europa.eu/en/notice/-/detail/{x['publication-number']}", x.get("publication-date"), str(_one(x.get("buyer-name"), LANGS)), TED[land]), "plan": str(x.get("notice-type", "")).startswith("pin")})
        if len(found) < 100:
            break
    return out


OPEN_NOTICE = {"planning", "planningUpdate", "tender", "tenderUpdate", "tenderAmendment"}


def _ocds(r: dict, link: str, country: str) -> dict | None:
    """One notice in the form that many countries share (Open Contracting). None when it is no open purchase of IT."""
    tags, t = set(r.get("tag") or []), r.get("tender") or {}
    if not OPEN_NOTICE & tags:
        return None
    codes = [(t.get("classification") or {}).get("id")] + [c.get("id") for i in t.get("items") or [] for c in [*(i.get("additionalClassifications") or []), i.get("classification") or {}]]
    if not is_it(*codes):
        return None
    buyer, worth, end = r.get("buyer") or {}, t.get("value") or {}, date((t.get("tenderPeriod") or {}).get("endDate"))
    firm = next((p for p in r.get("parties") or [] if "buyer" in (p.get("roles") or [])), buyer)
    site = (firm.get("details") or {}).get("url") or (firm.get("contactPoint") or {}).get("url") or ""
    return _tender(r.get("ocid") or r["id"], t.get("title", ""), _tender_body(end, worth.get("amount"), worth.get("currency") or "", r.get("public", False), site, what=[t.get("description") or ""]), link, r.get("date"), buyer.get("name") or firm.get("name") or "", country, bool({"planning", "planningUpdate"} & tags))


def _releases(web, url: str, link, country: str) -> list[dict]:
    """Every page of an Open Contracting list. A notice that was changed stands there more than once: the newest counts."""
    out = {}
    for _ in range(40):
        data, _r = web.get(url)
        d = json.loads(data)
        for r in d.get("releases", []):
            x = _ocds(r, link(r), country)
            if x and (x["item"] not in out or x["published"] >= out[x["item"]]["published"]):
                out[x["item"]] = x
        url = (d.get("links") or {}).get("next")
        if not url:
            break
    return list(out.values())


def find_a_tender(web, s):
    """UK tenders, new since the last days."""
    return _releases(web, "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages?" + up.urlencode({"updatedFrom": (dt.datetime.now() - dt.timedelta(days=4)).strftime("%Y-%m-%dT00:00:00"), "limit": 100}), lambda r: f"https://www.find-tender.service.gov.uk/Notice/{r['id']}", "United Kingdom")


def contracts_finder(web, s):
    """The smaller purchases in England, below the value from which Find a Tender has to be used."""
    url = "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search?" + up.urlencode({"publishedFrom": (dt.datetime.now() - dt.timedelta(days=LOOK["tenders"]["days"])).strftime("%Y-%m-%dT00:00:00"), "stages": "tender,planning", "limit": 100}, safe=",")
    follow_rules(web, url)
    return _releases(web, url, lambda r: f"https://www.contractsfinder.service.gov.uk/Notice/{r['id'][:36]}", "United Kingdom")


def _unpack(data: bytes) -> dict[str, bytes]:
    """A packed file -> {name without its ending: what is in it}"""
    pack = zipfile.ZipFile(io.BytesIO(data))
    if sum(x.file_size for x in pack.infolist()) > BIGGEST * 4:
        raise ValueError("the packed file is too big")
    return {n.rsplit(".", 1)[0]: pack.read(n) for n in pack.namelist()}


LAST_DAY = [re.compile(rb"<cac:" + tag + rb">.*?<cbc:EndDate>(\d{4}-\d\d-\d\d)", re.S) for tag in (b"ParticipationRequestReceptionPeriod", b"TenderSubmissionDeadlinePeriod")]          # who wants to take part has to say so first


def vergabe(web, s):
    """Tenders in Germany, also those below the value for the EU. The federal notice service gives one packed file for each day that is over. The closing dates stand only in its second form, with the same file names."""
    out = {}
    for n in range(LOOK["tenders"]["daily_days"], 0, -1):
        url = f"https://oeffentlichevergabe.de/api/notice-exports?pubDay={dt.date.today() - dt.timedelta(days=n)}&format="
        follow_rules(web, url)
        try:
            notices, dates = _unpack(web.get(url + "ocds.zip")[0]), _unpack(web.get(url + "eforms.zip")[0])
        except requests.HTTPError as e:
            if getattr(e.response, "status_code", 0) in (400, 404):                              # a day without a file
                continue
            raise
        for name, text in notices.items():
            d, end = json.loads(text), next((m[1].decode() for rx in LAST_DAY if (m := rx.search(dates.get(name, b"")))), "")
            for r in d.get("releases", [d]):
                if end and r.get("tender"):
                    r["tender"].setdefault("tenderPeriod", {"endDate": end})
                r["public"] = bool(re.search(rb'listName="buyer-legal-type">(?!pub-undert|org-sub|def-cont)[a-z]', dates.get(name, b"")))          # not a company that a state or town owns, and not a private buyer with public money
                if x := _ocds(r, f"https://oeffentlichevergabe.de/ui/de/search/details?noticeId={r.get('id', '')}", "Germany"):
                    out[x["item"]] = x
    return list(out.values())


def bzp(web, s):
    """Tenders in Poland below the value for the EU (Biuletyn Zamówień Publicznych). One question for each day, because one answer holds 500 notices at most."""
    out = {}
    for n in range(LOOK["tenders"]["daily_days"] - 1, -1, -1):
        day = dt.date.today() - dt.timedelta(days=n)
        for code in ("72", "48"):
            url = "https://ezamowienia.gov.pl/mo-board/api/v1/notice?" + up.urlencode({"NoticeType": "ContractNotice", "PublicationDateFrom": f"{day}T00:00:00", "PublicationDateTo": f"{day + dt.timedelta(days=1)}T00:00:00", "PageSize": 500, "CpvCode": code}, safe=":")
            follow_rules(web, url)
            for x in json.loads(web.get(url)[0]):
                if not is_it((x.get("cpvCode") or "").strip()):                                   # the first number is what it is mainly about
                    continue
                text = plain(x.get("htmlBody") or "")
                what = re.search(r"Krótki opis przedmiotu zamówienia\s*(.*?)(?=\s\d\.\d\.\d+\.?\)|$)", text)
                site = re.search(r"Adres strony internetowej zamawiającego:\s*(\S+)", text)
                out[x["bzpNumber"]] = _tender(x["bzpNumber"], x.get("orderObject") or "", _tender_body(date(x.get("submittingOffersDate")), public="jednostka sektora finansów publicznych" in text, site=site[1] if site else "", what=[what[1][:3000] if what else ""]),
                                              f"https://ezamowienia.gov.pl/mo-client-board/bzp/notice-details/id/{x['objectId']}", x.get("publicationDate"), x.get("organizationName") or "", "Poland", False)
    return list(out.values())


def simap(web, s):
    """Tenders in Switzerland, from the state, the cantons and the towns. The list has no closing date, so each notice is opened once more."""
    base, out, last = "https://www.simap.ch/api/publications", [], ""
    say = lambda v: next((v[k] for k in ("de", "fr", "it", "en") if (v or {}).get(k)), "")
    for _ in range(LOOK["tenders"]["pages"]):
        url = f"{base}/v2/project/project-search?" + up.urlencode([("newestPublicationFrom", dt.date.today() - dt.timedelta(days=LOOK["tenders"]["days"])), *(("cpvCodes", c) for c in ("72000000", "48000000")), *(("newestPubTypes", x) for x in ("tender", "advance_notice", "request_for_information")), *([("lastItem", last)] if last else [])])
        follow_rules(web, url)
        d = json.loads(web.get(url)[0])
        for p in d["projects"]:
            more = {}
            try:
                more = json.loads(web.get(f"{base}/v1/project/{p['id']}/publication-details/{p['publicationId']}")[0])
            except Refused:
                raise
            except Exception:                                                                      # without the details the notice still counts
                pass
            info, work = more.get("project-info") or {}, more.get("procurement") or {}
            body = _tender_body(date((more.get("dates") or {}).get("offerDeadline")), site=say((info.get("procOfficeAddress") or {}).get("url")), what=[say(work.get("orderDescription"))])
            out.append(_tender(p["id"], say(p.get("title")), body, f"https://www.simap.ch/en/project-detail/{p['id']}", p.get("publicationDate"), say(p.get("procOfficeName")), "Switzerland", p.get("pubType") != "tender"))
        last = (d.get("pagination") or {}).get("lastItem") or ""
        if not last or len(d["projects"]) < (d["pagination"].get("itemsPerPage") or 20):
            break
    return out


def verama(web, s):
    """Teams and people that companies look for through the broker Ework. Its public list. A request that does not name the client can't be given to a company, so it is left out."""
    out = []
    for n in range(5):
        data, _ = web.get(f"https://app.verama.com/api/public/job-requests?page={n}&size=100")
        d = json.loads(data)
        for j in d["content"]:
            where, who = (j.get("locations") or [{}])[0].get("country") or "", (j.get("client") or {}).get("name") or ""
            if not who or where not in COUNTRY.values() and where != "United Kingdom":
                continue
            skills = ", ".join(x["skill"]["name"] for x in j.get("skills") or [] if x.get("skill"))
            body = f"Asked for through the broker Ework (Verama). Skills: {skills or 'not named'}. From {date(j.get('startDate')) or 'an open date'} to {date(j.get('endDate')) or 'an open date'}. Closing date: {date(j.get('lastDayOfApplications')) or 'not known'}. " + plain((j.get("legalEntityClient") or {}).get("aboutUs") or "")
            out.append(item(j["systemId"], j["title"], body, f"https://app.verama.com/app/job-requests/{j['id']}", j.get("firstDayOfApplications") or j.get("createdDate"), who, where))
        if d.get("last", True):
            break
    return out


READERS = {f.__name__: f for f in (verama, rss, page, greenhouse, ashby, lever, smartrecruiters, oracle, teamtailor, personio, recruitee, workable, pinpoint, bamboohr, dvinci, jobtech, arbeitnow, eures, smartsearch, workable_jobs, ted, find_a_tender, contracts_finder, vergabe, bzp, simap)}
TENDER_READERS = {"ted", "find_a_tender", "contracts_finder", "vergabe", "bzp", "simap"}      # official lists of purchases
BOARD_READERS = {"arbeitnow", "eures", "smartsearch", "workable_jobs"}                 # job boards with adverts of many employers
OWN_WORDS = {"rss", "page"}                             # feeds and pages with articles, not lists of jobs or purchases
JOB_READERS = {"greenhouse", "ashby", "lever", "smartrecruiters", "oracle", "teamtailor", "personio", "recruitee", "workable", "pinpoint", "bamboohr", "dvinci", "careers"}                              # careers: any other career page (own_jobs in agents/searcher.py)


def near(source) -> str:
    """Where the readers of a source are. It helps to tell two companies with one name apart. A news search in English also brings companies from America and Asia, so there it says nothing."""
    return "" if "news.google.com" in source["address"] and source["country"] == "United Kingdom" else source["country"] or ""
