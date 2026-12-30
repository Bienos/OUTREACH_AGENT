"""Turn a people-database search result into facts and people for our accounts.
A row counts only when its CURRENT job is at our company: same website or same full name. Similar names go to a person to confirm (aliases)."""
import re

from .text import domain, key, slug

FLOOR = {"1-10": 1, "11-50": 11, "51-200": 51, "201-500": 201, "501-1000": 501, "1001-5000": 1001, "5001-10000": 5001, "10001+": 10001}
JOBS_SITE = re.compile(r"^(jobs?|careers?|karriere|kariera|www)\.")


def current_jobs(result: dict) -> list[tuple[dict, dict]]:
    out = []
    for p in result.get("results", []):
        for e in p.get("experiences", []):
            if not e.get("date_to") and str(e.get("order_in_profile")) == "1" and e.get("title"):
                out.append((p, e))
    return out


def plain(name: str) -> str:
    return key(re.sub(r"\s*\(.*?\)", "", name or ""))


def works_at(result: dict, company_id: str, page: str) -> list[tuple[dict, dict]]:
    """Everyone whose first job now is at exactly this company. page: the last part of its LinkedIn address."""
    here = lambda e: str(e.get("company_id") or "") == str(company_id) if e.get("company_id") else bool(page) and slug(e.get("company_linkedin_url")) == page
    return [(p, e) for p, e in current_jobs(result) if here(e)]


def split(full: str) -> tuple[str, str]:
    full = re.sub(r"\(.*?\)|,.*$", "", full or "").strip()
    first, _, last = full.partition(" ")
    return first, last


def collect(results: list[dict], accounts: list[dict], aliases: dict, checked: str) -> dict:
    """-> {account id: {"facts": [(field, value, source, sure)], "people": [...]}}"""
    by_name, by_site = {}, {}
    for a in accounts:
        by_name.setdefault(plain(a["name"]), []).append(a)
        if a.get("website"):
            by_site.setdefault(domain(a["website"]), []).append(a)
    found = {}
    for r in results:
        for p, e in current_jobs(r):
            name, site = e.get("company_name") or "", JOBS_SITE.sub("", domain(e.get("company_website_url") or ""))
            hit = by_site.get(site) if site and site not in ("linktr.ee", "linkedin.com") else None
            hit = hit or by_name.get(key(name)) or by_name.get(plain(aliases.get(name, "")) or "-")
            if not hit or len(hit) > 1:
                continue
            home, a = e.get("company_headquarters_country"), hit[0]
            row = found.setdefault(a["id"], {"facts": [], "people": {}, "size": e.get("company_size")})
            source = f"People database, {checked}"
            if site and "linktr.ee" not in site:
                row["facts"].append(("website", site, source, "likely"))
            if e.get("company_size") in FLOOR:
                row["facts"].append(("people", FLOOR[e["company_size"]], source, "likely"))
            row["facts"].append(("linkedin", e.get("company_linkedin_url"), source, "likely"))
            row["facts"].append(("about", (e.get("company_description") or "")[:600], source, "likely"))
            row["home"] = home
            first, last = split(p["full_name"])
            row["people"][p["lead_id"]] = {"id": f"P{p['lead_id']}", "first": first, "last": last, "title": e["title"], "country": p.get("country", ""), "linkedin": p.get("lead_linkedin_url", ""),
                                           "email": "", "email_state": "", "owner": source, "found": source, "since": e.get("date_from") or "", "headline": (p.get("headline") or "")[:160]}
    return {k: {**v, "people": list(v["people"].values())} for k, v in found.items()}
