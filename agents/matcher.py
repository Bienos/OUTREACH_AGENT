"""Agent 2, the Matcher. Takes what the Searcher left in 'finds', works out which company it is about, and saves it.
Known company: the signal goes to that account. Not known, but the source names it: a new account is made. No name found: it waits for the reader."""
import collections
import datetime as dt
import json
import re

from engine import enrich, outreach, score
from engine.match import Accounts, by_site, legal, match, spelled
from engine.text import GENERIC, key

from . import chiefs, inbox, store
from .advert_line import ADVERT
from .readers import BOARD_READERS, OWN_WORDS, near
from .searcher import lists, only_known

BOTH = {"Takeover done", "Takeover planned", "Many systems become one", "Part of the company sold"}      # two companies in one headline both have the signal
SAME_FACT_DAYS = 30
AI = "Read by AI"                                      # the Reader leaves this note. Its word is never certain
WORD = re.compile(r"[^\W_][\w&.'’+/-]*", re.U)
PUBLIC = re.compile(r"minister|council|kommun|kommune|stadt|gemeinde|landkreis|bundes|landes|kanton|universit|hochschule|NHS|hospital|klinikum|region|agency|amt\b|urząd|miasto|gmina|szpital|police|authority|department|college|sairaala|kaupunki|hyvinvointialue|sykehus|direktorat|verket|styrelsen", re.I)
EVERYDAY = set("one next blue green smart first star box dash wise tide monday notion slack zoom square stripe circle block chime plaid ramp brex shell boots target gap apple orange three sky virgin king hero spring summer flow pulse signal vision focus atlas apollo orbit nova alpha beta delta omega sigma prime core base cloud data digital global united national express direct active advance bridge compass horizon summit peak pioneer liberty phoenix eagle lion tiger falcon london berlin paris europe europa deutschland polska sverige norge danmark suomi finland germany poland sweden norway denmark austria switzerland munich hamburg wien zurich warsaw january february march april may june july august september october november december january monday tuesday wednesday thursday friday saturday sunday bank banken versicherung insurance group fintech tech software payments media news reuters bloomberg google microsoft amazon openai anthropic linkedin expert experts wind insights blink norwegian swedish danish finnish german polish british zero advent meta union european capital energy power norddeutschland expert:innen customers klient".split())
LOOK = json.loads((store.ROOT / "config" / "look_for.json").read_text())
TOPICS = set(LOOK["vendor_topics"])
SUPPLIER_SIGNALS, SUPPLIERS = set(LOOK["supplier_signals"]), set(enrich.CFG["sells_the_same"])
EMPLOYERS, WEBSITE = {*BOARD_READERS, "jobtech", "chiefs"}, re.compile(r"Employer website: (\S+)")          # lists of adverts that name each employer with its legal name
CHIEF, CHIEF_BEFORE, CHIEF_AFTER = set(LOOK["chief_signals"]["signals"]), re.compile(LOOK["chief_signals"]["before"]), re.compile(LOOK["chief_signals"]["after"])
VENDOR = "A software company writes about its own product"
TOOLS, TOOL_SIGNALS = {key(x) for x in LOOK["tools"]["names"]}, set(LOOK["tools"]["signals"])
SOFTWARE = {"Enterprise Software", "SaaS", "Financial Software", "Internet", "IoT", "AdTech", "HRTech", "RegTech", "InsurTech", "Financial Data & Analytics", "Consulting & IT Services"}


def everyday(db) -> set[str]:
    """Words that also appear in small letters in what we read are ordinary words, not only names. Learned from our own texts, in every language."""
    n = collections.Counter()
    for (t,) in db.execute("select title || ' ' || body from finds"):
        n.update(w for w in WORD.findall(t or "") if w.islower() and len(w) > 2)
    return {w for w, c in n.items() if c >= 2} | EVERYDAY | GENERIC


AFTER = re.compile(rf"(?:{LOOK['after_a_name']})$", re.I)


def vague(title: str, at: int, text: str) -> bool:
    """One word that can just as well be a part of a longer name, 'Runway' in 'Rent the Runway' or 'Paramount' in 'Paramount Wires & Cables', or an abbreviation in the middle of a sentence, 'DNA'. The Checker or a person has to see first that it is this company."""
    if at and len(key(text)) <= 4 and text.isupper():
        return True
    if re.search(r"\b[A-Z][\w’'-]* the\s+$", title[:at]):
        return True
    after = re.match(r"\s+(?:&\s+)?([^\W\d_][\w’'-]*)", title[at + len(text):])
    return bool(after) and after[1][0].isupper() and not AFTER.match(after[1])


def person(title: str, at: int, text: str) -> bool:
    """One word that is the family name of the new chief and not a company, as in 'Ocular appoints Ben Northmoor as CTO' or 'Ben Northmoor joins Ocular as CTO'."""
    before = title[:at]
    return bool(CHIEF_BEFORE.search(before)) or bool(re.fullmatch(r"[A-ZÅÄÖØÆŁŚŻ][\w’'.-]+\s+", before) and CHIEF_AFTER.match(title[at + len(text):]))


def spans(title: str, accounts: Accounts, plain: set[str]) -> list[tuple[int, str, bool]]:
    """Every account name inside a headline -> [(place, the words, one word only)]. The longest name wins."""
    words = [(m.start(), m.end(), m[0]) for m in WORD.finditer(title)]
    out, i = [], 0
    while i < len(words):
        for n in range(min(6, len(words) - i), 0, -1):
            text = title[words[i][0]:words[i + n - 1][1]].strip(" .'’-")
            first, last = words[i][2], words[i + n - 1][2]
            if not (first[0].isupper() or first[0].isdigit() or any(c.isupper() for c in first)) or (n > 1 and not (last[0].isupper() or last[0].isdigit())):
                continue
            k = key(text) if key(text) in accounts.by_name else key(spelled(text) or text)
            if k not in accounts.by_name or len(k) < 3 or (len(k) == 3 and not text.isupper()) or k.isdigit():
                continue
            if n == 1 and (first.lower() in plain or first.lower().rstrip("s") in plain):
                continue
            if n > 1 and all(w[2].lower() in plain for w in words[i:i + n]) and len(k) < 9:
                continue
            out.append((words[i][0], text, n == 1))
            i += n - 1
            break
        i += 1
    return out


def same_purchase(a: str, b: str) -> bool:
    """One buyer often has several purchases open. Two notices are one purchase when one title holds the other, as in two lists that both show it."""
    a, b = sorted(("".join(c for c in t.lower() if c.isalnum()) for t in (a or "", b or "")), key=len)
    return a == b or len(a) >= 15 and a[:60] in b


class Matcher:
    def __init__(self, db, today=None):
        self.db, self.today = db, today or dt.date.today()
        self.accounts = Accounts([dict(id=r["id"], name=r["name"], country=r["country"], sector=r["sector"], people=r["people"], website=r["website"], aliases=json.loads(r["aliases"] or "[]")) for r in db.execute("select * from accounts")])
        self.plain = everyday(db)

    def new_account(self, name: str, country: str) -> dict:
        n = self.db.execute("select coalesce(max(cast(substr(id, 2) as integer)), 0) + 1 from accounts where id like 'N%'").fetchone()[0]
        a = dict(id=f"N{n:05d}", name=name, country=country, sector="Public Sector" if PUBLIC.search(name) else "", people=None, website="", aliases=[])
        self.db.execute("insert into accounts(id, name, country, sector, origin, state) values (?,?,?,?,'found by the Searcher','new: fill in details')", (a["id"], name, country, a["sector"]))
        return self.accounts.add(a)

    def own_story(self, f: dict, a: dict) -> bool:
        """A software company that writes on its own pages about AI, the cloud or old systems sells something. That is no need. Its job adverts are not meant."""
        theirs = f["account_id"] and f["reader"] in OWN_WORDS or f["kind"] == "Software suppliers"
        return bool(theirs) and a.get("sector") in SOFTWARE and f["signal"] in TOPICS

    def companies(self, f: dict) -> tuple[list[tuple[dict, str, str]], str]:
        """-> ([(account, how, sure)], state when there is none)"""
        country = f["company_country"] or near({"address": f["address"], "country": f["source_country"]})      # only to find a company that we know. A new one gets no country from the paper
        if f["account_id"]:
            if self.own_story(f, self.accounts.by_id[f["account_id"]]):
                return [], VENDOR
            return [(self.accounts.by_id[f["account_id"]], "The company's own page", "certain")], ""
        if f["company"]:
            m = match({"company": f["company"], "country": country, "link": ""}, self.accounts)
            if m["account"] and self.own_story(f, m["account"]):
                return [], VENDOR
            if m["account"] and m["sure"] != "check":
                return [(m["account"], m["how"], m["sure"])], ""
            if m["account"]:
                return [(m["account"], m["how"], "check")], ""
            if f["reader"] in EMPLOYERS:                                                         # the whole legal name of an employer, and often its website
                site = WEBSITE.search(f["body"] or "")
                if site and (a := by_site(f["company"], site[1], self.accounts)):
                    return [(a, "The website of the employer", "certain")], ""
                if a := legal(f["company"], country, self.accounts):
                    return [(a, "Our name stands in the legal name of the employer, same country", "likely")], ""
            if f["reader"] in LOOK["boards"]["known_only"] or f["reader"] == "chiefs" and f["note"] != chiefs.COMPLETE:
                return [], "dropped"
            return [(self.new_account(f["company"], f["company_country"]), "Named by the source, not in the database yet", "certain")], "new company"
        hits = []
        for at, text, single in spans(f["title"], self.accounts, self.plain):
            m = match({"company": text, "country": country, "link": ""}, self.accounts)
            if m["account"] and self.own_story(f, m["account"]):                                                  # another name in the same headline can be the one with the need
                continue
            if m["account"] and f["signal"] in SUPPLIER_SIGNALS and m["account"].get("sector") in SUPPLIERS:      # the supplier, the buyer is somebody else
                continue
            if single and f["signal"] in CHIEF and person(f["title"], at, text):
                continue
            if m["account"] and f["signal"] == "AI project" and m["account"].get("sector") in SOFTWARE:            # their own product news, not a need
                continue
            if m["account"] and single and at and key(text) in TOOLS and f["signal"] in TOOL_SIGNALS:           # 'moves to SAP' is about who moves, the AI Reader finds the name
                continue
            if m["account"] and m["account"].get("country") and m["account"]["country"] not in enrich.COUNTRIES:   # outside Europe
                continue
            if m["account"] and m["account"]["id"] not in [a["id"] for a, _, _ in hits]:
                here = not country or not m["account"].get("country") or m["account"]["country"] == country
                hits.append((m["account"], "Name in the headline", "likely" if m["sure"] != "check" and (here or not single) and not (single and vague(f["title"], at, text)) else "check"))
        if not hits:
            return [], "needs reader"
        if len(hits) > 1 and f["signal"] not in BOTH:
            return [(hits[0][0], "Two companies in the headline, the first one taken", "check")], ""
        return hits[:3], ""

    def save(self, f: dict, a: dict, how: str, sure: str, own: bool) -> str:
        """-> new | second proof | brought up to date"""
        if lists(f) and (was := self.db.execute("select s.id from signals s join finds w on w.id = s.find_id where s.account_id = ? and s.signal = ? and s.source_id = ? and coalesce(w.company, '') = ? order by s.id desc", (a["id"], f["signal"], f["source_id"], f["company"] or "")).fetchone()):
            if not self.db.execute("select 1 from messages where signal_id = ? and state <> 'old'", (str(was["id"]),)).fetchone():          # texts are written about the words that stood there, so those stay
                self.db.execute("update signals set title = ?, body = ?, proof = ?, link = ?, published = ? where id = ?", (f["title"], f["body"], f["proof"], f["link"], f["published"], was["id"]))
                self.db.execute("delete from texts where signal_id = ?", (was["id"],))
            self.db.execute("update signals set find_id = ? where id = ?", (f["id"], was["id"]))
            self.db.execute("insert into still_open(signal_id, at) values (?, ?) on conflict (signal_id) do update set at = excluded.at", (was["id"], self.today.isoformat()))
            return "brought up to date"
        old = self.db.execute("select id, link, title from signals where account_id = ? and signal = ? and coalesce(nullif(published, ''), substr(saved_at, 1, 10)) >= ? order by id desc", (a["id"], f["signal"], (self.today - dt.timedelta(days=SAME_FACT_DAYS)).isoformat())).fetchall()
        old = next((o for o in old if f["signal"] not in outreach.TENDERS or same_purchase(o["title"], f["title"])), None)
        if old:
            if f["link"] and f["link"] != old["link"]:
                self.db.execute("insert or ignore into proofs(signal_id, link, source_id) values (?,?,?)", (old["id"], f["link"], f["source_id"]))
            return "second proof"
        p = score.points({"grade": f.get("grade"), "short": f["signal"], "date": f["published"] if not own else self.today.isoformat(), "proof": score.PROFILE if f["reader"] == "chiefs" else "Page opened" if own or (f["company"] and f["note"] not in (AI, inbox.FOUND, inbox.WAIT)) else "Not opened yet"}, self.today)
        fits, why = enrich.target(a, p["base"], f["company_country"] or "")
        self.db.execute("insert into signals(account_id, signal, title, body, proof, link, published, source_id, find_id, how, sure, fits, fits_why, points) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (a["id"], f["signal"], f["title"], f["body"], f["proof"], f["link"], f["published"], f["source_id"], f["id"] if not self.db.execute("select 1 from signals where find_id = ?", (f["id"],)).fetchone() else None, how, sure, fits, why, p["points"]))
        if lists(f):
            self.db.execute("insert into still_open(signal_id, at) select id, ? from signals where find_id = ? on conflict (signal_id) do update set at = excluded.at", (self.today.isoformat(), f["id"]))
        return "new"

    def run(self, limit=100000) -> dict:
        n, run_id = collections.Counter(), store.start(self.db, "matcher")
        with self.db:                                                                                  # one time: the first Reader run on 29 December 2026 saved its answers as certain
            self.db.execute("update signals set sure = case when sure = 'certain' then 'likely' else sure end, how = 'Named by the AI Reader', points = points * 0.65 where saved_at > '2026-12-29 19:45' and saved_at < '2026-12-29 20:05' and how <> 'Named by the AI Reader' and find_id in (select id from finds where tries = 2 and note = '' and company <> '')")
        with self.db:                                                                                  # work that a crashed run left behind goes back in the line
            self.db.execute("update finds set state = 'waiting' where state = 'taken' and taken_at < datetime('now', '-15 minutes')")
            ids = [r[0] for r in self.db.execute("select id from finds where state = 'waiting' order by id limit ?" + getattr(self.db, "skip_locked", ""), (limit,))]
            self.db.executemany("update finds set state = 'taken', taken_at = current_timestamp, tries = tries + 1 where id = ? and state = 'waiting'", [(i,) for i in ids])
        for i in ids:
            f = dict(self.db.execute("select f.*, s.account_id, s.reader, s.address, s.kind, s.country as source_country from finds f join sources s on s.id = f.source_id where f.id = ?", (i,)).fetchone())
            with self.db:
                hits, state = self.companies(f)
                if f["note"] == AI:
                    hits = [(a, "Named by the AI Reader" + (", not in the database yet" if state == "new company" else ""), "likely" if sure == "certain" else sure) for a, how, sure in hits]
                f["grade"] = 0
                if f["note"] == ADVERT:                                                                  # it stands on the company's own job list, so the company is sure. Only how strong the change is comes from the AI
                    f["grade"] = (self.db.execute("select grade from grades where find_id = ?", (i,)).fetchone() or [0])[0]
                    hits = [(a, f"{ADVERT}, grade {f['grade']} of 10", sure) for a, _, sure in hits]
                if f["note"] == inbox.PROVEN:                                                            # the engine has opened the page itself, so only the match can be in doubt
                    hits = [(a, inbox.PROVEN if sure != "check" else how, sure) for a, how, sure in hits]
                if f["note"] in (inbox.FOUND, inbox.WAIT):                                               # AI again. This wording stays until the engine has found the proof, or a person says Right
                    hits = [(a, inbox.WAIT, "check") if f["note"] == inbox.WAIT else (a, "Found by the AI search" + (", not in the database yet" if state == "new company" else ""), "likely" if sure == "certain" else sure) for a, _, sure in hits]
                for a, how, sure in hits:
                    r = self.save(f, a, how, sure, bool(f["account_id"]))
                    n[{"new": "signals saved", "second proof": "second proof added"}.get(r, r)] += 1
                    n[f"  {sure}"] += r == "new"
                if state == "needs reader" and score.kind({"short": f["signal"]})[1] < 24:                 # not worth a question to the reader
                    state = "dropped"
                if state == "needs reader" and only_known(f["title"], f["body"] or "", f["signal"]):
                    state = "dropped"
                n["weak and no company, dropped"] += state == "dropped"
                if state == VENDOR:
                    n["a software company about its own product, dropped"] += 1
                    self.db.execute("update finds set note = ? where id = ?", (VENDOR, i))
                    state = "dropped"
                n["new companies"] += state == "new company"
                n["waiting for the reader"] += state == "needs reader"
                n["finds taken"] += 1
                self.db.execute("update finds set state = ? where id = ?", (state or "matched", i))
        store.finish(self.db, run_id, n)
        return dict(n)
