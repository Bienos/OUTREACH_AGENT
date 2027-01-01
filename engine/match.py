"""Which account does a signal belong to? An ID is only trusted when the names agree. When nothing fits, the company is new."""
from collections import defaultdict

from .text import alike, at_home, domain, first_link, key, names


class Accounts:
    def __init__(self, accounts: list[dict]):
        self.by_id = {a["id"]: a for a in accounts}
        self.by_name, self.by_domain = defaultdict(list), defaultdict(list)
        for a in accounts:
            self._index(a)

    def _index(self, a: dict) -> None:
        for k in names(a["name"]) + [key(x) for x in a.get("aliases", [])]:
            if k and a not in self.by_name[k]:
                self.by_name[k].append(a)
        for d in {domain(a.get("website", "")), domain(a.get("email_domain", ""))} - {""}:
            self.by_domain[d].append(a)

    def add(self, a: dict) -> dict:
        self.by_id[a["id"]] = a
        self._index(a)
        return a


def match(signal: dict, accounts: Accounts) -> dict:
    """-> {account, how, sure: certain|likely|check|new, note}"""
    name, country = signal["company"], signal.get("country", "")
    given = accounts.by_id.get(signal.get("account_id") or "")
    if given and alike(name, given["name"]):
        return {"account": given, "how": "Account ID and name", "sure": "certain", "note": ""}
    wrong = f"The sheet says {given['id']}, but that is {given['name']}." if given else ""

    full = [a for a in accounts.by_name.get(key(name), [])]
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
