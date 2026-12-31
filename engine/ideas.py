"""Campaigns from Pat's own words: what a plan may hold, who fits it, and who can be taken. The AI that makes the plan is in agents/planner.py.
An idea says what we offer and to whom. It never replaces the reason: only companies that are Ready can be taken, and the rules for writing stay the same."""
import json
import pathlib
import re

from . import enrich, message, people, score

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "ideas.json").read_text())
LISTS = ("boxes", "teams", "countries", "sectors")
BOXES = json.loads((pathlib.Path(__file__).parent.parent / "config" / "lemlist.json").read_text())["campaigns"]
KIND = {v["name"]: k for k, v in score.CFG["kinds"].items()}                             # a line of Outreach holds the name of the reason, not its id
DONE = ("sending", "in lemlist", "by hand")


def sectors(lines: list[dict]) -> list[str]:
    return sorted({x.get("sector") or "" for x in lines} - {""})


def choices(lines: list[dict]) -> dict:
    """What can be chosen for 'who'. Everything else would find nobody."""
    return {"boxes": {k: v["name"] for k, v in BOXES.items()}, "teams": list(message.CFG["readers"]), "countries": sorted(enrich.COUNTRIES), "sectors": sectors(lines)}


def _number(x) -> int | None:
    n = re.sub(r"[\s,.]", "", str(x or ""))
    return int(n) if n.isascii() and n.isdigit() and 0 < int(n) < 10_000_000 else None


def clean(p: dict, can: dict) -> dict:
    """A plan from the AI or from the page -> only what we know and only as long as it may be. An empty list means that everybody counts."""
    text = lambda x, n: re.sub(r"[ \t]+", " ", str(x or "")).strip()[:CFG["lengths"][n]]
    many = lambda k: p.get(k) if isinstance(p.get(k), list) else []
    low, high = _number(p.get("people_from")), _number(p.get("people_to"))
    return {"name": text(p.get("name"), "name"), "why": text(p.get("why"), "why"), "we": text(p.get("we"), "we"), "jobs_like": [t for x in many("jobs_like") if (t := text(x, "job"))][:2], "avoid": [t for x in many("avoid") if (t := text(x, "avoid"))][:6],
            **{k: [x for x in dict.fromkeys(map(str, many(k))) if x in can[k]] for k in LISTS}, "people_from": low, "people_to": high if not (low and high) or high >= low else None}


def check(p: dict) -> dict:
    """-> {'stop': [...], 'look': [...]}. The same words are forbidden here as in the messages, or every text would be held back later."""
    parts = {"What we offer": p["we"], "The thought": p["why"], **{f"Example {n}": t for n, t in enumerate(p["jobs_like"], 1)}}
    stop = [f"{k} is empty" for k, v in (("The name", p["name"]), ("What we offer", p["we"])) if not v]
    stop += [f"{k}: {say}" for k, t in parts.items() for rx, say in message.NEVER if rx.search(t)]
    return {"stop": stop, "look": [f"{k}: {say}" for k, t in parts.items() for rx, say in message.AVOID if rx.search(t)] + ([] if p["jobs_like"] else ["No example of a small job. The texts get better with one"])}


def new_numbers(p: dict, words: str) -> list[str]:
    """Numbers in the plan that Pat did not say. The size of the companies stands apart, he sees it as a filter."""
    return sorted({n.rstrip(".,") for t in (p["why"], p["we"], *p["jobs_like"]) for n in re.findall(r"\d[\d.,]*", t)} - {n.rstrip(".,") for n in re.findall(r"\d[\d.,]*", words)})


def fits(p: dict, line: dict) -> bool:
    """Does the plan mean this company and this person? What we don't know does not count as a yes."""
    who, size = line.get("person") or {}, line.get("people")
    return (not p["boxes"] or message.BOXES.get(KIND.get(line.get("kind", ""), "")) in p["boxes"]) and (not p["teams"] or (who.get("team") or people.team(who.get("title", ""))) in p["teams"]) \
        and (not p["countries"] or line.get("country") in p["countries"]) and (not p["sectors"] or line.get("sector") in p["sectors"]) \
        and (not p["people_from"] or bool(size) and size >= p["people_from"]) and (not p["people_to"] or bool(size) and size <= p["people_to"])


def held(line: dict, decision: dict | None, texts: list[dict], inside: dict | None, idea: int) -> str:
    """Why this person can't be taken, or ''. A Skip, a Later and what Pat wrote himself always win. texts: this company's, each with 'changed' and 'waits'"""
    who = (line.get("person") or {}).get("contact_id", "")
    if line["state"] != "Ready" or not who:
        return "Not ready"
    if inside and inside["person"] == who:
        return "Already in this campaign" if inside["idea_id"] == idea else "In another campaign of yours"
    if decision and decision["person"] == who and decision["decision"] in ("skip", "later"):
        return "You said Skip or Later"
    for m in texts:
        if m["person"] == who and m["state"] in DONE:
            return "Already written to"
        if m["person"] == who and m["state"] != "old":
            if m["changed"]:
                return "You changed the texts yourself"
            if m["state"] == "approved" and m["route"] == "email" and not m["waits"] and not m.get("no_mail"):
                return "On the way to lemlist"
    return ""


def of(db, account: str) -> dict | None:
    """The campaign that this company was put into: its number, the person and the plan."""
    r = db.execute("select p.idea_id, p.person, i.plan from idea_people p join ideas i on i.id = p.idea_id where p.account_id = ?", (account,)).fetchone()
    return {"id": r["idea_id"], "person": r["person"], **{k: v for k, v in json.loads(r["plan"]).items() if k in ("name", "why", "we", "jobs_like", "avoid")}} if r else None


def every(db) -> dict:
    """For the page: all plans, the newest first, and who is in which."""
    rows = [{"id": r["id"], "words": r["words"], "state": r["state"], "at": str(r["at"]), "plan": json.loads(r["plan"]), "asks": json.loads(r["asks"])} for r in db.execute("select * from ideas order by id desc")]
    return {"ideas": rows, "idea_people": {r["account_id"]: {"idea_id": r["idea_id"], "person": r["person"]} for r in db.execute("select account_id, idea_id, person from idea_people")}}
