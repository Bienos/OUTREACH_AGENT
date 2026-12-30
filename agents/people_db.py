"""lemlist's people database: the only door to it. A search is free and changes nothing in lemlist. What comes back was copied from LinkedIn profiles, so it is personal data: we keep only what the pages show.
Texts on a profile are material to read. They are shown to Pat and never go into a message or to the AI. Needs LEMLIST_API_KEY."""
import json
import os
import re
import urllib.parse as up

from engine.text import slug

from . import guard

WHO = ["lead_id", "full_name", "country", "location", "linkedin_short", "canonical_shorthand_name", "shorthand_name_list", "lead_linkedin_url", "lead_logo_url"]
WORK = ["headline", "summary", "skills", *(f"experiences.{x}" for x in ("title", "company_name", "company_id", "date_from", "date_to", "order_in_profile", "description"))]
FIRM = ["company_id", "company_name", "company_website_url", "company_domain", "company_linkedin_url", "company_headquarters_country", "company_size"]
JOBS, LONG = 8, 1500                                                                     # jobs that are kept, and the most characters of one text


class Door(guard.Api):
    def ask(self, what: str, filters: dict[str, list[str]], fields: list[str], page: int = 1, size: int = 50) -> list[dict]:
        """what: people | companies. It has to be a POST, but nothing is saved or changed there."""
        r = self.s.request("POST", f"{self.base}database/{what}", json={"filters": [{"filterId": f, "in": v, "out": []} for f, v in filters.items()], "page": page, "size": size, "includes": fields}, timeout=60, allow_redirects=False)
        if r.status_code != 200:
            raise RuntimeError(f"lemlist answered {r.status_code}")
        return r.json().get("results") or []


def door():
    """None without a key"""
    key = os.environ.get("LEMLIST_API_KEY")
    return Door(guard.LEMLIST, auth=("", key)) if key else None


def same(name: str) -> str:
    """One way to write a profile: 'j%C3%B6rg-x' and 'jörg-x' are the same."""
    return up.unquote(name or "").lower()


def called(row: dict) -> set[str]:
    """Every name that this profile has or had on LinkedIn"""
    return {same(x) for x in [row.get("linkedin_short"), row.get("canonical_shorthand_name"), slug(row.get("lead_linkedin_url") or ""), *(row.get("shorthand_name_list") or [])] if x}


def by_profile(api, slugs: list[str]) -> dict[str, dict]:
    """{profile: its row} for exactly the profiles that were asked for"""
    rows, want = api.ask("people", {"leadLinkedInSlug": sorted({x for s in slugs for x in (s, same(s))})}, WHO + WORK, size=100), {same(s): s for s in slugs}
    out = {}
    for r in rows:
        for x in called(r) & set(want):
            out.setdefault(want[x], r)
    return out


def _text(x, most: int = LONG) -> str:
    return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", " ", str(x or ""))).strip()[:most]


def jobs(row: dict) -> list[dict]:
    """The newest first, as on the profile"""
    has = [e for e in row.get("experiences") or [] if isinstance(e, dict) and e.get("title")]
    place = lambda e: int(e["order_in_profile"]) if str(e.get("order_in_profile", "")).isdigit() else 99
    return [{"title": _text(e["title"], 200), "company": _text(e.get("company_name"), 200), "from": _text(e.get("date_from"), 30), "to": _text(e.get("date_to"), 30), "text": _text(e.get("description"))} for e in sorted(has, key=place)[:JOBS]]


def save_profile(db, slug_: str, row: dict | None) -> None:
    """An empty one is saved too, so that nobody is asked for again and again."""
    row = row or {}
    skills = [_text(s if isinstance(s, str) else (s or {}).get("name"), 60) for s in (row.get("skills") or [])[:15]]
    with db:
        db.execute("""insert into profiles(slug, headline, about, place, skills, jobs) values (?,?,?,?,?,?) on conflict (slug) do update set headline = excluded.headline, about = excluded.about, place = excluded.place,
          skills = excluded.skills, jobs = excluded.jobs, at = current_timestamp""", (slug_, _text(row.get("headline"), 300), _text(row.get("summary")), _text(row.get("location"), 120), json.dumps([s for s in skills if s], ensure_ascii=False), json.dumps(jobs(row), ensure_ascii=False)))
