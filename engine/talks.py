"""What happens after the first message: which kind of answer it was, the state of the company with its next date, the ready answers and the page for a meeting. Rules only, no AI, and nothing is sent."""
import datetime as dt
import html
import json
import pathlib
import re

from .text import day

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "talks.json").read_text())
KINDS = {k: {**v, "find": re.compile(v["words"], re.I) if v["words"] else None} for k, v in CFG["kinds"].items()}
WANTS = {"meeting", "rates", "question", "colleague"}                                  # an answer that opens a door
QUOTED = re.compile(r"^\s*(>|on .{5,120} wrote:|am .{5,120} schrieb|w dniu .{5,120} napisał|den .{5,120} skrev|-{2,} ?original|from:|von:|od:|från:)", re.I)


def own_words(text: str) -> str:
    """Only what they wrote. Our own message below it holds 'unsubscribe' and would look like a stop."""
    out = []
    for line in (text or "").splitlines():
        if QUOTED.match(line):
            break
        out.append(line)
    return "\n".join(out).strip()


BREAK = re.compile(r"<(?:br|/p|/div|/li|/tr|/h[1-6])\b[^>]*>", re.I)
OLD = re.compile(r"""<blockquote\b|<div[^>]*class\s*=\s*["'][^"']*(?:gmail_quote|moz-cite|yahoo_quoted)|<div[^>]*id\s*=\s*["'](?:appendonsend|divRplyFwdMsg|mail-editor-reference)""", re.I)
BYE = re.compile(r"^\W*((best|kind|warm|many|with)?\s*(regards|wishes)|(many )?thanks and regards|mit freundlichen|viele grüße|freundliche grüsse|pozdrawiam|z poważaniem|med vänlig|vänliga|med venlig|venlig hilsen|mvh|vennlig hilsen|ystävällisin)\b.{0,30}$", re.I)

SHORT_BYE = re.compile(r"^\W*(?:best|cheers|sincerely|br|(?:many |kind |with )?thanks|thank you)\b(?: in advance)?(.*)$", re.I)
HELLO = re.compile(r"^\s*(hi|hello|hey|dear|good (?:morning|afternoon)|hej|hei|hallo|guten tag|dzień dobry|cześć|moi)\b[^,.!?\n]{0,40}[,!\n]\s*", re.I)

POLITE = re.compile(r"^\s*(many |kind )?(thanks|thank you)( very much| so much)? for (reaching out|getting in touch|(your|the) (e-?mail|message|note|mail))( to me| to us)?[.!,]\s*", re.I)


def goodbye(line: str) -> bool:
    """'Many thanks' or 'Best, Anna' ends a letter. 'Thanks for your mail' and 'Thanks, not interested' do not."""
    if BYE.match(line):
        return True
    m = SHORT_BYE.match(line)
    names = re.findall(r"[^\W\d_][\w'’-]*", m[1]) if m else []
    return bool(m) and len(names) <= 2 and all(w[0].isupper() for w in names) and not re.search(r"[\d?]", m[1])


def letter(page: str) -> str:
    """An email as lemlist keeps it, a page in HTML -> only what this person wrote, line by line, without the messages below it."""
    t = page or ""
    if re.search(r"<\w+[^>]*>", t):
        t = re.sub(r"<!--.*?-->|<(style|script|head|title)\b.*?</\1>", " ", t, flags=re.S | re.I)
        cut = OLD.search(t)
        t = t[:cut.start()] if cut and re.sub(r"<[^>]+>|&nbsp;|\s", "", t[:cut.start()]) else t
        t = html.unescape(re.sub(r"<[^>]+>", "", BREAK.sub("\n", re.sub(r"</p>", "\n</p>" if "MsoNormal" not in page else "</p>", re.sub(r"\s+", " ", t), flags=re.I))))
    lines = [re.sub(r"[ \t\xa0\u200b\ufeff]+", " ", x).strip() for x in t.replace("\r", "").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", own_words("\n".join(lines))).strip()


def _only_hello(lines: list[str]) -> bool:
    """'Dear Pat,' or 'Pat,' and nothing else so far."""
    said = [x for x in lines if x.strip()]
    return len(said) == 1 and bool(re.fullmatch(HELLO, said[0] + "\n") or re.fullmatch(r"\W*[^\W\d_][\w'’-]*(?: [^\W\d_][\w'’-]*){0,2}\s*[,!]", said[0]) and said[0].strip()[0].isupper())


def body(text: str) -> str:
    """The answer without the name, the address and the legal lines below it. They hold words like 'please contact'.
    'Many thanks.' can also open a letter: right below the greeting, or when a sentence and a real goodbye still follow. Then it ends nothing."""
    lines = text.splitlines()
    for n, line in enumerate(lines):
        if not any(lines[:n]) or not goodbye(line):
            continue
        if not BYE.match(line):
            end = next((i for i in range(n + 1, len(lines)) if BYE.match(lines[i])), n)
            if (_only_hello(lines[:n]) and any(x.strip() for x in lines[n + 1:])) or any(len(x.split()) >= 6 for x in lines[n + 1:end]):
                continue
        return "\n".join(lines[:n]).strip() or text
    return text.strip() or text


def gist(text: str, most: int = 200) -> str:
    """What they said, for a list: one line without the greeting, the polite start and the signature."""
    t = body(own_words(text)).strip()
    for start in (HELLO, POLITE):
        t = start.sub("", t, count=1) or t
    return re.sub(r"\s+", " ", t)[:most].strip()


def sort(text: str, whole: bool = False) -> str:
    """-> the kind of answer. whole: the complete answer and not only its first words. Without a clear word it stays 'read'."""
    t = own_words(text)
    hit = next((k for k, v in KINDS.items() if v["find"] and v["find"].search(t)), "read")
    if not whole and hit not in ("stop", "away") and len(t) < CFG["short_reply"]:      # 'Hi,' or 'No' cut off after the first line says nothing
        return "read"
    return hit


def next_day(state: str, today: dt.date, days: int | None = None) -> str:
    n = CFG["states"][state]["days"] if days is None else days
    return (today + dt.timedelta(days=n)).isoformat() if n else ""


def put(db, account: str, state: str, today: dt.date, why: str = "", next_at: str = "", who: str = "rules", days: int | None = None) -> bool:
    """Saves the state of one company. The rules never undo 'Never again', a meeting, or a rest that Pat chose."""
    old = db.execute("select state, by_who, next_at from talks where account_id = ?", (account,)).fetchone()
    if who == "rules" and old and (old["state"] == "Never again" or (old["state"] in ("Meeting set", "After the meeting") and state != "Never again")):
        return False
    if state not in CFG["states"] or not db.execute("select 1 from accounts where id = ?", (account,)).fetchone():
        return False
    db.execute("insert into talks(account_id, state, next_at, why, by_who) values (?,?,?,?,?) on conflict (account_id) do update set state = excluded.state, next_at = excluded.next_at, why = excluded.why, by_who = excluded.by_who, at = current_timestamp",
               (account, state, next_at or next_day(state, today, days), why[:500], who))
    return True


def holds(talk: dict | None, today: dt.date) -> tuple[str, str] | None:
    """-> (state on the Outreach page, why) as long as nobody there may get a cold message"""
    h = talk and CFG["states"].get(talk["state"], {}).get("holds")
    if not h:
        return None
    if talk["state"] == "Resting":
        d = day(talk["next_at"])
        if not d or d <= today:
            return None                                                                # their date is here
        return h[0], f"{h[1]} until {d:%-d %B %Y}" + (f": {talk['why']}" if talk["why"] else "") + "."
    return h[0], h[1]


def due(talk: dict, today: dt.date) -> str:
    """'due': a date that Pat chose is here. 'quiet': they answered and nobody chose a date since. The rules put a date on every answer, so theirs asks nobody to do anything."""
    if not talk["next_at"] or talk["next_at"] > today.isoformat():
        return ""
    return "due" if talk["by_who"] == "Pat" else "quiet" if talk["state"] == "Talking" else ""


def went_out(db, m) -> str:
    """The day on which the first message really reached this person, '' when nothing did yet. Being in a campaign is not enough: it can be off, or the person waits there for the launch."""
    if m["state"] == "by hand":
        return m["sent_at"]
    p = db.execute("select email from people where id = ?", (m["person"],)).fetchone()
    days = [r[0] for r in db.execute("select date from contacts where account_id = ? and kind = 'written' and person in (?, ?) and date >= ?", (m["account_id"], m["person"], ((p and p["email"]) or m["person"]).lower(), m["sent_at"]))]
    days += [str(r[0])[:10] for r in db.execute("select done_at from launches where message_id = ? and state = 'done'", (m["id"],))]
    for r in db.execute("select events from campaign_people where lead_id = ? and lead_id <> ''", (m["lead_id"],)):
        days += [str(e["at"])[:10] for e in json.loads(r[0]) if e["what"] in ("sent", "invited")]
    return min(filter(None, days), default="")


def tick(db, today: dt.date) -> int:
    """No answer until the date: the next person gets a turn, and after that the company rests. The days count from the message that really went out. -> how many rest now"""
    n = 0
    for r in db.execute("select account_id, state from talks where state in ('In sequence', 'Next person') and next_at < ?", (today.isoformat(),)).fetchall():
        a = r["account_id"]
        if r["state"] == "In sequence":
            went = [went_out(db, m) for m in db.execute("select id, account_id, person, state, sent_at, lead_id from messages where account_id = ? and sent_at <> ''", (a,)).fetchall()]
            from_ = today.isoformat() if "" in went else max(went, default="")
            if from_ and (until := next_day("In sequence", day(from_))) >= today.isoformat():
                put(db, a, "In sequence", today, "Nothing went out yet" if "" in went else "Written to", until)
                continue
        if r["state"] == "In sequence" and 0 < len(written(db, a)) < CFG["next_person"]["people"] and _second(db, a):
            put(db, a, "Next person", today, "No answer from the first person")
        else:
            n += put(db, a, "Resting", today, "No answer to our messages" if r["state"] == "In sequence" else "Nobody started the second person")
    return n


def written(db, account: str) -> set[str]:
    """Everyone at this company who got texts from here."""
    return {r[0] for r in db.execute("select person from messages where account_id = ? and sent_at <> ''", (account,))}


def _second(db, account: str) -> bool:
    r = db.execute("select line from outreach where account_id = ?", (account,)).fetchone()
    line = json.loads(r[0]) if r else {}
    return any(p and p.get("contact_id") not in written(db, account) for p in (line.get("person"), line.get("second")))


def fill(text: str, **words) -> str:
    """Known words go in, unknown ones stay in [brackets] for Pat."""
    for k, v in words.items():
        text = text.replace("{" + k + "}", v or f"[{k}]")
    return text


def answer(kind: str, first: str, country: str = "", offer: str = "") -> str:
    a = CFG["answers"].get(kind)
    return fill(a["pl" if country == "Poland" else "en"], first=first, offer=offer[:1].lower() + offer[1:]) if a else ""


def prepare(meeting: dict, line: dict | None, replies: list[dict], texts: list[dict]) -> dict:
    """One page before the call. Only what we have, nothing is made up."""
    line, m, first = line or {}, CFG["meeting"], (meeting["name"].split() or [""])[0]
    return {"signal": line.get("happened", ""), "signal_date": line.get("date", ""), "link": line.get("link", ""), "offer": line.get("offer", ""), "ask": line.get("ask", ""),
            "said": [{"at": r["at"][:10], "name": f"{r['first']} {r['last']}".strip(), "text": own_words(r["text"] or r["preview"])} for r in replies],
            "wrote": [{"at": t["sent_at"][:10], "text": json.loads(t["fields"]).get("sigBody1") or json.loads(t["fields"]).get("liMessage", "")} for t in texts if t["sent_at"]],
            "questions": m["questions"], "careful": m["careful"], **{k: fill(m[k], first=first, time=meeting["clock"]) for k in ("agenda", "reminder", "missed", "after")}}
