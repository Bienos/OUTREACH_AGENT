"""The messages for one person: what the writer may know, and the rules that every text has to pass. The same rules count for the writer and for what Pat changes."""
import collections
import datetime as dt
import json
import pathlib
import re

from . import enrich, outreach, people, score
from .text import plain

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "messages.json").read_text())
BOXES = {k: g for g, c in json.loads((pathlib.Path(__file__).parent.parent / "config" / "lemlist.json").read_text())["campaigns"].items() for k in c["kinds"]}          # kind of signal -> campaign box
PLAN = json.loads((pathlib.Path(__file__).parent.parent / "config" / "campaigns.json").read_text())
FIELDS = CFG["email_fields"] + CFG["linkedin_fields"]
NEVER, AVOID = ([(re.compile(p, re.I), say) for p, say in CFG[k]] for k in ("never", "avoid"))
DOUBLE, SECOND = (re.compile(CFG["one_ask"][k], re.I) for k in ("double", "second"))
TWO_ASKS = "asks for two things. One question is enough"
GREETING = re.compile(r"^\s*(hi|hello|dear|hej|hallo|dzień dobry|guten tag)\b", re.I)
GOODBYE = re.compile(r"(best|best regards|kind regards|regards|thanks|cheers|pozdrawiam|z poważaniem),?\s*(pat\w*)?\s*$", re.I)


def route(person: dict, country: str) -> str:
    """-> email | linkedin | '' . The person's own country decides, and without one there is no email."""
    where = person.get("country") or ""
    if person.get("email") and person.get("email_state") == "Verified" and where in enrich.CFG["email_first"]:
        return "email"
    return "linkedin" if person.get("linkedin") else ""


def ways(person: dict, country: str) -> list[str]:
    """What Pat can choose for this person, the fullest first. Email only where we may send one."""
    link = bool(person.get("linkedin"))
    if route(person, country) == "email":
        return ["both", "email", "linkedin"] if link else ["email"]
    return ["linkedin"] if link else []


def play(kind: str, team: str) -> dict:
    """How Pat writes about this kind of reason. Purchasing has its own way, because they choose suppliers and not software."""
    return CFG["plays"]["supplier" if team == "Procurement & Vendor Management" else BOXES[kind]]


def way_of(c: dict) -> str:
    """The way of a case. Texts from before there was a choice have none, and they were made for everything possible."""
    return c.get("way") or ("both" if c.get("route") == "email" else "linkedin")


def needed(c: dict) -> list[str]:
    """The texts that this way uses."""
    way = way_of(c)
    return [f for f in FIELDS if f == "callLine" or (way != "linkedin" and c.get("route") == "email" and f in CFG["email_fields"]) or (way != "email" and f in CFG["linkedin_fields"])]


def columns(way: str) -> tuple[str, str]:
    """-> what stands in the columns route and linkedin of the table 'messages'"""
    return "linkedin" if way == "linkedin" else "email", "left" if way == "email" else ""


def way_now(db, account: str, person: str) -> str:
    """What was chosen for this person, or everything that is possible."""
    r = db.execute("select way from ways where account_id = ? and person = ?", (account, person)).fetchone()
    if r:
        return r[0]
    r = db.execute("select line from outreach where account_id = ? and person = ?", (account, person)).fetchone()
    line = json.loads(r[0]) if r else {}
    return next(iter(ways(line["person"], line["country"])), "") if line.get("person") else ""


def _fact(s: dict) -> dict:
    d = score.day(s["date"])
    return {"kind": s["short"], "text": s["text"], "exact_words": s["words"], "more": s["body"][:1200], "from_profile": s["proof"] == "LinkedIn profile", "reported_on": f"{d.day} {d:%B %Y}" if d else "", "link": s["link"]}


def case(w: dict) -> dict | None:
    """Everything the writer may use. w: from company.work_out. None when the line is not Ready or nobody can be reached."""
    line, best = w["line"], w["best"]
    if not line or line["state"] != "Ready" or not line["person"] or not best:
        return None
    p, a = line["person"], w["account"]
    way = route(p, line["country"])
    if not way:
        return None
    can = ways(p, line["country"])
    main, support = outreach.usable(w["now"])
    more = [s for s in sorted(main + support, key=lambda s: s["date"], reverse=True) if s["id"] != best["id"] and s["proof"] == "Page opened" and s["text"] != best["text"]]
    first, _, last = p["name"].partition(" ")
    team = p["team"] or people.team(p["title"])
    return {"account_id": a["id"], "person_id": p["contact_id"], "signal_id": best["id"], "kind": w["kind"], "team": team, "route": way, "way": w["way"] if w.get("way") in can else can[0], "language": "Polish" if p["country"] in CFG["polish_in"] else "English",
            "company": a["name"], "sector": a["sector"] or "", "country": a["country"] or "", "person": {"first": first, "last": last, "title": p["title"], "country": p["country"]}, "position": CFG["positions"].get(team, ""), "play": play(w["kind"], team),
            "facts": [_fact(s) for s in [best, *more][:CFG["facts"]]], "offer": line["offer"], "ask": line["ask"], "careful": line["watch"], "proof": CFG["proof"]}


def _all_words(c: dict) -> str:
    f = " ".join(" ".join(x[k] for k in ("text", "exact_words", "more", "reported_on")) for x in c["facts"])
    return " ".join([f, c["company"], c["sector"], c["country"], *c["person"].values(), c["offer"], c["ask"], (c.get("play") or {}).get("we", ""), *c["proof"], CFG["known_words"]])


def words(text: str) -> int:
    return len(re.findall(r"[\w'’&/-]+", text))


def _other_ending(name: str, have: str) -> bool:
    """Polish changes the end of a name: Marta, Marto. Bank, Banku. Wierzbowy, Wierzbowego. The start has to stay the same."""
    return any(len(name) - cut >= least and re.search(rf"\b{re.escape(name[:-cut])}\w{{0,3}}\b", have) for cut, least in ((1, 3), (2, 4), (3, 5)))


def unknown_names(text: str, known: str, polish: bool = False) -> list[str]:
    """Names and numbers in a text that the facts do not hold."""
    have = plain(known)
    out = [n for n in re.findall(r"\d[\d.,]*", text) if not re.search(rf"(?<!\d){re.escape(n.rstrip('.,'))}(?!\d)", known)]
    for sentence in re.split(r"(?<=[.?!:])\s+|\n+", text):
        for w in re.findall(r"(?<=\s)[^\W\d_][\w&-]*", sentence):                     # the first word of a sentence always has a capital
            bare = plain(re.sub(r"['’]s$", "", w))
            if w[0].isupper() and len(w) > 1 and bare not in have and not (len(bare) > 5 and bare[:-2] in have) and not (polish and _other_ending(bare, have)):
                out.append(w)
    return list(dict.fromkeys(out))


def two_asks(text: str) -> bool:
    """One message, one thing to answer: no second question, none hidden behind an 'or', and no other request next to it."""
    return text.count("?") > 1 or bool(DOUBLE.search(text)) or ("?" in text and bool(SECOND.search(text)))


def check(fields: dict, c: dict) -> dict:
    """-> {'stop': [...], 'look': [...]}. stop: may not be approved. look: Pat should read it."""
    stop, look, known = [], [], _all_words(c)
    need = needed(c)
    for f in FIELDS:
        t, name = (fields.get(f) or "").strip(), CFG["names"][f]
        if f not in need:
            if t and c["route"] != "email":                                        # a text that this way does not use may stay, but no email where none is allowed
                stop.append(f"{name}: no email to this person, so it has to stay empty")
            continue
        if not t:
            stop.append(f"{name}: is empty")
            continue
        stop += [f"{name}: {say}" for p, say in NEVER if p.search(t)]
        look += [f"{name}: {say}" for p, say in AVOID if p.search(t)]
        low, high = CFG["words"].get(f, (0, 999))
        n = words(t)
        if not low <= n <= high:
            look.append(f"{name}: {n} words, it should have {low} to {high}")
        if two_asks(t) and f != "callLine":
            look.append(f"{name}: {TWO_ASKS}")
        if f.startswith("sigBody"):
            if GREETING.search(t) or GOODBYE.search(t):
                look.append(f"{name}: lemlist adds the greeting and the name, so leave them out")
            if "?" not in t:
                look.append(f"{name}: no question")
        if strange := unknown_names(t, known, c.get("language") == "Polish"):
            look.append(f"{name}: not in our facts: {', '.join(strange[:5])}")
    if "sigBody1" in need and "codest" not in (fields.get("sigBody1") or "").lower():
        look.append("Email 1: does not say who we are")
    asked = collections.defaultdict(list)
    for f in need:
        t = (fields.get(f) or "").strip()
        if f == "sigBody1" and t:
            first = re.split(r"\n\s*\n", t)[0]
            if "codest" in first.lower() or "?" in first:
                look.append("Email 1: the first paragraph has to be about them, without a question or our name")
        if f != "callLine":
            for q in re.findall(r"[^.?!\n]+\?", t):
                asked[plain(q).strip()].append(CFG["names"][f])
    look += [f"The same question stands in {' and '.join(names)}" for names in asked.values() if len(names) > 1]
    return {"stop": stop, "look": look}


def copied(uses: list[dict], c: dict) -> list[str]:
    """What the texts rest on. Words that are not really in the facts are a problem."""
    squash = lambda s: "".join(x for x in plain(s) if x.isalnum())
    have = squash(" ".join(" ".join(x[k] for k in ("text", "exact_words", "more")) for x in c["facts"]))
    bad = [u["words"] for u in uses if len(squash(u["words"])) < 8 or squash(u["words"]) not in have]
    return (["The writer named no fact"] if not uses else []) + [f"Not in the source: “{b[:120]}”" for b in bad]


def html(text: str) -> str:
    """The form that the lemlist template expects."""
    t = text.strip().replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"\n", "<br>", re.sub(r"\n\s*\n", "<br><br>", t))


def too_old(made_at: str, today: dt.date) -> bool:
    d = score.day(str(made_at)[:10])
    return not d or (today - d).days > CFG["expires_days"]
