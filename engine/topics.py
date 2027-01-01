"""Signals of one company that are about the same matter: the plan, the purchase and the contract are one story, not three.
What joins them is a name that both use and that stands at almost no other company, such as the name of a project, a product or a company that is bought. The same page joins them too, and job adverts that follow each other are one topic. A usual word, a place, a month and the company itself join nothing. When in doubt two signals stay apart."""
import collections
import datetime as dt
import json
import pathlib
import re

from . import score
from .text import day, key, plain

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "topics.json").read_text())
NAME = re.compile(r"(?<![\w/@.])[A-ZÄÖÜÅØŁŚŻ][\w+&]*[\w+](?:-[A-Z]\w*)*")
SMALL = re.compile(r"(?<![\w-])[a-zäöüåøłśż][\w-]{2,}")
PLACE, ADVERTS = re.compile(CFG["place"], re.I), re.compile(CFG["adverts"])


def names(title: str) -> dict[str, str]:
    """{name in small letters: as it is written}"""
    return {plain(m[0]): m[0] for m in NAME.finditer(title or "") if len(m[0]) > 2 and not m[0].isdigit()}


def _usual(signals: list[dict]) -> set[str]:
    """Words that are no name: written small somewhere, or a place somewhere."""
    small, places = collections.Counter(), set()
    for s in signals:
        small.update({plain(w) for w in SMALL.findall(s["title"])})
        places |= {plain(m[0]) for m in NAME.finditer(s["title"]) if PLACE.search(s["title"][:m.start()])}
    return {w for w, n in small.items() if n >= CFG["small"]} | places | set(CFG["not"])


def _hiring(s: dict) -> bool:
    return s["signal"] in CFG["hiring"]["signals"] or score.kind({"short": s["signal"]})[0] in CFG["hiring"]["kinds"] or bool(ADVERTS.match(s["title"]))


def _words(ids: list[int], by: dict, shared: list[str]) -> str:
    """The name of the topic: the longest row of names that two of the signals have in common around the shared one."""
    titles, best = [by[i]["title"] for i in ids], ""
    for w in shared:
        for t in titles:
            for m in re.finditer(r"(?:[A-ZÄÖÜÅØŁŚŻ][\w&+-]*)(?:\s+[A-ZÄÖÜÅØŁŚŻ][\w&+-]*)*", t):
                parts = m[0].split()
                at = next((i for i, p in enumerate(parts) if plain(p) == w), None)
                for a in range(at + 1) if at is not None else ():
                    for b in range(at + 1, len(parts) + 1):
                        say = " ".join(parts[a:b])
                        if len(say) > len(best) and sum(say in x for x in titles) > 1:
                            best = say
    return best or max(shared, key=len)


def find(signals: list[dict], firms: dict[str, str]) -> list[dict]:
    """signals: id, account_id, signal, title, link, published, saved_at. firms: {company: name}. -> [{id, account_id, name, first, last, signals}], only topics with two signals or more"""
    usual, mine, at = _usual(signals), collections.defaultdict(list), collections.defaultdict(set)
    by, has = {s["id"]: {**s, "day": day(s["published"]) or day(str(s["saved_at"])[:10])} for s in signals}, {}
    for s in by.values():
        mine[s["account_id"]].append(s)
        own, parts = key(firms.get(s["account_id"], "")), {plain(w) for w in re.findall(r"\w+", firms.get(s["account_id"], ""))}
        has[s["id"]] = {} if _hiring(s) and ADVERTS.match(s["title"]) else {w: x for w, x in names(s["title"]).items() if w not in usual | parts and (k := key(x)) and k not in own and own not in k}
        for w in has[s["id"]]:
            at[w].add(s["account_id"])
    out = []
    for a, ones in mine.items():
        if len(ones) < 2:
            continue
        top = {s["id"]: s["id"] for s in ones}

        def root(i):
            while top[i] != i:
                i = top[i]
            return i

        def join(x, y, days):
            if x["day"] and y["day"] and abs((x["day"] - y["day"]).days) <= days and root(x["id"]) != root(y["id"]):
                low, high = sorted((root(x["id"]), root(y["id"])))
                top[high] = low
        many = collections.Counter(w for s in ones for w in has[s["id"]])
        good = {w for w, n in many.items() if n > 1 and len(at[w]) <= CFG["companies"] and not (len(ones) >= 4 and n > CFG["share"] * len(ones))}
        places = collections.defaultdict(list)
        for s in sorted(ones, key=lambda s: (s["day"] or dt.date.min, s["id"])):
            keys = [("name", w) for w in has[s["id"]] if w in good] + ([("link", s["link"])] if s["link"] else []) + ([("hiring", "")] if _hiring(s) else [])
            for k in keys:
                if places[k]:
                    join(places[k][-1], s, CFG["hiring"]["days"] if k[0] == "hiring" else CFG["days"])
                places[k].append(s)
        groups = collections.defaultdict(list)
        for s in ones:
            groups[root(s["id"])].append(s["id"])
        for i, ids in groups.items():
            if len(ids) > 1:
                shared = [w for w, _ in collections.Counter(w for j in ids for w in has[j] if w in good).most_common()]
                shared = [w for w in shared if sum(w in has[j] for j in ids) > 1]
                days = sorted(d for j in ids if (d := by[j]["day"]))
                newest = max(ids, key=lambda j: (by[j]["day"] or dt.date.min, j))
                out.append({"id": i, "account_id": a, "name": _words(ids, by, shared) if shared else CFG["hiring"]["name"] if all(_hiring(by[j]) for j in ids) else by[newest]["signal"], "first": days[0].isoformat() if days else "", "last": days[-1].isoformat() if days else "", "signals": sorted(ids)})
    return sorted(out, key=lambda t: t["id"])


def refresh(db) -> dict:
    """Works out all topics and saves what changed. The id of a topic is its oldest signal by number."""
    signals = [dict(r) for r in db.execute("select s.id, s.account_id, s.signal, s.title, coalesce(s.link, '') as link, coalesce(s.published, '') as published, s.saved_at from signals s left join signal_reviews r on r.signal_id = s.id where r.answer is null or r.answer = 'right'")]
    found = find(signals, {r[0]: r[1] for r in db.execute("select id, name from accounts")})
    was = {r["id"]: (r["account_id"], r["name"], r["first_day"], r["last_day"]) for r in db.execute("select * from topics")}
    now = {t["id"]: (t["account_id"], t["name"], t["first"], t["last"]) for t in found}
    of_was, of_now = {r[0]: r[1] for r in db.execute("select signal_id, topic_id from signal_topics")}, {i: t["id"] for t in found for i in t["signals"]}
    with db:
        db.executemany("delete from signal_topics where signal_id = ?", [(i,) for i, t in of_was.items() if of_now.get(i) != t])
        db.executemany("delete from topics where id = ?", [(i,) for i in was if i not in now])
        db.executemany("insert into topics(id, account_id, name, first_day, last_day) values (?,?,?,?,?) on conflict (id) do update set account_id = excluded.account_id, name = excluded.name, first_day = excluded.first_day, last_day = excluded.last_day", [(i, *t) for i, t in now.items() if was.get(i) != t])
        db.executemany("insert into signal_topics(signal_id, topic_id) values (?,?)", [(i, t) for i, t in of_now.items() if of_was.get(i) != t])
    return {"topics": len(now), "signals in them": len(of_now), "new or changed": sum(was.get(i) != t for i, t in now.items())}


def of(db, account_id: str) -> dict[str, dict]:
    """{signal: its topic} for one company"""
    return {str(r["signal_id"]): {"id": r["id"], "name": r["name"]} for r in db.execute("select s.signal_id, t.id, t.name from topics t join signal_topics s on s.topic_id = t.id where t.account_id = ?", (account_id,))}


def rows(db, account_id: str) -> list[dict]:
    """The topics of one company, the newest first, each with its steps in order"""
    out = {}
    for r in db.execute("select t.id, t.name, t.first_day, t.last_day, g.id as signal, g.signal as short, coalesce(nullif(g.published, ''), '') as day from topics t join signal_topics s on s.topic_id = t.id join signals g on g.id = s.signal_id where t.account_id = ? order by t.last_day desc, t.id, coalesce(nullif(g.published, ''), substr(g.saved_at, 1, 10)), g.id", (account_id,)):
        out.setdefault(r["id"], {"id": r["id"], "name": r["name"], "first": r["first_day"], "last": r["last_day"], "steps": []})["steps"].append({"id": str(r["signal"]), "short": r["short"], "date": r["day"]})
    return list(out.values())
