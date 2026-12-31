"""What companies want, for the page Patterns: which needs, technologies and jobs come up again and again, what the companies do about them, and what grows.
'tag' looks at one signal when everything is counted, 'summary' puts the page together from the tagged signals. The words are in config/demand.json. No AI, and nothing is guessed: every number leads to the signals behind it."""
import collections
import datetime as dt
import functools
import json
import pathlib
import re

from . import score

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "demand.json").read_text())
NEEDS = {n["id"]: n for n in CFG["needs"]}
TOPICS = {f"{n['id']}.{t['id']}": {**t, "need": n["id"]} for n in CFG["needs"] for t in n["topics"]}
TECH = {name: group["name"] for group in CFG["tech"] for name in group["items"]}
HOW = [h["id"] for h in CFG["how"]]
FIELDS, _known = ("need", "topic", "role", "tech"), {}                                 # what a signal is tagged with. The page Signals filters by the same names
OUTSIDE, OPEN = "outside", ("ready", "texts")                                          # the stages of config/flow.json at which we can write to a company and did not yet



def _rule(words: str, small: bool = True) -> re.Pattern:
    """A word counts only from its beginning. Small letters on both sides are twice as fast as a search that ignores them, and the server is small."""
    return re.compile(rf"(?<!\w)(?:{re.sub(r'\\.|[^\W\d_]', lambda m: m[0] if m[0][0] == chr(92) else m[0].lower(), words) if small else words})")


_topics = {n["id"]: [(f"{n['id']}.{t['id']}", _rule(t["words"])) for t in n["topics"] if not t.get("rest")] for n in CFG["needs"]}
_rest = {n["id"]: [(f"{n['id']}.{t['id']}", _rule(t["words"])) for t in n["topics"] if t.get("rest")] for n in CFG["needs"]}
_roles = [(r["name"], _rule(r["words"])) for r in CFG["roles"]]
_tech = [(name, _rule(words, False)) for g in CFG["tech"] for name, words in g["items"].items()]
_tech_any = _rule("|".join(w for g in CFG["tech"] for w in g["items"].values()), False)
_of_signal = {s: h["id"] for h in reversed(CFG["how"]) for s in h["signals"]}
_of_kind = {k: h["id"] for h in reversed(CFG["how"]) for k in h["kinds"]}


@functools.lru_cache(8192)
def _name(company: str) -> re.Pattern | None:
    """The company's own name says nothing about what it wants: Trust Payments is not a payment project."""
    words = re.sub(r"\s+(?:plc|ltd|limited|group|gmbh|ag|se|ab|as|asa|a/s|aps|oyj?|s\.?a\.?|sp\. z o\.o\.|inc|holding|kg)\.?$", "", company.strip(), flags=re.I)
    return re.compile(rf"(?<!\w){re.escape(words)}(?!\w)", re.I) if len(words) > 2 else None


def tag(company: str, signal: str, title: str, body: str = "") -> dict:
    """What one signal is about. The headline decides. Only technologies are looked up in the text below it too, because the rest of an advert talks about everything.
    An answer is kept, because the same signals are counted again after every change in the database."""
    k = company, signal, title, body
    if k not in _known:
        if len(_known) > 40_000:
            _known.clear()
        _known[k] = _look(*k)
    return _known[k]


def remember(rows: list[dict]) -> None:
    """After a sleep the website takes over what it saved. Then it need not look for all the words again."""
    for r in rows:
        if r.get("tagged"):
            _known[r["company"], r["signal"], r["title"], r["body"]] = {x: r[x] for x in FIELDS}


def _look(company: str, signal: str, title: str, body: str) -> dict:
    own = _name(company)
    head = own.sub(" ", title) if own else title
    needs, low = [], head.lower()
    for n in _topics:
        found = [t for t, rx in _topics[n] if rx.search(low)] or [t for t, rx in _rest[n] if rx.search(low)]
        needs += found
    text = f"{head}\n{body}"
    return {"need": list(dict.fromkeys(TOPICS[t]["need"] for t in needs)), "topic": needs, "role": [r for r, rx in _roles if rx.search(low)] if signal in CFG["role_signals"] else [],
            "tech": [t for t, rx in _tech if rx.search(text)] if _tech_any.search(text) else []}


def fresh(date: str, today: dt.date) -> bool:
    """Is it in the time that the page looks at? Older signals are not tagged."""
    d = score.day(date)
    return bool(d) and 0 <= (today - d).days < CFG["days"]


def how(kind: str, signal: str) -> str:
    """What the company does about it: outside | hires | plans | does"""
    return _of_signal.get(signal) or _of_kind.get(kind, "does")


def _share(part: int, whole: int) -> float:
    return 100 * part / whole if whole else 0.0


def fair_on() -> dt.date:
    """From this day on both months were collected in the same way."""
    return dt.date.fromisoformat(CFG["fair_from"]) + dt.timedelta(days=2 * CFG["compare_days"])


def _change(now: int, before: int, all_now: int, all_before: int, fair: bool) -> dict:
    """Of 100 companies with news, how many had it lately and how many before. 'way': up | down | same | few (too few to say) | '' (the two months cannot be compared yet)"""
    a, b = _share(now, all_now), _share(before, all_before)
    few = max(now, before) < CFG["compare_least"] or min(all_now, all_before) < 5 * CFG["compare_least"]
    return {"now": round(a, 1), "before": round(b, 1), "n_now": now, "n_before": before, "way": "" if not fair else "few" if few else "same" if abs(a - b) < CFG["compare_points"] else "up" if a > b else "down"}


class _Set:
    """Companies that show one thing, and when and how."""
    def __init__(self):
        self.all, self.now, self.before, self.how = set(), set(), set(), {}

    def add(self, r: dict, age: int, what: str) -> None:
        a = r["account_id"]
        self.all.add(a)
        if age < CFG["compare_days"]:
            self.now.add(a)
        elif age < 2 * CFG["compare_days"]:
            self.before.add(a)
        if HOW.index(what) < HOW.index(self.how.get(a, HOW[-1])) or a not in self.how:
            self.how[a] = what


def summary(rows: list[dict], today: str, stages: dict[str, str], q: dict) -> dict:
    """rows: the signals as the website holds them, tagged when they are fresh. q: need, country, sector, and who=all for the companies that do not fit too."""
    day, everybody = dt.date.fromisoformat(today), q.get("who") == "all"
    fresh = [(r, (day - score.day(r["date"])).days) for r in rows if r["tagged"] and (everybody or r["fits"] in ("yes", "check"))]
    choices = {k: collections.Counter(v for _, v in {(r["account_id"], r[k]) for r, _ in fresh if r[k] and all(not q.get(o) or r[o] == q[o] for o in ("country", "sector") if o != k)}).most_common() for k in ("country", "sector")}
    fresh = [(r, age) for r, age in fresh if all(not q.get(k) or r[k] == q[k] for k in ("country", "sector"))]
    firms, needs, topics, tech, roles, long_ = _Set(), collections.defaultdict(_Set), collections.defaultdict(_Set), collections.defaultdict(_Set), collections.defaultdict(_Set), collections.defaultdict(set)
    of = collections.defaultdict(set)
    for r, age in fresh:
        what = how(r["kind"], r["signal"])
        firms.add(r, age, what)
        for x in r["topic"]:
            topics[x].add(r, age, what)
        for n in r["need"]:
            needs[n].add(r, age, what)
            of[r["account_id"]].add(n)
        for x in r["tech"]:
            tech[x].add(r, age, what)
        for x in r["role"]:
            roles[x].add(r, age, what)
            if r["signal"] == CFG["long_signal"]:
                long_[x].add(r["account_id"])
    change = lambda s: _change(len(s.now), len(s.before), len(firms.now), len(firms.before), day >= fair_on())
    stand = lambda s: {"open": sum(stages.get(a) in OPEN for a in s.all), "sent": sum(stages.get(a) in ("sent", "talk") for a in s.all), "talk": sum(stages.get(a) == "talk" for a in s.all)}
    ways = lambda s: {h: n for h, n in ((h, sum(w == h for w in s.how.values())) for h in HOW)}
    line = lambda s: {"n": len(s.all), "share": round(_share(len(s.all), len(firms.all))), "how": ways(s), **stand(s), **change(s)}
    listed = sorted(({"id": n, "name": NEEDS[n]["name"], **line(s), "topics": [TOPICS[t]["name"] for t, x in sorted(((t, len(topics[t].all)) for t in topics if TOPICS[t]["need"] == n and not TOPICS[t].get("rest")), key=lambda x: -x[1])[:3] if x]} for n, s in needs.items()), key=lambda x: (-x["n"], x["name"]))
    out = {"days": CFG["days"], "compare": CFG["compare_days"], "how": [{k: h[k] for k in ("id", "name", "say")} for h in CFG["how"]], "firms": len(firms.all), "with": len(of), "fair_on": "" if day >= fair_on() else fair_on().isoformat(), "signals": len(fresh), "choices": choices, "needs": listed,
           "tech": [{"name": g["name"], "items": sorted(({"name": t, "n": len(tech[t].all), **change(tech[t])} for t in g["items"] if t in tech), key=lambda x: -x["n"])} for g in CFG["tech"]],
           "roles": sorted(({"name": r, "n": len(s.all), "long": len(long_[r]), "outside": sum(w == OUTSIDE for w in s.how.values()), "tech": [t for t, _ in _beside(fresh, r).most_common(4)], **change(s)} for r, s in roles.items()), key=lambda x: -x["n"])}
    for k in ("sector", "country"):
        groups = collections.defaultdict(set)
        for r, _ in fresh:
            if r[k] and r[k] != "Other":
                groups[r[k]].add(r["account_id"])
        out[f"by_{k}"] = [{"name": g, "n": len(a), "share": {n: round(_share(len(a & needs[n].all), len(a))) for n in needs}} for g, a in sorted(groups.items(), key=lambda x: -len(x[1])) if len(a) >= CFG["group_companies"]][:12]
    one = q.get("need") if q.get("need") in needs else listed[0]["id"] if listed else ""
    if one:
        inside = [r for r, _ in fresh if one in r["need"]]
        near = lambda k: collections.Counter(v for _, v in {(r["account_id"], r[k]) for r in inside if r[k] and r[k] != "Other"}).most_common(5)
        words = collections.Counter(t for _, t in {(r["account_id"], t) for r in inside for t in r["tech"]}).most_common(8)
        out["one"] = {**next(x for x in listed if x["id"] == one), "offer": NEEDS[one]["offer"], "chosen": bool(q.get("need")), "sectors": near("sector"), "countries": near("country"), "tech": words,
                      "topics": sorted(({"id": t.partition(".")[2], "name": TOPICS[t]["name"], "rest": bool(TOPICS[t].get("rest")), **line(topics[t])} for t in topics if TOPICS[t]["need"] == one), key=lambda x: (x["rest"], -x["n"])),
                      "beside": [{"id": n, "name": NEEDS[n]["name"], "n": c, "share": round(_share(c, len(needs[one].all)))} for n, c in collections.Counter(n for a in needs[one].all for n in of[a] if n != one).most_common(3)],
                      "examples": _examples(inside, one, stages)}
    return out


def _beside(fresh: list, role: str) -> collections.Counter:
    """The technologies that stand in the same adverts as a job."""
    return collections.Counter(t for _, t in {(r["account_id"], t) for r, _ in fresh if role in r["role"] for t in r["tech"]})


def _examples(rows: list[dict], need: str, stages: dict) -> list[dict]:
    """The clearest signals of a need: help from outside first, then the strongest. One for each company and, as far as it goes, one for each topic."""
    out, firms, used = [], set(), set()
    rows = sorted(rows, key=lambda r: (HOW.index(how(r["kind"], r["signal"])) > 0, -r["points"], r["id"]))
    for again in (False, True):
        for r in rows:
            mine = [t for t in r["topic"] if TOPICS[t]["need"] == need]
            if len(out) < CFG["examples"] and r["account_id"] not in firms and (again or not used & set(mine)):
                firms.add(r["account_id"]); used.update(mine)
                out.append({**{k: r[k] for k in ("account_id", "company", "country", "sector", "signal", "title", "link", "date")}, "stage": stages.get(r["account_id"], "no"), "topic": TOPICS[mine[0]]["name"], "how": how(r["kind"], r["signal"])})
    return out
