"""What new companies say about themselves in the texts that we already read: how many people, their website, and if they are a public body.
Rules only, no AI, and nothing is opened. Each value keeps the words that prove it (table 'facts'). What the texts do not say stays empty."""
import json
import pathlib
import re

from . import enrich, score
from .text import domain

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "target.json").read_text())["facts"]
PEOPLE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,   ]\d{3})+|\d{2,6})\s?\+?\s+(?:" + CFG["people_words"] + ")", re.I)
PART = re.compile(CFG["part_of"], re.I)
SECTORS = [(re.compile(rx, re.I), name) for rx, name in CFG["sectors"]]
YEAR = re.compile(r"(?:19|20)\d\d")                        # 2,025 and 2.025 are numbers of people, 2025 alone after the word is not
WEBSITE = re.compile(r"(?:Buyer|Employer) website: (\S+)")


def people(text: str) -> tuple[int, str] | None:
    """The biggest number wins: 'a team of 20 people' stands next to '3,700 people in 24 places'."""
    best = None
    for m in PEOPLE.finditer(text or ""):
        n = int(re.sub(r"\D", "", m[1]))
        if CFG["people_from"] <= n <= CFG["people_to"] and not PART.search(re.split(r"[.!?]\s", text[max(0, m.start() - 60):m.start()])[-1]) and (not best or n > best[0]):
            best = n, text[max(0, m.start() - 70):m.end() + 40].strip()
    return best


def size(sentence: str) -> int | None:
    """The number of people in one sentence that somebody picked because it speaks about the size of the company. Two different numbers say nothing, and neither does a year: '16 anställda 2025'."""
    s, n = sentence or "", r"(?P<n>\d{1,3}(?:[.,\s\u00a0\u202f]\d{3})+|\d{2,6})"
    found = {m["n"] for rx in (rf"(?<!\w)(?:{CFG['size_before']})\W{{1,4}}(?P<about>(?:(?:{CFG['size_between']})\s+){{0,2}}){n}(?![\d%]|[.,]\d)", rf"(?<![\d.,]){n}\s?\+?\s+(?:{CFG['size_after']}|{CFG['people_words']})(?!\w)") for m in re.finditer(rx, s, re.I) if m.groupdict().get("about", "x") or not YEAR.fullmatch(m["n"])}
    ns = {int(re.sub(r"\D", "", x)) for x in found}
    ok = {x for x in ns if CFG["people_from"] <= x <= CFG["people_to"]}
    return ok.pop() if len(ok) == 1 and not PART.search(re.sub(r"\b[Ii]t\b", "", s[:60])) else None            # 'It employs' is not the IT department


def sector(name: str) -> str:
    return next((s for rx, s in SECTORS if rx.search(name)), "")


def read(text: str) -> dict:
    """-> {field: (value, the words that prove it)}"""
    out, n, site = {}, people(text), WEBSITE.search(text or "")
    if n:
        out["people"] = n
    if site and domain(site[1]):
        out["website"] = site[1], site[0]
    if "Buyer: public body." in (text or ""):
        out["sector"] = "Public Sector", "Buyer: public body."
    return out


def save(db, a: str, found: dict) -> None:
    """found: {field: (value, the words that prove it, link)}. What we know decides again if the company fits."""
    with db:
        for field, (value, words, link) in found.items():
            db.execute(f"update accounts set {field} = ? where id = ?", (value, a))              # field comes from read(), never from outside
            db.execute("insert into facts(account_id, field, value, words, link) values (?,?,?,?,?) on conflict (account_id, field) do update set value = excluded.value, words = excluded.words, link = excluded.link, at = current_timestamp", (a, field, str(value), words[:400], link))
        row = dict(db.execute("select * from accounts where id = ?", (a,)).fetchone())
        for s in db.execute("select s.id, s.signal, f.company_country from signals s left join finds f on f.id = s.find_id where s.account_id = ? and s.source_id is not null", (a,)).fetchall():
            fits, why = enrich.target(row, score.kind({"short": s["signal"]})[1], s["company_country"] or "")
            db.execute("update signals set fits = ?, fits_why = ? where id = ?", (fits, why, s["id"]))


def refit(db) -> int:
    """Works out again if the companies of all signals fit, so that a change in config/target.json also counts for what was found before."""
    n = 0
    with db:
        for s in db.execute("select s.id, s.signal, s.fits, s.fits_why, a.name, a.country, a.sector, a.people, f.company_country from signals s join accounts a on a.id = s.account_id left join finds f on f.id = s.find_id where s.source_id is not null").fetchall():
            new = enrich.target(dict(s), score.kind({"short": s["signal"]})[1], s["company_country"] or "")
            if new != (s["fits"], s["fits_why"]):
                n += db.execute("update signals set fits = ?, fits_why = ? where id = ?", (*new, s["id"])).rowcount
    return n


def run(db) -> dict:
    """Fills only empty fields of companies that the Searcher found. A value from the lead database is never touched."""
    n, best = {"companies": 0}, {}
    for r in db.execute("""select a.id, a.name, a.country, a.sector, a.people, a.website, s.body, s.link from accounts a join signals s on s.account_id = a.id
      where a.origin = 'found by the Searcher' and (a.people is null or a.website = '' or a.sector = '') and s.source_id is not null order by s.id""").fetchall():
        found = read(r["body"])
        if sector(r["name"]):
            found["sector"] = sector(r["name"]), r["name"]
        for field, (value, words) in found.items():
            old = best.setdefault(r["id"], {}).get(field)
            if not r[field] and (not old or field == "people" and value > old[0]):
                best[r["id"]][field] = value, words, r["link"]
    for a, found in best.items():
        if not found:
            continue
        for field in found:
            n[field] = n.get(field, 0) + 1
        save(db, a, found)
        n["companies"] += 1
    return n
