"""The steps of a campaign: which way, in which order, on which day. The standard steps stand in config/campaigns.json. What Pat changes on Campaign boxes is saved in the database and counts there, for one lemlist campaign or for all.
A plan only describes. Nothing here talks to lemlist or Linked Helper: 'against' says what somebody has to change in lemlist so that both are the same."""
import json
import re

from . import message

CFG, STANDARD, NAMES = message.PLAN, message.PLAN["plans"], message.CFG["names"]
KINDS, LONGEST = CFG["steps"], CFG["longest"]
MAILS = [f for f in message.CFG["email_fields"] if f.startswith("sigBody")]


def kind(f: str) -> str:
    return "sigBody" if f.startswith("sigBody") else f


def day(when: str) -> int:
    """0: no fixed day."""
    n = re.fullmatch(r"Day (\d+)", when)
    return int(n[1]) if n else 0


def saved(db) -> dict:
    """{campaign or 'all': {way: steps}}. Something that is not readable counts as nothing saved."""
    r = db.execute("select value from settings where name = 'plans'").fetchone()
    try:
        out = json.loads(r[0]) if r else {}
        return {k: v for k, v in out.items() if set(v) == set(STANDARD) and not any(check(way, [list(x) for x in read(steps)])[1] for way, steps in v.items())}          # steps that are not allowed any more, such as a fourth email that nobody writes, count as nothing saved
    except (ValueError, AttributeError, TypeError):
        return {}


def of(have: dict, campaign: str) -> dict:
    return have.get(campaign) or have.get("all") or STANDARD


def mails(plan: dict) -> int:
    return sum(kind(f) == "sigBody" for _, f, _ in plan["both"])


def write(steps: list[tuple[str, int]]) -> list[list[str]]:
    """[(kind, day)] -> the form of config/campaigns.json. Emails get their number by their place, because their texts are written in this order."""
    out, n = [], 0
    for k, d in steps:
        n += k == "sigBody"
        out.append([KINDS[k].get("when") or f"Day {d}", f"sigBody{n}" if k == "sigBody" else k, KINDS[k]["by"]])
    return out


def read(steps: list) -> list[tuple[str, int]]:
    return [(kind(f), day(when)) for when, f, _ in steps]


def check(way: str, given) -> tuple[list[tuple[str, int]], str]:
    """What the page sent: [[kind, day], ...] -> (steps, why not)"""
    if way not in STANDARD or not isinstance(given, list) or not 0 < len(given) <= 20 or not all(isinstance(x, list) and len(x) == 2 and x[0] in KINDS and type(x[1]) is int for x in given):
        return [], "These steps could not be read."
    steps, names = [(k, d) for k, d in given], [k for k, _ in given]
    if way == "email" and any(KINDS[k]["by"] == "you" for k in names):
        return [], "Email only has no LinkedIn steps."
    if way == "linkedin" and "sigBody" in names:
        return [], "LinkedIn only has no emails."
    if way != "linkedin" and "sigBody" not in names:
        return [], "At least one email has to stay."
    if way != "email" and any(names.count(k) != 1 for k, v in KINDS.items() if v.get("keep")):
        return [], "The invitation and the two messages after it have to stay. For somebody without LinkedIn choose Email only."
    if many := next((k for k, v in KINDS.items() if names.count(k) > v["most"]), ""):
        return [], f"Too often: {'Email' if many == 'sigBody' else NAMES[many]}. The most is {KINDS[many]['most']}."
    if way != "email" and not names.index("liInvite") < names.index("liMessage") < names.index("liMessage2"):
        return [], "The LinkedIn messages come after the invitation, the first one before the second."
    days = [d for k, d in steps if KINDS[k].get("dated", True)]
    if not days:
        return [], "At least one step needs a day."
    if days != sorted(days) or days[0] < 1:
        return [], "A step cannot come before the one above it."
    steps = [(k, d - days[0] + 1 if KINDS[k].get("dated", True) else 0) for k, d in steps]                  # the first step is day 1
    if days[-1] - days[0] + 1 > LONGEST:
        return [], f"That is too long. The last step can be on day {LONGEST} at most."
    m = [d for k, d in steps if k == "sigBody"]
    if any(b <= a for a, b in zip(m, m[1:])):
        return [], "Two emails cannot go out on the same day."
    return steps, ""


def follow(other: list[tuple[str, int]], days: list[int]) -> list[tuple[str, int]]:
    """Both ways with emails use the same campaign in lemlist, so the emails of the other way get the same waits. Its LinkedIn steps keep their days."""
    first = next(d for k, d in other if k == "sigBody")
    fixed, n, before, after = [], 0, None, {}
    for k, d in other:                                                                  # a LinkedIn message stays behind the step it stood behind
        n += k == "sigBody"
        if not KINDS[k].get("dated", True):
            after[k] = min(n, len(days)) if before == "sigBody" else 0
        elif k != "sigBody":
            fixed.append((k, d))
        before = k
    out = sorted([x for x in fixed if x[1]] + [("sigBody", first + d - days[0]) for d in days], key=lambda x: (x[1], x[0] == "sigBody"))
    last = "liInvite"
    for k, mail in after.items():                                                       # each one never before the LinkedIn step it answers to
        behind = [x for x, _ in out].index(last)
        out.insert(max(behind, [i for i, (x, _) in enumerate(out) if x == "sigBody"][mail - 1] if mail else 0) + 1, (k, 0))
        last = k
    return out


def save(db, campaign: str, way: str, given, everywhere: bool) -> str:
    steps, why = check(way, given)
    if why:
        return why
    have = saved(db)
    plan = {**of(have, campaign), way: write(steps)}
    if way != "linkedin":
        other = "email" if way == "both" else "both"
        plan[other] = write(follow(read(plan[other]), [d for k, d in steps if k == "sigBody"]))
        if day(plan[other][-1][0]) > LONGEST or max(day(w) for w, *_ in plan[other]) > LONGEST:
            return f"That is too long. The last step can be on day {LONGEST} at most."
    _keep(db, {"all": plan} if everywhere else {**have, campaign: plan})
    return ""


def reset(db, campaign: str, everywhere: bool) -> None:
    """Back to the standard steps of config/campaigns.json."""
    _keep(db, {} if everywhere else {**saved(db), campaign: STANDARD})


def _keep(db, plans: dict) -> None:
    with db:
        db.execute("insert into settings(name, value) values ('plans', ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (json.dumps(plans, ensure_ascii=False),))


def waits(plan: dict) -> list[int]:
    """The wait before each email, as lemlist counts it. The first one counts from the launch on day 1."""
    d = [1] + [day(w) for w, f, _ in plan["both"] if kind(f) == "sigBody"]
    return [b - a for a, b in zip(d, d[1:])]


def in_lemlist(x) -> list[int] | None:
    """The same from the steps that lemlist gives. None when nobody can say: other emails, or a campaign with branches."""
    found = []

    def look(v):
        if isinstance(v, dict) and isinstance(v.get("steps"), list):
            found.append(v["steps"])
        elif isinstance(v, (dict, list)):
            for y in v.values() if isinstance(v, dict) else v:
                look(y)
    look(x)
    found = [s for s in found if s]
    if len(found) != 1 or not all(isinstance(s, dict) for s in found[0]):
        return None
    out, wait = [], 0
    for s in found[0]:
        if s.get("type") == "conditional" or not isinstance(s.get("delay", 0), (int, float)):
            return None
        wait += s.get("delay", 0)
        if s.get("type") == "email":
            if "{{sigBody%d}}" % (len(out) + 1) not in re.sub(r"\s", "", s.get("message") or ""):
                return None
            out.append(round(wait))
            wait = 0
    return out or None


def against(plan: dict, there: list[int]) -> list[str]:
    """What has to change in lemlist, in plain words. Empty when both are the same."""
    want, out, days = waits(plan), [], lambda n: f"{n} {'day' if n == 1 else 'days'}"
    for n, w in enumerate(want, 1):
        after = f"after Email {n - 1}" if n > 1 else "after the launch"
        if n > len(there):
            out.append(f"Add Email {n}, {days(w)} {after}")
        elif there[n - 1] != w:
            out.append(f"Email {n}: set the wait to {days(w)} {after}. There it is {days(there[n - 1])}")
    return out + [f"Take out Email {n}" for n in range(len(want) + 1, len(there) + 1)]
