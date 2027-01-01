"""A few words about one person for the page Campaigns: since when they have this job, and what they say about it. They come from the LinkedIn profile as lemlist has it (agents/profiles.py).
What the profile does not say stays empty. Nothing is guessed, and nothing of it goes into a message or to the AI."""
import json
import re

from .text import alike

MOST = 220                                                                               # characters of their own words


def short(text: str, most: int = MOST) -> str:
    """The first whole sentences that fit, or the first words with … behind them."""
    text = re.sub(r"\s+", " ", text or "").strip(" -•*·")
    if len(text) <= most:
        return text
    end = max((m.end() for m in re.finditer(r"[.!?](?= )", text[:most + 1])), default=0)
    return text[:end] if end >= 60 else text[:most].rsplit(" ", 1)[0].rstrip(" ,.;:-") + "…"


def told(row, company: str, title: str = "") -> dict:
    """since: when the job at this company began. words: their own, from: job | about | headline. A job at another company says nothing about this one, so it is left out."""
    job = next((j for j in json.loads(row["jobs"]) if not j["to"] and alike(j["company"], company)), {})
    headline = "" if title and row["headline"].lower().startswith(title.lower()) else row["headline"]       # most headlines only say the job title again
    of, words = next(((k, t) for k, t in (("job", job.get("text", "")), ("about", row["about"]), ("headline", headline)) if t.strip()), ("", ""))
    return {"since": job.get("from", ""), "words": short(words), "from": of}


def profiles(db, slugs: list[str]) -> dict:
    return {r["slug"]: dict(r) for r in db.execute(f"select slug, headline, about, jobs from profiles where slug in ({', '.join('?' * len(slugs))})", slugs)} if slugs else {}
