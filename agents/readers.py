"""How to read each kind of source. Every reader returns the same thing: a list of items
{item, title, body, link, published (YYYY-MM-DD or ''), company, country}. Public feeds and pages only."""
import datetime as dt
import html
import json
import pathlib
import re
import threading
import time
import urllib.parse as up
import urllib.robotparser as robots
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET

import requests

AGENT = "codest-signal-engine/0.1"
PER_SECOND = {"boards-api.greenhouse.io": 4, "api.ashbyhq.com": 4, "api.smartrecruiters.com": 3, "api.lever.co": 3, "api.eu.lever.co": 3, "apply.workable.com": 0.3, "news.google.com": 1, "jobsearch.api.jobtechdev.se": 2, "myworkdayjobs.com": 0.1}
SHARED = ("myworkdayjobs.com",)                        # many employers on one server: together they get one slow line
BIGGEST = 60_000_000


def one_line(host: str) -> str:
    return next((x for x in SHARED if host.endswith("." + x)), host)


class Refused(Exception):
    """The site said no or asked us to slow down. We stop there and never look for a way around it.
    no_file: it was a store of files that says so about a robots.txt it does not have. That is still a no, but agents/logos.py may tell the two apart.
    code: the number of the answer, 0 when nobody was asked (robots.txt, or too many noes before)."""
    no_file, code = False, 0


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
                raise Refused(f"{host} asked us to slow down")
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
                p.disallow_all = True
                if e.no_file:
                    self.unwritten.add(base)
            except Exception:
                p.parse([])
            self.rules[base] = p
        return self.rules[base].can_fetch(AGENT, url)

    def no_rules(self, url) -> bool:
        """True when this is a store of files without a robots.txt, so that nobody wrote a no. Only for the logos, see config/logos.json."""
        return not self.allowed(url) and "/".join(url.split("/")[:3]) in self.unwritten


def plain(s: str) -> str:
    s = html.unescape(html.unescape(s or ""))
    return re.sub(r"\s+", " ", re.sub(r"<(?:script|style).*?</(?:script|style)>|<[^>]+>", " ", s, flags=re.S | re.I)).strip()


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
    data, _ = web.get(s["address"])
    out = parse_feed(data)
    if "news.google.com" in s["address"]:                                                       # the title ends with the paper's name, the summary repeats the title
        for x in out:
            x["title"], x["body"] = x["title"].rsplit(" - ", 1)[0], ""
    return out


def page(web, s):
    """A news page without a feed. We take the links only, so the first visit is the starting point and later visits show what is new."""
    if not web.allowed(s["address"]):
        raise Refused("robots.txt says no")
    data, r = web.get(s["address"])
    t = data.decode(r.encoding or "utf8", "replace")
    host, out, had = up.urlparse(r.url).netloc.replace("www.", ""), [], set()
    for href, text in re.findall(r"<a\s[^>]*href=[\"']([^\"'#]+)[^>]*>(.*?)</a>", t, re.S | re.I):
        u, title = up.urljoin(r.url, html.unescape(href)).split("?")[0], plain(text)
        if 28 <= len(title) <= 260 and up.urlparse(u).netloc.replace("www.", "").endswith(host) and u not in had and u.rstrip("/") != r.url.rstrip("/"):
            had.add(u)
            out.append(item(u, title, "", u))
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
    data, _ = web.get(f"https://api.smartrecruiters.com/v1/companies/{s['address']}/postings?limit=100")
    return [item(j["id"], j["name"], "", f"https://jobs.smartrecruiters.com/{s['address']}/{j['id']}", j.get("releasedDate"), place=f"{(j.get('location') or {}).get('city', '')} {str((j.get('location') or {}).get('country', '')).upper()}") for j in json.loads(data)["content"]]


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


def jobtech(web, s):
    """All public job adverts in Sweden. The address is the words to search for, or field: and the number of a line of work. That brings every open advert of the last 30 days in it, the newest first."""
    if s["address"].startswith("field:"):
        since, out = (dt.datetime.now() - dt.timedelta(days=30)).strftime("%Y-%m-%dT00:00:00"), []
        for n in range(OPEN_PAGES):                                                              # the feed answers up to number 2,100
            data, _ = web.get("https://jobsearch.api.jobtechdev.se/search?" + up.urlencode({"occupation-field": s["address"][6:], "published-after": since, "limit": 100, "offset": n * 100, "sort": "pubdate-desc"}))
            hits = json.loads(data)["hits"]
            for j in hits:
                boss, how = j.get("employer") or {}, j.get("application_details") or {}
                out.append({**item(j["id"], j["headline"], (j.get("description") or {}).get("text") or "", j.get("webpage_url") or "", j.get("publication_date"), boss.get("name") or "", "Sweden", "Sweden"), "site": boss.get("url") or "",
                            "sites": [x for x in (how.get("url"), how.get("email"), *((p or {}).get("email") for p in j.get("application_contacts") or [])) if x]})
            if len(hits) < 100:
                break
        return out
    since = (dt.datetime.now() - dt.timedelta(days=10)).strftime("%Y-%m-%dT00:00:00")
    data, _ = web.get("https://jobsearch.api.jobtechdev.se/search?" + up.urlencode({"q": s["address"], "published-after": since, "limit": 100}))
    return [item(j["id"], j["headline"], (j.get("description") or {}).get("text", ""), j.get("webpage_url", ""), j.get("publication_date"), (j.get("employer") or {}).get("name", ""), "Sweden") for j in json.loads(data)["hits"]]


COUNTRY = {"DEU": "Germany", "AUT": "Austria", "CHE": "Switzerland", "SWE": "Sweden", "DNK": "Denmark", "NOR": "Norway", "FIN": "Finland", "POL": "Poland", "LIE": "Liechtenstein", "ISL": "Iceland"}


def _one(v, langs=("eng",)):
    if isinstance(v, dict):
        v = next((v[k] for k in langs if k in v), next(iter(v.values()), ""))
    return v[0] if isinstance(v, list) and v else v or ""


PUBLIC_BUYER = "Buyer: public body."
WEBSITE = "Buyer website: "


def _tender_text(n: dict, end: str) -> str:
    """What the notice says, in one text: the closing date, the value, who buys and what they want."""
    langs = ("eng", "deu", "swe", "dan", "nor", "nob", "fin", "pol", "fra")
    what = list(dict.fromkeys(t for t in (plain(str(_one(n.get(k), langs))) for k in ("description-proc", "description-lot")) if t))
    value, money, site = _one(n.get("estimated-value-proc")), _one(n.get("estimated-value-cur-proc")), str(_one(n.get("buyer-internet-address")))
    value = f"{float(value):,.0f} {money}" if re.fullmatch(r"\d+(\.\d+)?", str(value)) and float(value) > 1 else ""
    legal = str(_one(n.get("buyer-legal-type")))                                       # pub-undert and its kind are companies that a state or town owns, so they are not called a public body
    return " ".join(x for x in (f"Closing date: {end}." if end else "", f"Value: {value}." if value else "", PUBLIC_BUYER if legal in ("cga", "ra", "la", "body-pl", "body-pl-cga", "body-pl-la", "body-pl-ra") else "", f"{WEBSITE}{site} ." if re.match(r"https?://[^\s]+$", site) else "", *what) if x)


def ted(web, s):
    """EU tenders. The address is the country code."""
    since = (dt.date.today() - dt.timedelta(days=10)).strftime("%Y%m%d")
    q = f"classification-cpv IN (72000000 72200000 72210000 72220000 72230000 72240000 72250000 72260000 72262000 72263000 48000000) AND buyer-country = {s['address']} AND publication-date >= {since} AND notice-type IN (cn-standard cn-social pin-only pin-cfc-standard) SORT BY publication-date DESC"
    data, _ = web.get("https://api.ted.europa.eu/v3/notices/search", method="POST", json={"query": q, "fields": ["publication-number", "notice-title", "buyer-name", "deadline-receipt-tender-date-lot", "publication-date", "notice-type", "description-proc", "description-lot", "estimated-value-proc", "estimated-value-cur-proc", "buyer-legal-type", "buyer-internet-address"], "limit": 100})
    out = []
    for n in json.loads(data)["notices"]:
        end = date(_one(n.get("deadline-receipt-tender-date-lot")))
        x = item(n["publication-number"], _one(n.get("notice-title")), _tender_text(n, end), f"https://ted.europa.eu/en/notice/-/detail/{n['publication-number']}", n.get("publication-date"), str(_one(n.get("buyer-name"), ("eng", "deu", "swe", "dan", "nor", "nob", "fin", "pol", "fra"))), COUNTRY[s["address"]])
        x["plan"] = str(n.get("notice-type", "")).startswith("pin")
        out.append(x)
    return out


def find_a_tender(web, s):
    """UK tenders, new since the last days."""
    out, url = [], "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages?" + up.urlencode({"updatedFrom": (dt.datetime.now() - dt.timedelta(days=4)).strftime("%Y-%m-%dT00:00:00"), "limit": 100})
    for _ in range(40):
        data, _r = web.get(url)
        d = json.loads(data)
        for r in d.get("releases", []):
            if not {"planning", "planningUpdate", "tender", "tenderUpdate"} & set(r.get("tag", [])):
                continue
            t = r.get("tender") or {}
            codes = [(t.get("classification") or {}).get("id", "")] + [c.get("id", "") for i in t.get("items", []) for c in i.get("additionalClassifications", []) + [i.get("classification") or {}]]
            if any(str(c).startswith(("72", "48")) for c in codes):
                end = date((t.get("tenderPeriod") or {}).get("endDate"))
                x = item(r["ocid"], t.get("title", ""), (f"Closing date: {end}. " if end else "") + (t.get("description") or ""), f"https://www.find-tender.service.gov.uk/Notice/{r['id']}", r.get("date"), (r.get("buyer") or {}).get("name", ""), "United Kingdom")
                x["plan"] = "planning" in r.get("tag", []) or "planningUpdate" in r.get("tag", [])
                out.append(x)
        url = (d.get("links") or {}).get("next")
        if not url:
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


READERS = {f.__name__: f for f in (verama, rss, page, greenhouse, ashby, lever, smartrecruiters, teamtailor, personio, recruitee, workable, jobtech, ted, find_a_tender)}
OPEN_PAGES = json.loads((pathlib.Path(__file__).parent.parent / "config" / "look_for.json").read_text())["employers"]["open_pages"]
OWN_WORDS = {"rss", "page"}                             # feeds and pages with articles, not lists of jobs or purchases
JOB_READERS = {"greenhouse", "ashby", "lever", "smartrecruiters", "teamtailor", "personio", "recruitee", "workable", "careers"}                              # careers: any other career page (own_jobs in agents/searcher.py)


def near(source) -> str:
    """Where the readers of a source are. It helps to tell two companies with one name apart. A news search in English also brings companies from America and Asia, so there it says nothing."""
    return "" if "news.google.com" in source["address"] and source["country"] == "United Kingdom" else source["country"] or ""
