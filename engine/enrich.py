"""Fill in an account. Every value keeps where it came from. Nothing is guessed: an unknown field stays empty and goes on the to-do list."""
import json
import pathlib

from .text import domain, number

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "target.json").read_text())
FIELDS = ["website", "country", "sector", "people", "what", "group"]
NEEDED = ["website", "country", "sector", "people"]
REGION = {c: r for r, cs in CFG["regions"].items() for c in cs}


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
    """-> (yes | check | no | unknown, the reason in one sentence)"""
    country, sector, people = account.get("country"), account.get("sector"), account.get("people")
    if market in REGION:                                  # a foreign company with work in one of our markets counts there
        country = market
    if country and country not in REGION:
        return "no", f"{country} is outside our markets."
    if sector in CFG["sells_the_same"]:
        return "no", "Sells the same as we do."
    if not country or not sector or not people:
        need = {"country": country, "sector": sector, "number of people": people}
        return "unknown", "We don't know the " + " and ".join(k for k, v in need.items() if not v) + "."
    floor = CFG["min_people"].get(sector)
    if floor and people >= floor:
        return "yes", f"{sector} with {people:,} people."
    if floor and people >= CFG["strong_signal_min_people"] and best_points >= 34:
        return "yes", f"Below our usual size with {people:,} people, but the signal is strong."
    if floor:
        return "no", f"{sector} needs {floor:,} people, this one has {people:,}."
    if people >= CFG["check_sectors_min_people"]:
        return "check", f"Right size with {people:,} people, but {sector} is not a main sector."
    return "no", f"{sector} is not a main sector, and {people:,} people is small."
