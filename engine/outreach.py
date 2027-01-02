"""From a scored account to a line on the Outreach screen. One line per company: the reason, the person, what to offer, what to ask and what to watch."""
import datetime as dt
import re

from . import people, score
from .enrich import CFG as TARGET
from .enrich import COUNTRIES, institution, missing, target
from .text import brand, domain, slug

DEAD = {"Closed": "The offer or tender is closed.", "Too old": "The news is too old.", "Not our market or size": "Not our market or size."}
SUPPORT = {"Extra reason only"}
UNSEEN = "Nobody of us has opened this source, because the site does not let programs in. Open the link and read it before you send."
WEAK, OPEN = "Look for a newer or stronger reason", "Open the link and check the fact"
WATCHED = "The reason is too old or too weak now. The engine keeps watching and brings the company back with a new one."
TENDERS = {"Purchase in planning", "Open tender", "Open supplier list", "Tender, closing date not known"}
INSTITUTION = "A public institution that buys by tender. We leave these out."
PUBLIC_BUYER = "Buyer: public body."                                                   # how agents/readers.py writes it
CLOSES = re.compile(r"Closing date: (\d{4}-\d{2}-\d{2})")                          # how agents/readers.py writes it


def closed(signal: str, body: str, today) -> bool:
    """A purchase that takes no offers any more. Without a date nobody knows, so it stays."""
    m = CLOSES.search(body or "") if signal in TENDERS else None
    return bool(m) and m[1] < today.isoformat()


def usable(signals: list[dict]) -> tuple[list[dict], list[dict]]:
    """Main reasons, and reasons that only support another one."""
    main = [s for s in signals if s.get("use") not in DEAD and s.get("use") not in SUPPORT and not s.get("no_proof")]
    return main, [s for s in signals if s.get("use") in SUPPORT]


def channel(person: dict | None, country: str) -> tuple[str, str]:
    """-> (what can start now, note)"""
    if not person:
        return "", "Nobody found yet."
    mail = bool(person.get("email")) and person.get("email_state") == "Verified"
    link = bool(person.get("linkedin"))
    if mail and (person.get("country") or "") in TARGET["email_first"]:                # as in route() of engine/message.py, or a person would be Ready and get no texts
        return ("Email and LinkedIn" if link else "Email"), ""
    if link:
        return "LinkedIn", ("Email waits for your sales lead’s OK." if mail else "Email address still to find." if not person.get("email") else "Email address still to check.")
    if mail:
        return "", "Email waits for your sales lead’s OK, and there is no LinkedIn profile."
    return "", "No verified email and no LinkedIn profile."


def blocked(account: dict, chosen: dict | None, b: dict, today) -> tuple[str, str] | None:
    """b: open_deal, client, in_talks, colleague {domain or account id: name}, suppressed {email or profile}, contacted {domain: date}, person_contacted {email: date}, queued {email or domain: campaign}"""
    keys = {account["id"], domain(account.get("website", "")), domain(account.get("email_domain", ""))} - {""}
    for name, state, say in (("client", "Not now", "Already a client."), ("open_deal", "Ask first", "There is an open deal in Pipedrive."), ("in_talks", "Ask first", "Marked as in talks.")):
        if keys & b[name]:
            return state, say
    who = next((b["colleague"][k] for k in keys if k in b["colleague"]), None)
    if who:
        return "Ask first", f"{who} owns this company in Pipedrive."
    g = brand(account["name"])
    if g and g in b.get("groups", {}):
        return "Ask first", f"Same group as {b['groups'][g]}, where we have an open deal or talks."
    if chosen and ((chosen.get("email") or "").lower() in b["suppressed"] or (slug(chosen.get("linkedin")) or "-") in b["suppressed"]):
        return "One step missing", "This person must not be contacted. Pick another one."
    last = max([b["contacted"][k] for k in keys if k in b["contacted"]], default=None)
    if last:
        free = last + dt.timedelta(days=score.CFG["contacted_wait_days"])
        if free > today:
            return "Wait", f"Someone there got a message from us on {last:%-d %B}. Free again on {free:%-d %B %Y}."
    q = next((b["queued"][k] for k in keys if k in b["queued"]), None)
    if q:
        return "In lemlist", f"Already in the campaign “{q}”."
    return None


def build(account: dict, signals: list[dict], candidates: list[dict], b: dict, today) -> dict | None:
    main, support = usable(signals)
    if not main:
        return None
    why_now = score.reason(main + support, today)
    if why_now["best"]["signal"] in support:                      # a supporting reason may not lead
        why_now = {**score.reason(main, today), "points": why_now["points"]}
        why_now["others"] += [{**score.points(s, today), "signal": s} for s in support]
    best = why_now["best"]
    if weak := best["points"] < score.CFG["min_reason_points"]:   # a link that nobody opened takes points off. When it would be strong enough once it is opened, the link comes first, or nobody would ever open it
        hope = [x for x in (score.points(s, today) | {"signal": s} for s in main) if x["signal"].get("proof") == "Not opened yet" and x["opened"] >= score.CFG["min_reason_points"]]
        if hope:
            weak, best = False, max(hope, key=lambda x: x["opened"])
    s, kind = best["signal"], best["kind"]
    verdict, fit_say = target(account, best["base"], s.get("country", ""))
    if s.get("fits") == "Yes" and verdict in ("unknown", "check"):
        verdict = "yes" if verdict == "check" else verdict
    fit = score.fit(verdict, fit_say, account.get("people"))
    first, second = people.choose(candidates, kind, s.get("country") or account.get("country", ""), account.get("people"), s.get("id", ""), account.get("sector", ""), " ".join([s.get("short", ""), s.get("text", ""), s.get("offer", "")]))
    person_points = first["points"] if first else 0
    total = why_now["points"] + fit["points"] + person_points
    start, note = channel(first, s.get("country") or account.get("country", ""))
    k = score.CFG["kinds"][kind]

    steps = []
    if weak:
        steps.append(WEAK)
    if s.get("proof") == "Not opened yet" or s.get("use", "").startswith("Open the link first"):
        steps.append(OPEN)
    if kind in ("hands",) or s.get("category") == "Hiring":
        if best["age"] is None or best["age"] > score.CFG["advert_recheck_days"]:
            steps.append("Check that the advert is still open")
    if s.get("use") == "Check the company first" or account.get("match_sure") == "check":
        steps.append("Check that this is the right company")
    if not first:
        steps.append("Find the person")
    elif first.get("from_signal") == "Weak match, check first":
        steps.append("Check that this person still works there")
    elif first.get("country") and first["country"] not in COUNTRIES and first.get("level") != "C-Level" and not first["named"] and not first.get("by_pat"):
        steps.append(f"Find someone in {s.get('country') or 'the right country'}")
    elif not start:
        steps.append("Find an email address or LinkedIn profile")
    if account.get("size_doubt"):
        steps.append("Check the company size")
    if verdict == "unknown":
        steps.append("Fill in: " + ", ".join(missing(account)))

    stop = blocked(account, first, b, today)
    if verdict == "no":
        state, reason = "Not now", fit_say
    elif s.get("use") == "Ask a colleague first" and not (stop and stop[0] in ("Ask first", "Not now")):
        state, reason = "Ask first", s.get("watch") or "A colleague may already talk to them."
    elif stop:
        state, reason = stop
    elif s.get("short") in TENDERS and not TARGET["public_bodies"]["tenders"] and institution(account["name"], account.get("sector", ""), PUBLIC_BUYER in s.get("body", "")):
        state, reason = "Not now", INSTITUTION                                    # not another reason instead, or the engine would write to them
    elif s.get("short") in TENDERS:
        state, reason = "Tender", ("They ask the market before they buy. Answer the notice, that is the best moment to be known." if s["short"] == "Purchase in planning" else "A purchase with its own rules. Read it and decide to bid, and don’t send a cold message.")
    elif weak:
        state, reason = "Not now", WATCHED
    elif steps:
        state, reason = "One step missing", steps[0] + "."
    else:
        state, reason = "Ready", note
    return {
        "account_id": account["id"], "company": account["name"], "country": account.get("country", ""), "sector": account.get("sector", ""), "people": account.get("people"),
        "website": account.get("website", ""), "what": account.get("what", ""), "new_account": account.get("new", False),
        "state": state, "state_why": reason, "steps": steps, "score": total, "band": score.band(total),
        "parts": {"reason": [why_now["points"], why_now["say"]], "fit": [fit["points"], fit["say"]], "person": [person_points, _person_say(first)]},
        "kind": k["name"], "signal": s.get("short", ""), "signal_id": s.get("id", ""), "date": s.get("date", ""), "age": best["age"],
        "happened": s.get("text", ""), "means": s.get("means", ""), "link": s.get("link", ""), "proof": s.get("proof", ""),
        "offer": s.get("offer") or k["offer"], "ask": s.get("ask") or k["ask"], "watch": " ".join(x for x in (s.get("watch", ""), UNSEEN if s.get("proof") == "Source not opened" else "") if x),
        "facts": [[f, v["value"], v["source"], v["sure"]] for f, v in account.get("facts", {}).items() if f in ("website", "country", "sector", "people", "group")], "size_doubt": account.get("size_doubt", ""), "match": account.get("match_sure", ""),
        "person": _person(first, kind), "second": _person(second, kind), "start": start, "start_note": note,
        "more": [{"short": o["signal"].get("short", ""), "date": o["signal"].get("date", ""), "text": o["signal"].get("text", ""), "link": o["signal"].get("link", "")} for o in why_now["others"][:5]],
    }


def _person(p, kind=""):
    if not p:
        return None
    return {"name": f"{p.get('first', '')} {p.get('last', '')}".strip(), "title": p.get("title", ""), "team": p.get("team", ""), "country": p.get("country", ""), "linkedin": p.get("linkedin", ""),
            "email": p.get("email", ""), "email_state": p.get("email_state", ""), "why": people.why(p, kind), "from": p.get("from_signal") or people.source(p.get("found") or "") or "Your lead database", "contact_id": p.get("id", "")}


def _person_say(p):
    if not p:
        return "Nobody found yet."
    ways = [w for w, ok in (("LinkedIn profile", p.get("linkedin")), ("verified email", p.get("email") and p.get("email_state") == "Verified")) if ok]
    return f"{p.get('team') or 'Named in the signal'}{', named in the source' if p.get('named') else ''}. " + ((lambda t: t[:1].upper() + t[1:])(" and ".join(ways)) if ways else "No way to reach them yet") + "."


ORDER = {"Ready": 0, "Tender": 1, "One step missing": 2, "Ask first": 3, "In lemlist": 4, "Wait": 5, "Not now": 6}


def sort(lines: list[dict]) -> list[dict]:
    return sorted(lines, key=lambda x: (ORDER[x["state"]], -x["score"], x["company"].lower()))
