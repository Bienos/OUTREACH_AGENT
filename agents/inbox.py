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
FOUND, WAIT = "AI search", "AI search, not confirmed yet"                                 # the note on a find, and how the Matcher says it
PROVEN = "AI search, and the engine opened the page: it names the company and holds the words"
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


def take(db, rows, today: dt.date | None = None, proven: bool = False) -> dict:
    """-> how many are new, known or refused, and why. The same row can come again and again: it is saved once. proven: the engine has opened the page itself."""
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
                       (s["id"], key, r["happened"][:400], r["more"], r["link"], r["published"], r["company"][:200], r["country"][:60], signal[:80], r["words"][:600], PROVEN if proven else WAIT if wait else FOUND))
            n["new"] += 1
        if n["new"]:
            db.execute("update sources set last_at = ?, read_count = read_count + ?, find_count = find_count + ? where id = ?", (dt.datetime.now().isoformat(timespec="seconds"), n["new"], n["new"], s["id"]))
    return {**n, "why": why[:20]}


ATTACK = re.compile(CFG["attack"], re.I)


def holds(text: str, names: list[str], words: str) -> str:
    """'' when the page names the company and holds every piece of the exact words, else why not. Pieces are divided by [...]"""
    from .checker import spelled                                                          # checker needs the words above, so it is not loaded at the top
    flat = lambda s: "".join(c for c in s.lower() if c.isalnum())
    page, parts = flat(text), [flat(p) for p in re.split(r"\[\s*(?:\.\.\.|…)\s*\]", words)]
    if not any(p.search(text) for n in names for x in {n, re.sub(r"\s*\([^)]*\)", "", n)} if x for p in spelled(x)):
        return "The page does not name the company"
    long = [p for p in parts if len(p) > 10]
    return "" if long and all(p in page for p in long) else "The exact words are not on the page"


def confirm(db, web=None, limit: int = 20) -> dict:
    """Finds that came through this door: the engine opens the page itself and looks for the company and the exact words. That stands in for a person. News about an attack is never confirmed here."""
    from . import checker
    web, n = web or checker.Web(), collections.Counter()
    for r in db.execute("""select s.id, s.signal, s.title, s.proof, s.link, s.published, a.name, a.aliases from signals s join accounts a on a.id = s.account_id left join checks c on c.signal_id = s.id
      where s.source_id = ? and s.sure in ('likely', 'check') and (c.signal_id is null or (c.state = 'no answer' and c.tries < 3 and c.at < datetime('now', '-1440 minutes'))) order by s.id limit ?""", (CFG["source"]["id"], limit)).fetchall():
        if ATTACK.search(f"{r['signal']} {r['title']}"):
            state, why = "not named", "About an attack, so nobody gets a text because of it"
        else:
            state, why, text, _ = checker.story(web, r["link"], "", 60000)
            why = holds(text, [r["name"], *json.loads(r["aliases"] or "[]")], r["proof"]) if state == "read" else why
            state = ("not named" if why else "named") if state == "read" else state
        with db:
            db.execute("insert into checks(signal_id, state, note, words) values (?,?,?,?) on conflict (signal_id) do update set state = excluded.state, note = excluded.note, words = excluded.words, at = current_timestamp, tries = checks.tries + 1", (r["id"], state, why, r["proof"][:400] if state == "named" else ""))
            if state == "named":
                points = score.points({"short": r["signal"], "date": r["published"], "proof": "Page opened"}, dt.date.today())["points"]
                db.execute("update signals set how = ?, sure = 'likely', points = ? where id = ?", (PROVEN, points, r["id"]))
        n["confirmed" if state == "named" else state] += 1
    return dict(n)
