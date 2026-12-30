"""The door for finds that were made somewhere else: the hourly AI web search writes them into the tab New finds, and tools/send_finds.py brings them here.
This only puts them into the table 'finds'. Which company it is decides the Matcher, as always."""
import collections
import datetime as dt
import hashlib
import json
import re

from engine import score

from . import store

CFG = json.loads((store.ROOT / "config" / "finds.json").read_text())
FOUND, WAIT = "AI search", "AI search, a person has to look first"                       # the note on a find, and how the Matcher says it
FIELDS = ("company", "country", "signal", "topic", "happened", "words", "link", "published", "fits", "more")


def name_of(signal: str, topic: str) -> str:
    """The search writes the signal in free words. The engine needs one of its own names, or it cannot give points."""
    if signal in score.CFG["signals"]:
        return signal
    if str(topic) == "7":
        return CFG["topics"]["7"]
    return next((name for words, name in CFG["words"] if re.search(words, signal, re.I)), "") or CFG["topics"].get(str(topic), "") or signal


def wrong(r: dict, today: dt.date) -> str:
    """'' when the find can be used, else why not."""
    if not r["company"] or not r["happened"]:
        return "No company or no fact"
    if not re.fullmatch(r"https?://[\w.-]+\.\w+\S*", r["link"]):
        return "No link"
    if len(r["words"]) < 15:
        return "No exact words from the page"
    if r["published"]:
        try:
            if dt.date.fromisoformat(r["published"]) > today:
                return "The date is in the future"
        except ValueError:
            return "The date is not a date"
    return ""


def take(db, rows, today: dt.date | None = None) -> dict:
    """-> how many are new, known or refused, and why. The same row can come again and again: it is saved once."""
    today = today or dt.date.today()
    if not isinstance(rows, list) or len(rows) > CFG["most_rows"] or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"A list of at most {CFG['most_rows']} finds is needed")
    n, why, s = collections.Counter({"new": 0, "known": 0, "refused": 0}), [], CFG["source"]
    with db:
        db.execute("insert or ignore into sources(id, name, reader, address, kind, every_hours, active, last_state) values (?,?,?,?,?,1,0,'read')", (s["id"], s["name"], "inbox", "", s["kind"]))
        for raw in rows:
            r = {f: re.sub(r"\s+", " ", str(raw.get(f) or "")).strip()[:3000] for f in FIELDS}
            bad = wrong(r, today)
            if bad:
                n["refused"] += 1
                why.append(f"{r['company'][:60] or 'A row'}: {bad}")
                continue
            signal = name_of(r["signal"], r["topic"])
            wait = r["fits"].lower() != "yes" or score.kind({"short": signal})[0] in CFG["wait_kinds"]
            key = hashlib.sha256(f"{r['company'].lower()}|{r['link']}".encode()).hexdigest()[:40]
            if db.execute("select 1 from finds where source_id = ? and item = ?", (s["id"], key)).fetchone():
                n["known"] += 1
                continue
            db.execute("insert into finds(source_id, item, title, body, link, published, company, company_country, signal, proof, note) values (?,?,?,?,?,?,?,?,?,?,?)",
                       (s["id"], key, r["happened"][:400], r["more"], r["link"], r["published"], r["company"][:200], r["country"][:60], signal[:80], r["words"][:600], WAIT if wait else FOUND))
            n["new"] += 1
        if n["new"]:
            db.execute("update sources set last_at = ?, read_count = read_count + ?, find_count = find_count + ? where id = ?", (dt.datetime.now().isoformat(timespec="seconds"), n["new"], n["new"], s["id"]))
    return {**n, "why": why[:20]}
