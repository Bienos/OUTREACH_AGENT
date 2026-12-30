"""What people say about their work on their LinkedIn profile, as lemlist's people database has it: the headline, a few words about themselves and their jobs. It stands on the page of each person (table 'profiles').
It is personal data, so we keep only what the page shows, and agents/faces.py deletes what is not needed any more. The texts are for Pat to prepare. They never go into a message or to the AI."""
import json
import re
import urllib.parse as up

from engine.text import slug

FIELDS = ["lead_id", "full_name", "country", "location", "linkedin_short", "canonical_shorthand_name", "shorthand_name_list", "lead_linkedin_url", "lead_logo_url", "headline", "summary", "skills", *(f"experiences.{x}" for x in ("title", "company_name", "date_from", "date_to", "order_in_profile", "description"))]
JOBS, LONG = 8, 1500                                                                     # jobs that are kept, and the most characters of one text


def same(name: str) -> str:
    """One way to write a profile: 'j%C3%B6rg-x' and 'jörg-x' are the same."""
    return up.unquote(name or "").lower()


def called(row: dict) -> set[str]:
    """Every name that this profile has or had on LinkedIn"""
    return {same(x) for x in [row.get("linkedin_short"), row.get("canonical_shorthand_name"), slug(row.get("lead_linkedin_url") or ""), *(row.get("shorthand_name_list") or [])] if x}


def by_profile(api, slugs: list[str]) -> dict[str, dict]:
    """{profile: its row} for exactly the profiles that were asked for"""
    rows, want = api.search("people", {"leadLinkedInSlug": sorted({x for s in slugs for x in (s, same(s))})}, FIELDS).get("results") or [], {same(s): s for s in slugs}
    out = {}
    for r in rows:
        for x in called(r) & set(want):
            out.setdefault(want[x], r)
    return out


def text(x, most: int = LONG) -> str:
    return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", " ", str(x or ""))).strip()[:most]


def jobs(row: dict) -> list[dict]:
    """The newest first, as on the profile"""
    has = [e for e in row.get("experiences") or [] if isinstance(e, dict) and e.get("title")]
    place = lambda e: int(e["order_in_profile"]) if str(e.get("order_in_profile", "")).isdigit() else 99
    return [{"title": text(e["title"], 200), "company": text(e.get("company_name"), 200), "from": text(e.get("date_from"), 30), "to": text(e.get("date_to"), 30), "text": text(e.get("description"))} for e in sorted(has, key=place)[:JOBS]]


def save(db, who: str, row: dict | None) -> None:
    """An empty one is saved too, so that nobody is asked for again and again."""
    row = row or {}
    skills = [text(s if isinstance(s, str) else (s or {}).get("name"), 60) for s in (row.get("skills") or [])[:15]]
    with db:
        db.execute("""insert into profiles(slug, headline, about, place, skills, jobs) values (?,?,?,?,?,?) on conflict (slug) do update set headline = excluded.headline, about = excluded.about, place = excluded.place,
          skills = excluded.skills, jobs = excluded.jobs, at = current_timestamp""", (who, text(row.get("headline"), 300), text(row.get("summary")), text(row.get("location"), 120), json.dumps([s for s in skills if s], ensure_ascii=False), json.dumps(jobs(row), ensure_ascii=False)))
