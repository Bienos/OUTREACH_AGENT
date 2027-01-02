"""Which job adverts wait for the Advert reader, and which of their sentences. Used by the Searcher, so no AI and nothing that needs the Searcher stands here (agents/advert_reader.py asks the AI)."""
import datetime as dt
import json
import re

from . import store

CFG = json.loads((store.ROOT / "config" / "advert_reader.json").read_text())
WORDS, NOT_WORDS, PARTS = re.compile(CFG["words"], re.I), re.compile(CFG["not_words"], re.I), re.compile(r"(?<=[.!?•:;])\s+|\s+[-–•*]\s+")
ADVERT = "Read by AI in a job advert"                                                      # the note of such a find, for the Matcher
TRIAL = "advert trial"                                                                     # the name in 'settings'


def needed(db) -> bool:
    """Does anybody want the adverts? Without this the table would fill for nothing."""
    return CFG["on"] or bool(CFG["trial"]) and not db.execute("select 1 from settings where name = ?", (TRIAL,)).fetchone()


def telling(body: str) -> str:
    """Only the sentences that may speak of a change"""
    out, n = [], 0
    for s in PARTS.split(body or ""):
        s = s.strip()
        if len(s) >= 25 and WORDS.search(s) and not NOT_WORDS.search(s):
            s = s[:400]
            if n + len(s) > CFG["letters"]:
                break
            out.append(s)
            n += len(s)
    return " … ".join(out)


def waiting(items: list[dict], finds: list[dict], known: set, wanted, today: dt.date) -> list[dict]:
    """The adverts of one company for the AI. finds: what the rules took from this list. When they know of a change already, the AI would only say the same. known: adverts that it got before."""
    if any(f["signal"] in CFG["signals"] for f in finds):
        return []
    since, out, titles = (today - dt.timedelta(days=CFG["days"])).isoformat(), [], set()
    for i in items:
        if i["item"] in known or not i["body"] or i["published"] and i["published"] < since or i["title"].lower() in titles or not wanted(i):
            continue
        if text := telling(i["body"]):
            titles.add(i["title"].lower())                                                 # the same job in five towns is one advert
            out.append({**i, "body": text})
    return out[:CFG["per_source"]]
