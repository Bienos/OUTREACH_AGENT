"""The messages for one person: what the writer may know, and the rules that every text has to pass. The same rules count for the writer and for what Pat changes."""
import collections
import datetime as dt
import json
import pathlib
import re

from . import enrich, outreach, people, score
from .text import plain

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "messages.json").read_text())
VOICE = json.loads((pathlib.Path(__file__).parent.parent / "config" / "voice.json").read_text())
BOXES = {k: g for g, c in json.loads((pathlib.Path(__file__).parent.parent / "config" / "lemlist.json").read_text())["campaigns"].items() for k in c["kinds"]}          # kind of signal -> campaign box
PLAN = json.loads((pathlib.Path(__file__).parent.parent / "config" / "campaigns.json").read_text())
FIELDS = CFG["email_fields"] + CFG["linkedin_fields"]
NEVER, AVOID = ([(re.compile(p, re.I), say) for p, say in CFG[k]] for k in ("never", "avoid"))
DOUBLE, SECOND = (re.compile(CFG["one_ask"][k], re.I) for k in ("double", "second"))
REPEATS = [(re.compile(p, re.I), most, say) for p, most, say in CFG["repeats"]]
HOLD = re.compile(json.loads((pathlib.Path(__file__).parent.parent / "config" / "approve.json").read_text())["hold"], re.I)          # what a check may say that keeps a set back
THIN = "Thin reason:"
KEPT = ("Not ", THIN)                                                                   # what only the Writer can find. It stays on the list while the texts are the same
LATER = ("liMessage2",)
TWO_ASKS = "asks for two things. One question is enough"
GREETING = re.compile(r"^\s*(hi|hello|dear|hej|hallo|dzień dobry|guten tag)\b", re.I)
GOODBYE = re.compile(r"(best|best regards|kind regards|regards|thanks|cheers|pozdrawiam|z poważaniem),?\s*(pat\w*)?\s*$", re.I)


def route(person: dict, country: str) -> str:
    """-> email | linkedin | '' . The person's own country decides, and without one there is no email. The texts are written before the address is there: Pat's own tool finds it later, and nobody goes into lemlist without one (has_address)."""
    if (person.get("country") or "") in enrich.CFG["email_first"]:
        return "email"
    return "linkedin" if person.get("linkedin") else ""


def has_address(person: dict) -> bool:
    """Only a checked address gets an email."""
    return bool(person.get("email")) and person.get("email_state") == "Verified"


WAITS_FOR_LINE = "The company is not Ready now, so these texts wait."


def on_hold(db) -> set[int]:
    """Approved texts that can't go out now: the company is not Ready any more, or another person leads. They are not counted, and nobody can send them. When the company is Ready again, they are back. Who is being written to on LinkedIn already is not on hold: the second message still comes."""
    return {r[0] for r in db.execute("""select m.id from messages m left join outreach o on o.account_id = m.account_id where m.state = 'approved' and m.sent_at = '' and m.linkedin in ('', 'helper')
      and (o.account_id is null or o.state <> 'Ready' or o.person <> m.person)""")}


def addresses(db) -> dict[str, str]:
    """{person: when their address came in, '' when it was always there} for everyone with texts and a checked address. Somebody who is known only from a signal has no row in 'people', so their line counts."""
    out = {p["contact_id"]: "" for r in db.execute("select line from outreach where person like 'signal:%'") for p in [json.loads(r[0]).get("person") or {}] if has_address(p)}
    out.update({r["id"]: str(r["at"] or "") for r in db.execute("""select p.id, f.at from people p left join found_emails f on f.person_id = p.id and lower(f.email) = lower(p.email)
      where p.email <> '' and p.email_state = 'Verified' and p.id in (select person from messages)""")})
    return out


def ways(person: dict, country: str) -> list[str]:
    """What Pat can choose for this person, the fullest first. Email only where we may send one."""
    link = bool(person.get("linkedin"))
    if route(person, country) == "email":
        return ["both", "email", "linkedin"] if link else ["email"]
    return ["linkedin"] if link else []


def play(kind: str, team: str) -> dict:
    """How Pat writes about this kind of reason. Purchasing has its own way, because they choose suppliers and not software."""
    return CFG["plays"]["supplier" if team == "Procurement & Vendor Management" else BOXES[kind]]


def reader(team: str) -> dict:
    """What to write about for this job, and what this person can answer from memory."""
    return CFG["readers"].get(team) or CFG["readers"]["C-Level Technology"]


def way_of(c: dict) -> str:
    """The way of a case. Texts from before there was a choice have none, and they were made for everything possible."""
    return c.get("way") or ("both" if c.get("route") == "email" else "linkedin")


def needed(c: dict) -> list[str]:
    """The texts that this way uses."""
    way = way_of(c)
    return [f for f in FIELDS if (way != "linkedin" and c.get("route") == "email" and f in CFG["email_fields"]) or (way != "email" and f in CFG["linkedin_fields"])]


def lacks(fields: dict, c: dict) -> list[str]:
    """The texts that somebody has to write before this set can be used."""
    return [f for f in needed(c) if not fields.get(f) and f not in LATER]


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
    return {"kind": s["short"], "text": s["text"], "exact_words": s["words"], "more": s["body"][:1200], "from_profile": s["proof"] == "LinkedIn profile", "reported_on": "" if not d else f"{d:%B %Y}" if s["proof"] == "LinkedIn profile" and s.get("own") else f"{d.day} {d:%B %Y}", "link": s["link"]}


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
    own = w.get("idea") if (w.get("idea") or {}).get("person") == p["contact_id"] else None          # Pat put this person into a campaign of his own: it decides what we offer, the rules stay
    return {"account_id": a["id"], "person_id": p["contact_id"], "signal_id": best["id"], "kind": w["kind"], "team": team, "route": way, "way": w["way"] if w.get("way") in can else can[0], "language": "Polish" if p["country"] in CFG["polish_in"] else "English",
            "company": a["name"], "sector": a["sector"] or "", "country": a["country"] or "", "person": {"first": first, "last": last, "title": p["title"], "country": p["country"]}, "reader": reader(team), "play": {k: own[k] for k in ("we", "jobs_like")} if own else play(w["kind"], team), **({"idea_id": own["id"], "campaign": {k: own[k] for k in ("name", "why", "avoid")}} if own else {}),
            "tone": CFG["countries"].get(p["country"], CFG["countries"]["default"]), "facts": [_fact(s) for s in [best, *more][:CFG["facts"]]], "offer": line["offer"], "ask": line["ask"], "careful": line["watch"], "us": CFG["us"], "gifts": CFG["gifts"], "proof": CFG["proof"], "rules": CFG["rules"], "checks": CFG["checks"]}


def fixed(c: dict) -> dict:
    """The texts that are the same for everybody, as far as this person gets them."""
    return {f: CFG["fixed"][f][c["language"]] for f in needed(c) if c.get("language") in CFG["fixed"].get(f, {})}


def _all_words(c: dict) -> str:
    f = " ".join(" ".join(x[k] for k in ("text", "exact_words", "more", "reported_on")) for x in c["facts"])
    return " ".join([f, c["company"], c["sector"], c["country"], *c["person"].values(), c["offer"], c["ask"], (c.get("play") or {}).get("we", ""), *(c.get("play") or {}).get("jobs_like", []), (c.get("campaign") or {}).get("why", ""), *c.get("us", []), *c.get("gifts", []), *(t for x in CFG["fixed"].values() for t in x.values()), *c["proof"], CFG["known_words"]])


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
    rest = re.sub(r"[^.?!\n]*\?", " ", text)                                            # the question itself may ask for a call
    return text.count("?") > 1 or bool(DOUBLE.search(text)) or ("?" in text and bool(SECOND.search(rest)))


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
        if not t and f in LATER:                                                     # sets from before 30 December 2026 have no second LinkedIn message. They are fine without it
            continue
        if not t:
            stop.append(f"{name}: is empty")
            continue
        stop += [f"{name}: {say}" for p, say in NEVER if p.search(t)]
        look += [f"{name}: {say}" for p, say in AVOID if p.search(t)]
        low, high = CFG["words"].get(f, (0, 999))
        n = words(t)
        if not low - (over := CFG["words_over"] if f.startswith("sigBody") else 0) <= n <= high + over:
            look.append(f"{name}: {n} words, it should have {low} to {high}")
        if two_asks(t):
            look.append(f"{name}: {TWO_ASKS}")
        if f.startswith("sigBody") and (GREETING.search(t) or GOODBYE.search(t)):
            look.append(f"{name}: lemlist adds the greeting and the name, so leave them out")
        if f in CFG["question_in"] and "?" not in t:
            look.append(f"{name}: no question")
        elif f in CFG["paragraphs"] and not t.endswith("?"):
            look.append(f"{name}: it has to end with the question")
        if f in CFG["paragraphs"] and not CFG["paragraphs"][f][0] <= (n := len(re.split(r"\n\s*\n", t))) <= CFG["paragraphs"][f][1]:
            look.append(f"{name}: {n} paragraph{'s' * (n > 1)}, it should have {' to '.join(map(str, dict.fromkeys(CFG['paragraphs'][f])))} with an empty line between them")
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
        for q in re.findall(r"[^.?!\n]+\?", t):
            asked[plain(q).strip()].append(CFG["names"][f])
    look += [f"The same question stands in {' and '.join(names)}" for names in asked.values() if len(names) > 1]
    same = {f for f, t in fixed(c).items() if (fields.get(f) or "").strip() == t}
    look += shapes({f: (fields.get(f) or "").strip() for f in need}, same)
    return {"stop": stop, "look": look}


def only_style(fields: dict, c: dict, problems: list[str]) -> bool:
    """Everything that a check marked is about how it sounds, and nothing about what is true. Only for sets whose facts were compared with the source: older checks stopped before that."""
    if not problems or c.get("checks", 1) < CFG["checks"]:
        return False
    r = check(fields, c)
    return not r["stop"] and all(p in r["look"] and "not in our facts" not in p for p in problems)


def serious(fields: dict, c: dict, problems: list[str]) -> bool:
    """Something in it may not go out as it is: a claim that nobody cleared, a name or number that is not in the facts, an empty text, or a no of lemlist. Everything else is a matter of taste and holds nothing back."""
    return bool(check(fields, c)["stop"]) or any(HOLD.search(p) for p in problems)


def shapes(texts: dict, same: set = frozenset()) -> list[str]:
    """Emails to one person that are all built the same way. That is how a reader sees that a machine wrote them. same: the fixed texts. They don't count for how often something is said, because the writer can't change them."""
    mails = {f: t for f, t in texts.items() if f.startswith("sigBody") and t}
    out = [f"{say} stands in {len(hit)} emails ({', '.join(CFG['names'][f] for f in hit)}). At most {most}: say it in another way or leave it out"
           for p, most, say in REPEATS if len(hit := [f for f, t in mails.items() if f not in same and p.search(t)]) > most]
    starts = collections.defaultdict(list)
    for f, t in mails.items():
        starts[" ".join(plain(t).split()[:3])].append(CFG["names"][f])
    out += [f"{' and '.join(names)} start with the same words" for names in starts.values() if len(names) > 1]
    for li in CFG["linkedin_fields"]:
        mine = {plain(s) for s in sentences(texts.get(li, ""))}
        out += [f"{CFG['names'][li]}: this sentence stands in {CFG['names'][f]} too: “{s[:80]}”" for f, t in mails.items() for s in sentences(t) if plain(s) in mine]
    return out


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.?!])\s+|\n+", text) if len(s.split()) > 2]


def hide(text: str, c: dict) -> str:
    """A text without the names of this company and this person, so that it can be compared with others or shown as an example."""
    p, company = c.get("person") or {}, c.get("company") or ""
    short = re.split(r"[ ,(]", company)[0]
    for name, say in ((company, "[company]"), (short if len(short) > 3 else "", "[company]"), (p.get("first"), "[first name]"), (p.get("last"), "[last name]")):          # 'The' alone is no name
        if name and len(name) > 1:
            more = r"(?:\s+[A-ZÅÄÖØŁŚŻ][\w&]*)*" if name is short else ""                 # 'Northmoor Bank' for 'Northmoor Bank plc'
            text = re.sub(rf"(?<!\w){re.escape(name)}{more}(?!\w)", say, text)
    return text


def said_before(fields: dict, c: dict, others: list[tuple[dict, dict]]) -> list[str]:
    """Sentences that many other people got word for word. others: (texts, case) of earlier sets."""
    rule = CFG["same"]
    keys = lambda f, x: {plain(s) for k, t in f.items() if k not in rule["skip"] for s in sentences(hide(t or "", x)) if len(s.split()) >= rule["from_words"] and "?" not in s and "codest" not in s.lower()}
    seen = collections.Counter(s for f, x in others for s in keys(f, x))
    return [f"This sentence stands in {seen[s]} other sets already: “{s[:100]}”" for s in sorted(keys(fields, c)) if seen[s] >= rule["most"]]


def copied(uses: list[dict], c: dict) -> list[str]:
    """What the texts rest on. Words that are not really in the facts are a problem."""
    squash = lambda s: "".join(x for x in plain(s) if x.isalnum())
    have = squash(" ".join(" ".join(x[k] for k in ("text", "exact_words", "more")) for x in c["facts"]) + " ".join(c.get("us", [])))
    bad = [u["words"] for u in uses if len(squash(u["words"])) < 8 or squash(u["words"]) not in have]
    return (["The writer named no fact"] if not uses else []) + [f"Not in the source: “{b[:120]}”" for b in bad]


def html(text: str) -> str:
    """The form that the lemlist template expects."""
    t = text.strip().replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"\n", "<br>", re.sub(r"\n\s*\n", "<br><br>", t))


def lasts(route: str) -> int:
    """How many days texts may wait. By hand it takes longer, and tidy in agents/writer.py takes them away at once when the reason changes."""
    return CFG["expires_days_linkedin" if route == "linkedin" else "expires_days"]


def last_day(start: str, route: str = "", address: bool = True, found: str = "") -> dt.date | None:
    """The last day on which texts that wait can still go out. Emails without an address wait as long as LinkedIn texts, and once it is found there are the usual days to press Add to lemlist."""
    d = score.day(str(start)[:10])
    if not d:
        return None
    if route != "linkedin" and address:
        d = max(d, score.day(str(found)[:10]) or d)
    return d + dt.timedelta(days=lasts(route if address else "linkedin"))


def too_old(start: str, today: dt.date, route: str = "", address: bool = True, found: str = "") -> bool:
    last = last_day(start, route, address, found)
    return not last or today > last
