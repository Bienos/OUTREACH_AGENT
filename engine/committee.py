"""Who has a say when a company buys: five roles, filled by the rules in config/committee.json. What Pat chose always wins."""
import json
import pathlib
import re

from . import people

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "committee.json").read_text())
ROLES = CFG["roles"]
NEVER = re.compile(CFG["never"], re.I)


def _place(role: dict, p: dict, sector: str) -> int | None:
    """How well the job title fits the role: 0 is best, None does not fit."""
    title = p.get("title", "")
    if not title or NEVER.search(title) or (role["id"] != "budget" and people.NEVER.search(title)):
        return None
    team = people.team(title, p.get("team", ""))
    if role.get("team") and team != role["team"]:
        return None
    if role["id"] == "suppliers" and not people.fits_topic(title, team, sector, "", "outside")[0]:                  # buys steel, not software
        return None
    if role["id"] == "shapes" and re.search(people.CFG["not_software_engineering"], title, re.I):
        return None
    return next((n for n, rx in enumerate(role["titles"]) if re.search(rx, title, re.I)), None)


def places(p: dict, sector: str = "") -> dict[str, int]:
    """{role: how well the job title fits, 0 is best}. The role with the problem has no titles, it follows config/people.json."""
    return {r["id"]: n for r in ROLES if r.get("titles") for n in [_place(r, p, sector)] if n is not None}


def sure(p: dict) -> str:
    return "Set by Pat" if p.get("by_pat") else "Named in a signal" if p.get("from_signal") == "In the signal" else ("Found on a web page" if p["found"].startswith("a web") else "Found by the people search") if p.get("found") else "Chosen by job title"


def seats(candidates: list[dict], first: dict | None, picks: list[dict], country: str = "", sector: str = "", kind: str = "", others: list[str] = ()) -> list[dict]:
    """candidates: everyone we know there, with id and 'stop' (True: never write to this person). picks: Pat's rows of the table 'committee'. others: who else could have the problem, the best first.
    -> the five roles in the order of the config, each with its people. An empty role says which title to look for. more: others with the same kind of position, for companies with several of them."""
    left = {p["person"] for p in picks if p["state"] == "left"}
    known, seen = [], set()
    for c in candidates:
        if c["id"] not in left and c["id"] not in seen and not seen.add(c["id"]):
            known.append(c)
    by_id = {c["id"]: c for c in known}
    out, problem = [], None
    for role in sorted(ROLES, key=lambda r: r["id"] == "shapes"):                                                     # last, because it leaves out the person with the problem
        out_of_it = {p["person"] for p in picks if p["role"] == role["id"] and p["state"] == "out"}
        chosen = [{**by_id[p["person"]], "by_pat": True} for p in picks if p["role"] == role["id"] and p["state"] == "in" and p["person"] in by_id]
        have = {c["id"] for c in chosen}
        free = [c for c in known if c["id"] not in out_of_it | have]
        if role["id"] == "problem":
            rules = [c for c in free if first and c["id"] == first["id"]] + [c for i in others for c in free if c["id"] == i and not (first and i == first["id"])]
            if not first:
                rules = []
        else:
            rated = [(n, bool(c.get("stop")), bool(country and c.get("country") and c["country"] != country), not (c.get("linkedin") or c.get("email")), c["title"], c["id"], c) for c in free for n in [_place(role, c, sector)] if n is not None]
            rules = [r[-1] for r in sorted(rated, key=lambda r: r[:-1]) if not (role["id"] == "shapes" and problem and r[-1]["id"] == problem["id"])]
        there = (chosen + rules)[:max(role["max"], len(chosen))]
        more = [c for c in (chosen + rules)[len(there):] if not c.get("stop") and (role["id"] == "shapes" or people.level(c["title"], c.get("level", "")))]      # the same kind of position, and not everybody whose job title holds the word
        if role["id"] == "problem" and there:
            problem = there[0]
        out.append({"id": role["id"], "name": role["name"], "does": role["does"], "look_for": role.get("look_for_kind", {}).get(kind) or role["look_for"], "people": [{**p, "sure": sure(p)} for p in there], "said": len(chosen), "more": more})
    sit = {p["id"] for s in out for p in s["people"]}
    for s in out:
        s["more"] = [{**p, "sure": sure(p)} for p in s["more"] if p["id"] not in sit]
    return sorted(out, key=lambda s: [r["id"] for r in ROLES].index(s["id"]))
