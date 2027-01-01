"""Who do we write to? Points for team, level, country and how we can reach them. The second person comes from another team."""
import json
import pathlib
import re

from .text import key

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "people.json").read_text())
NEVER = re.compile(CFG["never_titles"], re.I)
TEAM = [("Procurement & Vendor Management", r"procure|sourcing|purchas|vendor|supplier|einkauf|beschaffung|ink[oö]p|indk[oø]b|innkj[oø]p|zakup|hankinta"),
        ("C-Level Technology", r"\b(cto|cio|cdo|caio|cpto|ciso)\b|chief (technology|information|digital|data|ai|product and technology|artificial|transformation|architect)|it-chef|it-direktor|dyrektor it|head of it\b|it director"),
        ("AI, Data & Cloud", r"\b(ai|data|analytics|machine learning|cloud|ml)\b"),
        ("Engineering Leadership", r"engineering|software|(web|app|application|system|it|digital|product) development|developer|entwicklung|architect|platform|technology|technical|devops|qa\b|quality"),
        ("Digital Transformation", r"transformation|digital|change|programme|program\b|integration"),
        ("IT Delivery & Operations", r"\bit\b|delivery|operations|infrastructure|systems|service"),
        ("Product Leadership", r"product|produkt"),
        ("Security, Risk & Compliance", r"security|risk|compliance")]


def team(title: str, given: str = "") -> str:
    if given in CFG["why_team"]:
        return given
    for name, rx in TEAM:
        if re.search(rx, title or "", re.I):
            return name
    return ""


def level(title: str, given: str = "") -> str:
    if given in CFG["level_points"]:
        return given
    t = (title or "").lower()
    for name, rx in (("C-Level", r"\bchief\b|\bc[tidp]o\b|\bcaio\b|\bcpto\b"), ("VP", r"\bvp\b|vice president"), ("Director", r"director|direktor|dyrektor"), ("Head", r"head|(?<!projekt)(?<!team)(?<!project )leiter|chef\b|lead of"), ("Lead", r"\blead\b"), ("Manager", r"manager")):
        if re.search(rx, t):
            return name
    return ""


def rate(person: dict, kind: str, signal_country: str, company_people) -> dict | None:
    """None when we would never write to this person."""
    title = person.get("title", "")
    last = [w for w in re.split(r"[\s,]+", person.get("last", "")) if w and not re.match(CFG["credentials"], w, re.I)]
    mine = person.get("by_pat")                                   # Pat put this person there: the rules may not throw them out
    if not mine and (not title or NEVER.search(title) or not last or len(last[-1].strip(".")) < 2):
        return None
    t, lv = team(title, person.get("team", "")), level(title, person.get("level", ""))
    named = person.get("from_signal") == "In the signal"
    levels = CFG["level_points_big"] if (company_people or 0) >= CFG["big_company"] else CFG["level_points"]
    p = CFG["team_points"][kind].get(t, 3 if person.get("from_signal") else 0) + levels.get(lv, 0)
    if not mine and not person.get("from_signal") and (p < 8 or lv not in CFG["own_pick_levels"]):
        return None
    p += {"In the signal": 7, "Good match": 4, "Named in another signal": 1, "Weak match, check first": -4}.get(person.get("from_signal", ""), 0)
    pc = person.get("country", "")
    if pc and signal_country:
        p += 2 if pc == signal_country else -5
    ways = 0
    if person.get("linkedin"):
        ways += 3
    if person.get("email"):
        ways += {"Verified": 6, "Unverified": 2}.get(person.get("email_state", ""), 0)
    total = max(0, min(30, round(p + ways)))
    return {**person, "team": t, "level": lv, "points": total, "named": named}


def could(person: dict) -> bool:
    """Somebody whom the rules could pick for some reason: high enough, not a job we never write to, and allowed."""
    return person.get("may_write") != "no" and bool(person.get("title")) and not NEVER.search(person["title"]) and level(person["title"], person.get("level", "")) in CFG["own_pick_levels"]


def fits_topic(title: str, team_name: str, sector: str, text: str, kind: str) -> tuple[bool, int]:
    """-> (could lead this work, points). 'Head of Engineering' at a factory builds machines, and a purchasing head for steel doesn't buy software."""
    has = lambda rx, s: re.search(rx, s or "", re.I) is not None
    if team_name == "Procurement & Vendor Management":
        return not has(CFG["goods_buying"], title) or has(CFG["goods_buying_ok"], title), 0
    if has(CFG["not_software_engineering"], title):
        return False, 0
    if has(CFG["security_titles"], title) and not has(CFG["security_words"], text):
        return False, 0
    if team_name == "Product Leadership" and has(r"insur|bank", sector) and not has(r"digital|software|platform|tech", title):       # there 'product' means a policy or a loan
        return False, 0
    if team_name.startswith(("Engineering", "C-Level", "Product")) and not has(CFG["software_sectors"], sector) and not has(CFG["software_words"], title) and not has(r"\bc(t|i|d|pt)o\b|chief", title):
        return False, 0
    for in_title, in_text in CFG["side_topics"]:
        if has(in_title, title) and not has(in_text, text) and not (kind == "ai" and "ai" in in_title):
            return True, CFG["side_topic_points"]
    return True, 0


def source(found: str) -> str:
    """Where a person comes from, as the screens say it. Which service we search is not for the screens."""
    return "the people search" if found.startswith("lemlist") else found


def why(person: dict, kind: str = "") -> str:
    """Only what we know: words from the signal sheet, or the job title and what that team does."""
    if person.get("why"):
        return person["why"]
    chosen = "Set by Pat" if person.get("by_pat") else f"Chosen by job title from {source(person.get('found') or '') or 'your lead database'}"
    line = CFG["why_team"].get(person.get("team", ""), "")
    since = f" In this job since {person['since']}." if person.get("since") else ""
    return f"{line} {CFG['why_kind'].get(kind, '')}{since} {chosen}.".strip()


def ranked(candidates: list[dict], kind: str, signal_country: str, company_people, signal_id: str = "", sector: str = "", text: str = "") -> list[dict]:
    """Everyone we could write to about this signal, the best first, each person once."""
    seen, rated = set(), []
    for c in candidates:
        if c.get("from_signal") in ("In the signal", "Good match") and c.get("for") != signal_id:
            c = {**c, "from_signal": "Named in another signal", "why": ""}
        k = key(c.get("first", "") + c.get("last", ""))
        r = rate(c, kind, signal_country, company_people)
        if r and not r["named"] and not r.get("by_pat"):
            ok, extra = fits_topic(r["title"], r["team"], sector, text, kind)
            r = {**r, "points": max(0, r["points"] + extra)} if ok else None
        if r and k:
            rated.append((k, {**r, "stays": str(signal_id) in c.get("kept", ()) and r["points"] >= CFG["min_points_first"]}))
    rated.sort(key=lambda kr: (not kr[1].get("by_pat"), not kr[1]["stays"], -kr[1]["points"], kr[1].get("title", "")))
    return [r for k, r in rated if not (k in seen or seen.add(k))]


def choose(*ask) -> tuple[dict | None, dict | None]:
    """The first one, and a second from another team. The questions are those of 'ranked'."""
    return pick(ranked(*ask))


def pick(rated: list[dict]) -> tuple[dict | None, dict | None]:
    if not rated:
        return None, None
    first = rated[0]
    if first["points"] < CFG["min_points_first"] and not first["named"] and not first.get("by_pat"):
        return None, None
    rest = [r for r in rated[1:] if r["team"] != first["team"] and r["points"] >= 9 and r["level"] in CFG["own_pick_levels"]]
    second = next((r for r in rest if r["team"] == "Procurement & Vendor Management"), rest[0] if rest else None)
    return first, second
