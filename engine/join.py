"""Makes one company out of two entries. The entry that the Searcher made under another name goes, its signals and everything we found move to the company that we knew, and its name stays there as another name, so it never comes a second time.
Only an entry that nobody has worked with can go: no people, texts, decisions, answers or meetings. What it was stays in 'settings' under 'joined <id>'."""
import collections
import json

from .match import Accounts, legal, match
from .text import domain, key, names

WORK = ("people", "jobs", "messages", "decisions", "ways", "committee", "talks", "meetings", "idea_people", "replies")          # one row here, and a person has to look first
MOVE = ("signals", "signal_details", "sources", "lookups", "campaign_people", "history")
AGAIN = ("contacts", "wrote", "company_checks", "lines", "outreach", "sheet_now", "searchable", "watched", "logos", "topics", "touched")          # worked out or asked again for the company that stays
FILL = ("country", "sector", "people", "website")


def why_not(db, old: str, new: str) -> str:
    """'' when these two can be joined"""
    a, b = (db.execute("select * from accounts where id = ?", (i,)).fetchone() for i in (old, new))
    if not a or not b or old == new:
        return "One of them is not there"
    if a["origin"] != "found by the Searcher":
        return "It did not come from the Searcher"
    return next((f"It has rows in {t}" for t in WORK if db.execute(f"select 1 from {t} where account_id = ?", (old,)).fetchone()), "")


def one(db, old: str, new: str) -> str:
    """-> '' when it is done, else why not. Call it inside a transaction."""
    if why := why_not(db, old, new):
        return why
    a, b = (dict(db.execute("select * from accounts where id = ?", (i,)).fetchone()) for i in (old, new))
    was = {"to": new, "was": a, "signals": [r[0] for r in db.execute("select id from signals where account_id = ? order by id", (old,))],
           "sheet": [r[0] for r in db.execute("select theirs from sheet_rows where tab = 'accounts' and ours = ?", (old,))]}
    for field in FILL:                                                                 # what we knew before is never changed, only empty fields are filled
        if a[field] and not b[field]:
            db.execute(f"update accounts set {field} = ? where id = ?", (a[field], new))
            db.execute("insert or ignore into facts(account_id, field, value, words, link, at) select ?, field, value, words, link, at from facts where account_id = ? and field = ?", (new, old, field))
    called = json.loads(b["aliases"] or "[]")
    if key(a["name"]) not in {key(x) for x in [b["name"], *called]}:
        db.execute("update accounts set aliases = ? where id = ?", (json.dumps([*called, a["name"]], ensure_ascii=False), new))
    for t in MOVE:
        db.execute(f"update {t} set account_id = ? where account_id = ?", (new, old))
    db.execute("insert or ignore into places(account_id, kind, address, source_id, at) select ?, kind, address, source_id, at from places where account_id = ?", (new, old))
    db.execute("insert or ignore into sheet_rows(tab, ours, theirs, state, at) select tab, ?, theirs, state, at from sheet_rows where tab = 'accounts' and ours = ?", (new, old))          # only when the other one has no row in the Google Sheet
    db.execute("delete from sheet_rows where tab = 'accounts' and ours = ?", (old,))
    db.execute("delete from signal_topics where topic_id in (select id from topics where account_id = ?)", (old,))
    db.execute("delete from same_company where account_id = ? or other_id = ?", (old, old))
    for t in (*AGAIN, "places", "facts"):
        db.execute(f"delete from {t} where account_id = ?", (old,))
    db.execute("delete from accounts where id = ?", (old,))
    db.execute("delete from touched where account_id = ?", (old,))                    # the rows above left a note about it
    db.execute("insert into touched(account_id) values ('*') on conflict (account_id) do update set n = touched.n + 1")
    db.execute("insert into history(account_id, what, row_id, field, was, now, who) values (?, 'accounts', ?, 'joined', ?, ?, ?)", (new, new, a["name"], b["name"], getattr(db, "who", "")))
    db.execute("insert into settings(name, value) values (?, ?) on conflict (name) do update set value = excluded.value", (f"joined {old}", json.dumps(was, ensure_ascii=False, default=str)))
    return ""


def twin(a: dict, idx: Accounts) -> str:
    """The entry that is the same company for sure, or ''. Sure means: the same name without the legal form, and the same country. Or the same website, which nobody else has, and one name begins with the other: many offices share one address, and half of their words. A name alone, or in another country, is for a person to say."""
    m = match({"company": a["name"], "country": a["country"] or "", "link": ""}, idx)
    if m["account"] and m["sure"] == "certain":
        return m["account"]["id"]
    same = idx.by_domain.get(domain(a["website"] or ""), []) if a["website"] else []
    begins = lambda x, y: x == y or min(len(x), len(y)) >= 4 and (x.startswith(y) or y.startswith(x))
    if len(same) == 1 and legal(a["name"], same[0]["country"] or "", Accounts(same)):                 # 'Hans Farrow Maschinenbau GmbH' with the website of Farrow
        return same[0]["id"]
    return same[0]["id"] if len(same) == 1 and any(begins(x, y) for x in names(a["name"]) for y in names(same[0]["name"])) else ""


def auto(db) -> dict:
    """In every run: an entry of the Searcher that turns out to be a company we know goes into it. Of two entries of the Searcher the older one stays. What somebody has worked with is never touched, those pairs share their people (engine/same.py)."""
    n, all_ = collections.Counter(), [{**dict(r), "aliases": json.loads(r["aliases"] or "[]")} for r in db.execute("select * from accounts order by id").fetchall()]
    young = [a for a in all_ if a["origin"] == "found by the Searcher"]
    idx = Accounts([a for a in all_ if a["origin"] != "found by the Searcher"])
    for a in young:                                                                    # the older ones are in the index already when a younger one is looked at
        to = twin(a, idx)
        if to:
            with db:
                why = one(db, a["id"], to)
            n["companies joined" if not why else "left alone, somebody works with it"] += 1
            if not why:
                continue
        idx.add(a)
    return dict(n)
