"""Fill in an account. Every value keeps where it came from. Nothing is guessed: an unknown field stays empty and goes on the to-do list."""
import json
import pathlib
import re

from .text import domain, number

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "target.json").read_text())
FIELDS = ["website", "country", "sector", "people", "what", "group"]
NEEDED = ["website", "country", "sector", "people"]
REGION = {c: r for r, cs in CFG["regions"].items() for c in cs}                       # the main group
COUNTRIES = [*REGION, *CFG["also"]]                                                    # everywhere a signal makes a lead


PUBLIC = {k: re.compile(CFG["public_bodies"][k], re.I) for k in ("always", "firm", "public", "stay")}


def institution(name: str, sector: str = "", said: bool = False) -> bool:
    """A ministry, a town, a hospital, and not a company that one of them owns. said: the notice itself calls the buyer a public body. That is also true for some companies, so a legal form such as GmbH counts more."""
    if PUBLIC["always"].search(name or ""):
        return True
    return not PUBLIC["firm"].search(name or "") and bool(said or sector == "Public Sector" or PUBLIC["public"].search(name or ""))


def apart(name: str) -> bool:
    """A public institution that is not in our main group. Only the name counts: the sector of the lead database calls some companies public too."""
    return not CFG["public_bodies"]["main_group"] and institution(name) and not PUBLIC["stay"].search(name or "")


def put(account: dict, field: str, value, source: str, sure: str = "likely") -> bool:
    """A certain value replaces a likely one. Two different certain values are kept side by side for a person to settle."""
    if value in (None, "", 0):
        return False
    facts = account.setdefault("facts", {})
    old = facts.get(field)
    if old is None or (old["sure"] != "certain" and sure == "certain"):
        facts[field] = {"value": value, "source": source, "sure": sure}
        account[field] = value
        return True
    if old["value"] != value and field == "people" and max(old["value"], value) > 3 * min(old["value"], value):
        facts.setdefault("conflicts", []).append({"field": field, "value": value, "source": source})
    return False


def missing(account: dict) -> list[str]:
    return [f for f in NEEDED if not account.get(f)]


def fill(account: dict, providers: list) -> list[str]:
    """Ask each provider in order, cheapest first, and stop when nothing is missing. Returns what is still missing."""
    for provider in providers:
        if not missing(account):
            break
        for field, value, source, sure in provider(account) or []:
            put(account, field, number(value) if field == "people" else domain(value) if field == "website" else value, source, sure)
    return missing(account)


def target(account: dict, best_points: float = 0, market: str = "") -> tuple[str, str]:
    """-> (yes | check | low | no | unknown, the reason in one sentence). low: a lead in Europe that is not in our main group, for its country, size or sector, or because it is a public institution. It gets fewer points."""
    country, sector, people = account.get("country"), account.get("sector"), account.get("people")
    if market in REGION:                                  # a foreign company with work in one of our markets counts there
        country = market
    if country and country not in COUNTRIES:
        return "no", f"{country} is outside Europe."
    if sector in CFG["sells_the_same"]:
        return "no", "Sells the same as we do."
    if country and sector and not people:
        return "low", "We don't know the number of people yet."
    if not country or not sector:
        need = {"country": country, "sector": sector, "number of people": people}
        return "unknown", "We don't know the " + " and ".join(k for k, v in need.items() if not v) + "."
    if country not in REGION:
        return ("low", f"{country} is not one of our main countries.") if people >= CFG["lead_min_people"] else ("no", f"{people:,} people is too small.")
    if people >= CFG["lead_min_people"] and apart(account.get("name") or ""):
        return "low", "A public institution, not in our main group."
    floor, small = CFG["min_people"].get(sector), "no" if people < CFG["lead_min_people"] else "low"
    if floor and people >= floor:
        return "yes", f"{sector} with {people:,} people."
    if floor and people >= CFG["strong_signal_min_people"] and best_points >= 34:
        return "yes", f"Below our usual size with {people:,} people, but the signal is strong."
    if floor:
        return small, f"{sector} needs {floor:,} people, this one has {people:,}."
    if people >= CFG["check_sectors_min_people"]:
        return "check", f"Right size with {people:,} people, but {sector} is not a main sector."
    return small, f"{sector} is not a main sector, and {people:,} people is small."
