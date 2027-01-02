"""Which account does a signal belong to? An ID is only trusted when the names agree. When nothing fits, the company is new."""
import json
import pathlib
import re
from collections import defaultdict

from .text import GENERIC, HOME, LAST, LEGAL, alike, at_home, domain, first_link, key, names, plain

KIND = re.compile(rf" (?:gruppe|group|versicherung(?:en)?|insurance|holding|konzern|koncern(?:en)?|{'|'.join(HOME.values())})$")          # what may stand behind a name without making it another company

NAMES = json.loads((pathlib.Path(__file__).parent.parent / "config" / "look_for.json").read_text())["legal_names"]
FRONT, ANOTHER, ENDINGS, SHARED = (re.compile(NAMES[k]) for k in ("in_front", "another", "endings", "shared"))


def spelled(name: str) -> str:
    """'Messe Süderhafen' -> 'Messe Suederhafen'. Many lists write it like this. '' when there is nothing to write in another way"""
    s = name or ""
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue")):
        s = s.replace(a, b)
    return s if s != (name or "") else ""


def core(name: str) -> str:
    """'Northrisk Versicherungen' and 'Northrisk' -> 'northrisk', 'Nordlicht Gruppe Deutschland' -> 'nordlicht'"""
    s = re.sub(r"[^a-z0-9]+", " ", plain(name)).strip()
    while (shorter := KIND.sub("", s)) != s:
        s = shorter
    return key(s)


class Accounts:
    def __init__(self, accounts: list[dict]):
        self.by_id = {a["id"]: a for a in accounts}
        self.by_name, self.by_domain, self.by_core, self.by_tokens = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
        for a in accounts:
            self._index(a)

    def _index(self, a: dict) -> None:
        for k in names(a["name"]) + [key(x) for x in [*a.get("aliases", []), spelled(a["name"])]]:
            if k and a not in self.by_name[k]:
                self.by_name[k].append(a)
        if len(core(a["name"])) >= 5:
            self.by_core[core(a["name"]), a.get("country") or ""].append(a)
        if t := tuple(tokens(a["name"])):
            self.by_tokens[t].append(a)
        for d in {domain(a.get("website", "")), domain(a.get("email_domain", ""))} - {""}:
            self.by_domain[d].append(a)

    def add(self, a: dict) -> dict:
        self.by_id[a["id"]] = a
        self._index(a)
        return a


def tokens(name: str) -> list[str]:
    """'Farrow Gruppe' -> ['farrow'], the words without the legal form and the kind of company"""
    s = re.sub(r"[^a-z0-9]+", " ", plain(re.sub(r"\(.*?\)", " ", name or ""))).strip()
    while (shorter := KIND.sub("", LAST.sub("", re.sub(r"\s+", " ", re.sub(LEGAL, " ", s)).strip()))) != s:
        s = shorter
    return s.split()


def by_site(name: str, site: str, accounts: Accounts) -> dict | None:
    """The one company with this website, when the two names share a word. Many offices of a group share one address, and then it says nothing."""
    d = domain(site)
    while d.count(".") >= 1 and not ENDINGS.fullmatch(d):
        if hit := accounts.by_domain.get(d):
            share = {w for w in tokens(name) if len(w) >= 3 and w not in GENERIC and not SHARED.fullmatch(w)} & set(tokens(hit[0]["name"]))
            return hit[0] if len(hit) == 1 and (share or begins(name, hit[0]["name"])) else None
        d = d.split(".", 1)[1]
    return None


def begins(a: str, b: str) -> bool:
    x, y = "".join(tokens(a)), "".join(tokens(b))
    return min(len(x), len(y)) >= 4 and (x.startswith(y) or y.startswith(x))


def legal(name: str, country: str, accounts: Accounts) -> dict | None:
    """'Hans Farrow Maschinenbau GmbH & Co. KG' -> Farrow in the same country (legal_names in config/look_for.json). The longest of our names counts, and when two companies have it, it is none."""
    w = tokens(name)
    if not country or not w:
        return None
    for start in (0, 1):
        if start and not FRONT.fullmatch(w[0]):
            break
        for n in range(len(w), start, -1):
            ours, rest = w[start:n], " ".join(w[n:])
            if n - start == 1 and (len(ours[0]) < NAMES["letters"] or ours[0] in GENERIC):
                continue
            hit = [a for a in accounts.by_tokens.get(tuple(ours), []) if a.get("country") == country]
            if hit:
                return hit[0] if len(hit) == 1 and not ANOTHER.search(rest) else None
    return None


def match(signal: dict, accounts: Accounts) -> dict:
    """-> {account, how, sure: certain|likely|check|new, note}"""
    name, country = signal["company"], signal.get("country", "")
    given = accounts.by_id.get(signal.get("account_id") or "")
    if given and alike(name, given["name"]):
        return {"account": given, "how": "Account ID and name", "sure": "certain", "note": ""}
    wrong = f"The sheet says {given['id']}, but that is {given['name']}." if given else ""

    full = list(accounts.by_name.get(key(name), []) or accounts.by_name.get(key(spelled(name)), []))
    bare, home = at_home(name) if not full else ("", "")                                 # 'Ellevio Sverige AB' is Ellevio in Sweden. A branch says nothing about the home of the company
    own = [a for a in accounts.by_name.get(bare, []) if bare and (not home or a.get("country") == home)]
    if len(own) == 1:
        return {"account": own[0], "how": "Name without the country", "sure": "certain", "note": wrong}
    found = full or [a for k in names(name) for a in accounts.by_name.get(k, []) if len(k) >= 4]
    found = list({a["id"]: a for a in found}.values())
    here = [a for a in found if country and a.get("country") == country]
    if len(here) == 1:
        return {"account": here[0], "how": "Name and country", "sure": "certain", "note": wrong}
    if len(here) > 1:
        best = max(here, key=lambda a: a.get("people_known", 0))
        return {"account": best, "how": "Name and country, more than one account", "sure": "check", "note": (wrong + " Also: " + ", ".join(a["id"] for a in here if a is not best)).strip()}
    near = accounts.by_core.get((core(name), country), []) if country and all(a.get("country") for a in full) else []
    if len(near) == 1:                                                                   # 'Northrisk' in a German text is 'Northrisk Versicherungen' in Germany and not 'Northrisk' in Poland
        return {"account": near[0], "how": "Name without the kind of company, and country", "sure": "likely", "note": wrong}
    if country and all(a.get("country") and a["country"] != country for a in found):     # another country: only a full and long name counts
        found = [a for a in found if a in full and len(key(name)) >= 6]
    if len(found) == 1:
        a = found[0]
        same = not country or not a.get("country")
        return {"account": a, "how": "Name only", "sure": "likely" if same or full else "check", "note": (wrong + ("" if same else f" The signal is in {country}, the account in {a.get('country')}.")).strip()}

    d = domain(first_link(signal.get("link", "")))
    while d.count(".") >= 1:
        hit = accounts.by_domain.get(d, [])
        if len(hit) == 1 and alike(name, hit[0]["name"]) and hit[0].get("country", country) == country:
            return {"account": hit[0], "how": "Website of the link", "sure": "likely", "note": wrong}
        d = d.split(".", 1)[1]
    if len(found) > 1:
        return {"account": max(found, key=lambda a: a.get("people_known", 0)), "how": "Name only, more than one account", "sure": "check", "note": (wrong + " Accounts: " + ", ".join(a["id"] for a in found)).strip()}
    return {"account": None, "how": "Not found", "sure": "new", "note": wrong}
