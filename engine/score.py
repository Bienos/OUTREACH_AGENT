"""Opportunity score, 0 to 100: reason to talk (50), fits us (20), right person (30). Every part comes with its own sentence."""
import datetime as dt
import json
import pathlib
import re

from .text import day

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "scoring.json").read_text())
PROFILE = "LinkedIn profile"                                                         # what stands there as the people search has it (agents/chiefs.py). Nobody opened the page, so it counts a little less, and the texts don't quote it


def kind(signal: dict) -> tuple[str, int]:
    known = CFG["signals"].get(signal.get("short", ""))
    if known:
        return known[0], known[1]
    for words, k, points in CFG["words"]:
        if re.search(words, signal.get("short", ""), re.I):
            return k, points
    k, points = CFG["category_default"].get(signal.get("category", ""), ["product", 10])
    return k, points


def first_seen(reader: str, saved_at: str, hours: int | None, own_page: bool = False) -> str:
    """For news on a page that says no date: the last visit before it stood there, so the news is not older than this. It is never shown as the date of the news and never gets into a text.
    Only for pages and feeds, where the first visit counts nothing without a date. '' for everything else."""
    d = day(str(saved_at)[:10]) if reader in ("page", "rss", "roundup") else None
    return (d - dt.timedelta(days=-(-max(hours or 24, CFG["quiet_hours"] if own_page else 0) // 24))).isoformat() if d else ""


def points(signal: dict, today) -> dict:
    k, base = kind(signal)
    proof = CFG["proof"].get(signal.get("proof", ""), 0.65)
    d = max(filter(None, (day(signal.get("open", "")), day(signal.get("date", "")))), default=None) or day(signal.get("seen", ""))          # open: the adverts stood there on that day
    age = max((today - d).days, 0) if d else None
    half = CFG["kinds"][k]["half_life_days"]
    full = CFG["kinds"][k].get("fresh_days", 14)                       # so long a reason counts in full. A new chief looks around for about three months before they choose somebody
    fresh = 0.4 if age is None else 1.0 if age <= full else max(0.2, 0.5 ** ((age - full) / half))
    grade = (signal.get("grade") or 10) / 10                                                # what the AI says about the strength of a change in an advert. Without one it counts in full
    return {"kind": k, "base": base, "proof": proof, "fresh": round(fresh, 2), "age": age, "points": round(base * proof * fresh * grade, 1), "opened": round(base * fresh * grade, 1)}


def reason(signals: list[dict], today) -> dict:
    """Best signal, plus a little for other kinds of reason at the same company. The best one is the one we write about."""
    scored = sorted(({**points(s, today), "signal": s} for s in signals), key=lambda x: -x["points"])
    if not scored:
        return {"points": 0, "best": None, "others": [], "added": [], "say": "No usable signal."}
    best, kinds, extra, others = scored[0], {scored[0]["kind"]}, 0, []
    added = []
    for s in scored[1:]:
        if s["kind"] not in kinds and s["points"] >= 6 and len(kinds) < 3:
            more = CFG["more_signals"]["second_kind" if len(kinds) == 1 else "third_kind"]
            extra += more
            added.append({"signal": s["signal"], "points": more})
            kinds.add(s["kind"])
        others.append(s)
    total = min(CFG["max"]["reason"], round(best["points"] + extra))
    age = best["age"]
    when = "no date" if age is None else "today" if age == 0 else f"{age} day{'s' if age != 1 else ''} old"
    if age is not None and not best["signal"].get("date"):
        when = f"no date, first seen in the last {max(age, 1)} day{'s' if age > 1 else ''}"
    if (best["signal"].get("open") or "") > (best["signal"].get("date") or ""):
        when = "still open today" if age == 0 else f"still open {age} day{'s' if age != 1 else ''} ago"
    say = f"{best['signal'].get('short') or best['signal'].get('category')}, {when}, {best['signal'].get('proof', '').lower().replace('linkedin', 'LinkedIn') or 'not opened yet'}"
    if extra:
        say += f". {len(kinds)} different reasons"
    return {"points": total, "best": best, "others": others, "added": added, "say": say + "."}


def fit(verdict: str, why: str, people) -> dict:
    p = {"yes": 14, "check": 7, "low": 4, "unknown": 4, "no": 0}[verdict]
    if verdict in ("yes", "check") and people:
        p += 6 if 500 <= people <= 20000 else 3
    return {"points": min(p, CFG["max"]["fit"]), "say": why}


def band(total: int) -> str:
    return "Start first" if total >= CFG["bands"]["first"] else "Start next" if total >= CFG["bands"]["next"] else "Later"
