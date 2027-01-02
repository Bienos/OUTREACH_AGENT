"""Large companies that we miss, from open public registers (config/registers.json). A company that nobody knows here can never give a signal from its own pages.
Rules only, no AI. Each value is what the register says: the size is the lowest number of its band, and a company whose codes say nothing about its work does not come in.
In doubt a company is left out: one that could be a part of a company we have is not added, so that no group stands here twice."""
import collections
import csv
import datetime as dt
import io
import json
import re

import requests

from engine import enrich
from engine.match import Accounts, match
from engine.text import LAST, LEGAL, domain, like, plain

from . import store
from .readers import Refused, Web, follow_rules

CFG = json.loads((store.ROOT / "config" / "registers.json").read_text())
SECTORS = [(re.compile(rx), name) for rx, name in CFG["sectors"]]
NOT, HOSTS, GENERIC = re.compile(CFG["not"], re.I), re.compile(CFG["hosts"]), set(CFG["generic"])
FORM = re.compile(r"[\s,]+(?:public limited company|limited|ltd\.?|p\.?l\.?c\.?|llp|a/?s|asa|sa|ans|da)\.?$", re.I)
SMALL, UPPER = {"and", "of", "the", "for", "in", "on", "og", "i", "av"}, {"uk", "gb", "eu", "usa", "it", "bae", "axa", "aig"}


def sector(codes: str) -> str:
    """'64190,\\n66220' -> 'Banking'. '' when no code says what the company does"""
    found = [d.zfill(5) for c in re.split(r"[,\s]+", codes or "") if (d := re.sub(r"\D", "", c))]                 # the British file loses the 0 in front: 1250 is a farm
    return next((name for c in found for rx, name in SECTORS if rx.search(c)), "")


def tidy(name: str) -> str:
    """'MARSTON & VALE STORES (UK) LIMITED' -> 'Marston & Vale Stores'. A name with small letters in it stays as it is, and so does a short word such as BT or JCB."""
    s = re.sub(r"\s+", " ", name or "").strip()
    while (shorter := re.sub(r"\s*\([^()]*\)\s*$", "", FORM.sub("", s)).strip()) != s and shorter:
        s = shorter
    if s != s.upper():
        return s

    def one(w: str, first: bool) -> str:
        if w.lower() in SMALL and not first:
            return w.lower()
        if w.lower() in UPPER or re.fullmatch(r"(?:[A-Z]\.)+[A-Z]?\.?", w) or len(w) <= 3 and not re.search(r"[AEIOUYÆØÅ]", w):
            return w
        return re.sub(r"[^\W\d_]+(?:['’][^\W\d_]+)?", lambda m: m[0][:1] + m[0][1:].lower(), w)
    return " ".join(one(w, not k) for k, w in enumerate(s.split()))


def words(name: str) -> tuple[str, ...]:
    s = re.sub(r"[^a-z0-9]+", " ", plain(name).replace("&", " and ")).strip()
    while (shorter := LAST.sub("", re.sub(r"\s+", " ", re.sub(LEGAL, " ", s)).strip())) != s:
        s = shorter
    return tuple(s.split())


def home(url: str) -> str:
    """'https://careers.farrow.co.uk/report' -> 'farrow.co.uk', the website and not one of its rooms. '' for a store of files"""
    d = domain(url or "").split(".")
    return "" if len(d) < 2 or HOSTS.search(".".join(d)) else ".".join(d[-3:] if len(d) > 2 and d[-2] in ("co", "com", "org", "ac", "gov", "net") else d[-2:])


def theirs(name: str, site: str) -> bool: return bool(site) and any(like(n, site) for n in (name, re.sub(r"\s*(?:&|\band\b)\s*", " ", name)))


class Known:
    """Everybody we have, to see if a company could be one of them."""
    def __init__(self, rows: list[dict]):
        self.accounts, self.starts, self.homes = Accounts(rows), collections.defaultdict(list), set()
        for r in rows:
            self._start(r)

    def _start(self, r: dict):
        self.homes |= {home(r.get("website") or ""), r.get("home") or ""} - {""}
        if w := words(re.sub(r"\(.*?\)", " ", r["name"])):
            self.starts[w[0]].append(w)

    def add(self, r: dict):
        self.accounts.add(r)
        self._start(r)

    def has(self, c: dict) -> bool:
        if match({"company": c["name"], "country": c["country"], "link": ""}, self.accounts)["account"] or c.get("home") in self.homes:
            return True
        w = words(c["name"])
        if not w:
            return True
        n = 2 if len(w[0]) < 4 or w[0] in GENERIC else 1                                     # 'Tarnhelm Stores' next to 'Tarnhelm UK' is one group. A short or everyday word says so only together with the next one
        same = lambda o: w[:n] == o[:n] or len(o) < n and len(o[0]) >= 3 and o[0] not in GENERIC
        return any(same(o) for o in self.starts.get(w[0], ()))


def uk(web, r: dict, today: dt.date) -> list[dict]:
    """The newest full year. Employers with 250 people or more have to report until 4 April, so the file of a year is full only after that."""
    year = today.year - (1 if today >= dt.date(today.year, 4, 5) else 2)
    url = r["address"].format(year=year)
    follow_rules(web, url)
    out = []
    for x in csv.DictReader(io.StringIO(web.get(url)[0].decode("utf-8-sig", "replace"))):
        if size := r["sizes"].get(x["EmployerSize"]):
            name, site = tidy(x["CurrentName"] or x["EmployerName"]), home(x["CompanyLinkToGPGInfo"])
            out.append({"name": name, "people": size, "sector": sector(x["SicCodes"]), "website": site if theirs(name, site) else "", "home": site, "link": f"https://gender-pay-gap.service.gov.uk/Employer/{x['EmployerId']}", "words": f"{x['CurrentName'] or x['EmployerName']}: {x['EmployerSize']} people, SIC {re.sub(r'\s+', ' ', x['SicCodes'])}"})
    return out


def norway(web, r: dict, today: dt.date) -> list[dict]:
    follow_rules(web, r["address"])
    out = []
    for x in json.loads(web.get(r["address"])[0])["_embedded"]["enheter"]:
        if x.get("konkurs") or x.get("underAvvikling") or not str((x.get("institusjonellSektorkode") or {}).get("kode") or "").startswith(("1", "2", "3", "4", "5")):          # 6 and 8: public offices and clubs
            continue
        code, site = x.get("naeringskode1") or {}, home(x.get("hjemmeside"))
        out.append({"name": tidy(x["navn"]), "people": x["antallAnsatte"], "sector": sector(code.get("kode") or ""), "website": site, "home": site, "link": f"https://data.brreg.no/enhetsregisteret/oppslag/enheter/{x['organisasjonsnummer']}", "words": f"{x['navn']}: {x['antallAnsatte']} ansatte, {code.get('kode')} {code.get('beskrivelse')}"})
    return out


READ = {"uk": uk, "norway": norway}


def missing(rows: list[dict], country: str, known: Known) -> tuple[list[dict], collections.Counter]:
    """-> (the companies that fit and that we don't have, why the others are left out). The biggest one of a group comes first and stands for all of them."""
    out, n = [], collections.Counter()
    for c in sorted(rows, key=lambda c: (-c["people"], len(c["name"]), c["name"])):
        c = {**c, "country": country}
        why = "no sector" if not c["sector"] else "left out by name" if NOT.search(c["name"]) or enrich.institution(c["name"], c["sector"]) else "too small" if enrich.target(c)[0] not in ("yes", "check") else "we have it, or a part of it" if known.has(c) else ""
        n[why or "new"] += 1
        if not why:
            out.append(c)
            known.add({"id": f"new {len(out)}", "aliases": [], **c})
    return out, n


def save(db, found: list[dict]) -> int:
    first = db.execute("select coalesce(max(cast(substr(id, 2) as integer)), 0) from accounts where id like 'N%'").fetchone()[0]
    with db:
        for k, c in enumerate(found, first + 1):
            i = f"N{k:05d}"
            db.execute("insert into accounts(id, name, country, sector, people, website, origin, state) values (?,?,?,?,?,?,?,'new: from a register')", (i, c["name"], c["country"], c["sector"], c["people"], c["website"], CFG["origin"]))
            db.executemany("insert into facts(account_id, field, value, words, link) values (?,?,?,?,?) on conflict (account_id, field) do nothing", [(i, f, str(c[f]), c["words"][:400], c["link"]) for f in ("people", "sector")])
    return len(found)


def run(db, web=None, today: dt.date | None = None) -> dict:
    today, n = today or dt.date.today(), collections.Counter()
    if not CFG["on"]:
        return {"registers": "off"}
    read = {r[0]: str(r[1])[:10] for r in db.execute("select name, at from settings where name like 'register %'")}
    due = [k for k in CFG["registers"] if read.get(f"register {k}", "") <= (today - dt.timedelta(days=CFG["every_days"])).isoformat()]
    if not due:
        return {"registers": "nothing due"}
    rows = db.execute("select id, name, country, sector, people, website, aliases from accounts").fetchall()
    if not rows:                                                                           # a database that was never filled: with nobody to compare with, everybody would look new
        return {"registers": "wait for the first companies"}
    web, known = web or Web(), Known([{**dict(r), "aliases": json.loads(r["aliases"] or "[]")} for r in rows])
    for k in due:
        r = CFG["registers"][k]
        try:
            found, why = missing(READ[k](web, r, today), r["country"], known)
        except (Refused, requests.RequestException, ValueError, KeyError, TypeError) as e:
            print("Register", k, type(e).__name__, str(e)[:100], flush=True)
            n[f"{k} did not work"] = 1
            continue
        if len(found) > CFG["most"]:
            n[f"{k}: {len(found)} new ones are too many, none was added"] = 1
        else:
            n[f"{k} added"] = save(db, found)
        with db:
            db.execute("insert into settings(name, value) values (?, ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (f"register {k}", json.dumps(dict(why))))
    return dict(n)
