"""One company can stand twice in the database: once from the lead database, with its people, and once under the name that a news item used, with nobody.
This finds such pairs by rule, so that the people we already have are used for the new signals. A company whose people are all too junior gets those of its other entry too. It never merges anything. A name alone is not enough when the countries differ."""
import collections

from . import people as rules
from .text import at_home, domain, names


def able(ones: list[dict]) -> bool:
    return any(map(rules.could, ones))


def all_pairs(accounts: list[dict], people: dict[str, list[dict]]) -> dict[str, tuple[str, str]]:
    """The entries with nobody, and the entries where nobody can be picked while the other entry has somebody."""
    empty = pairs(accounts, people)
    more = {i: x for i, x in pairs(accounts, {i: ones for i, ones in people.items() if able(ones)}).items() if people.get(i)}
    return {**more, **{i: (more[o][0] if o in more else o, how) for i, (o, how) in empty.items()}}              # always straight to the entry that has the people


def pairs(accounts: list[dict], people: dict[str, list[dict]]) -> dict[str, tuple[str, str]]:
    """accounts: id, name, country, website. people: {account: its people}. -> {account without people: (account that has them, how we know)}. When two could be meant, neither is taken."""
    have = [a for a in accounts if people.get(a["id"])]
    sites, mails, called = (collections.defaultdict(set) for _ in range(3))
    for a in have:
        if d := domain(a["website"]):
            sites[d].add(a["id"])
        n = collections.Counter(domain(p["email"]) for p in people[a["id"]] if p.get("email"))
        for d, k in n.items():
            if d and k >= 2:                                                                # one address can be a typing mistake or an old job
                mails[d].add(a["id"])
        for k in names(a["name"]):
            if len(k) >= 5:
                called[k].add(a["id"])
    where, out = {a["id"]: a["country"] or "" for a in have}, {}
    for a in accounts:
        if people.get(a["id"]):
            continue
        d, home = domain(a["website"]), a["country"] or ""
        same = {i for k in names(a["name"]) for i in called.get(k, ()) if not home or not where[i] or where[i] == home}
        bare, land = at_home(a["name"])
        same |= {i for i in called.get(bare, ()) if land and where[i] == land}
        for found, how in ((sites.get(d), "The same website"), (mails.get(d), "Their people use this website in their email"), (same, "The same name and country")):
            if found:
                if len(found) == 1:
                    out[a["id"]] = (next(iter(found)), how)
                break
    return out
