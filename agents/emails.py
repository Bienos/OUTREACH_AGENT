"""Finding email addresses with Pat's own tool. 'file' makes the list of people who are ready and have no checked address. 'take' reads the same file when it comes back filled in.
It asks no service and sends nothing. An address counts as checked only when the file says so. Who must not be written to, and an address that bounced, stays out."""
import csv
import io
import json
import re
import zipfile

import openpyxl

from engine import company, import_people, people
from engine.text import domain, key, plain, slug

from . import store

CFG = json.loads((store.ROOT / "config" / "emails.json").read_text())
ADDRESS = re.compile(r"[a-z0-9._%+'-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}")
FROM_SIGNAL = "the signal"


def _stop(db) -> set:
    return {r[0] for r in db.execute("select value from blocks")}


def _name(line: dict, known: dict) -> tuple[str, str]:
    p = line["person"]
    if k := known.get(p["contact_id"]):
        return k["first"], k["last"]
    return tuple((p["name"].split(" ", 1) + [""])[:2])


def waiting(db) -> list[dict]:
    """The lines whose person still needs an address, the best first. Who was skipped or put off by a person is not in it."""
    stop, no = _stop(db), {(r["account_id"], r["person"]) for r in db.execute("select account_id, person from decisions where decision in ('skip', 'later')")}
    never = {r[0] for r in db.execute("select id from people where may_write = 'no'")}
    out = []
    for r in db.execute(f"select line from outreach where person <> '' and state in ({', '.join('?' * len(CFG['states']))}) order by score desc, account_id", CFG["states"]):
        line = json.loads(r[0])
        p = line.get("person")
        if p and not (p["email"] and p["email_state"] == "Verified") and (line["account_id"], p["contact_id"]) not in no and p["contact_id"] not in never and (slug(p["linkedin"]) or "-") not in stop:
            out.append(line)
    return out


def file(db) -> str:
    known = {r["id"]: r for r in db.execute("select id, first, last from people where id in (select person from outreach)")}
    safe = lambda t: "'" + t if t[:1] in tuple("=+-@") else t                                # a name must not become a formula in Excel
    f = io.StringIO()
    w = csv.DictWriter(f, CFG["columns"])
    w.writeheader()
    for x in waiting(db):
        p, (first, last) = x["person"], _name(x, known)
        row = {"Contact ID": p["contact_id"], "Account ID": x["account_id"], "First name": first, "Last name": last, "Job title": p["title"], "Company": x["company"], "Company domain": domain(x["website"]), "Account country": x["country"],
               "Contact country": p["country"], "LinkedIn URL": p["linkedin"], "Email we have": p["email"], "Why email needed": "Not checked yet" if p["email"] else "No address yet"}
        w.writerow({k: safe(v or "") for k, v in row.items()})
    return "\ufeff" + f.getvalue()                                                             # the mark tells Excel that ä and ł are written in UTF-8


def _table(data: bytes) -> list[list[str]]:
    """The rows of a CSV or a small Excel file. A big Excel file is the lead database, and that is for the engine."""
    if data[:4] == b"PK\x03\x04":
        if len(data) > 3_000_000:
            return []
        try:
            sheet = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
            return [[str(c if c is not None else "").strip() for c in r] for r, _ in zip(sheet.iter_rows(values_only=True), range(CFG["most_rows"] + 2))]
        except (zipfile.BadZipFile, KeyError, ValueError, IndexError):
            return []
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")                                               # how Excel saves a CSV on some computers
    first = text.split("\n", 1)[0]
    try:
        return [[c.strip() for c in r] for r, _ in zip(csv.reader(io.StringIO(text), delimiter=max(",;\t", key=first.count)), range(CFG["most_rows"] + 2))]
    except csv.Error:
        return []


def read(data: bytes) -> list[dict] | None:
    """The rows of a file that came back, or None when it is another file. The tab LEADS always has the column Employer check, this file never."""
    head = data[:4000].lower()
    if data[:4] != b"PK\x03\x04" and (b"contact id" not in head or b"employer check" in head):
        return None                                                                            # so that the big tab LEADS is not read here
    rows = _table(data)
    heads = [h.lower() for h in rows[0]] if rows else []
    where = {f: [heads.index(n.lower()) for n in names if n.lower() in heads] for f, names in CFG["back"].items()}
    if not where["id"] or not where["email"] or any(h.startswith("employer check") for h in heads):
        return None
    return [{f: next((r[i] for i in at if i < len(r) and r[i]), "") for f, at in where.items()} for r in rows[1:] if any(r)]


def state_of(word: str) -> str:
    """Verified, Unverified, or '' for an address that must not be used"""
    word = word.strip().lower()
    return "Verified" if re.search(CFG["good"], word) else "" if re.search(CFG["bad"], word) else "Unverified"


def _bring(db, line: dict) -> str:
    """Somebody whom we knew only from a signal gets a row of their own, as with Find people. What was decided for them goes along. -> the new id"""
    p, a = line["person"], line["account_id"]
    first, last = _name(line, {})
    new = "found:" + (slug(p["linkedin"]) or f"{a}:{key(first + last)}")
    r = {"id": new, "account_id": a, "first": first, "last": last, "title": p["title"], "team": people.team(p["title"]), "level": people.level(p["title"]), "country": p["country"], "linkedin": p["linkedin"], "search": plain(f"{first} {last}")}
    db.execute(f"insert or ignore into people({', '.join(r)}) values ({', '.join('?' * len(r))})", tuple(r.values()))
    db.execute("insert or ignore into found_people(person_id, source, link) values (?,?,?)", (new, FROM_SIGNAL, line["link"]))
    import_people.follow(db, p["contact_id"], new)
    return new


def take(db, data: bytes, today=None) -> str | None:
    """None when this is another file. Else what came in, in words, and it is saved."""
    rows = read(data)
    if rows is None:
        return None
    if len(rows) > CFG["most_rows"]:
        say, touched = f"Nothing was saved. The file has more than {CFG['most_rows']:,} rows.", set()
    else:
        say, touched = _save(db, rows)
    with db:
        db.execute("insert into uploads(kind, data, state, say, done_at) values ('emails', '', ?, ?, current_timestamp)", ("done" if touched or not rows else "failed", say))
    if len(touched) <= CFG["refresh_now"]:
        for a in sorted(touched):
            company.refresh(db, a, today)
    return say


def _save(db, rows: list[dict]) -> tuple[str, set]:
    stop, touched = _stop(db), set()
    bounced = {r[0].lower() for r in db.execute("select email from campaign_people where email <> '' and events like '%bounced%'")}
    by_id = {r["id"]: dict(r) for r in db.execute("select id, account_id, linkedin, email, email_state, may_write from people")}
    by_link = {(p["account_id"], slug(p["linkedin"])): p for p in by_id.values() if p["linkedin"]}
    lines = {x["person"]["contact_id"]: x for r in db.execute("select line from outreach where person like 'signal:%'") for x in [json.loads(r[0])] if x.get("person")}
    n = dict.fromkeys(("Verified", "Unverified", "no address in the row", "not an email address", "the tool says it does not work", "it bounced before", "must not be written to", "we have a verified one already", "we don’t know this person"), 0)
    with db:
        for r in rows:
            mail, state = r["email"].lower().removeprefix("mailto:"), state_of(r["state"])
            p = by_id.get(r["id"]) or by_link.get((r["account"], slug(r["linkedin"]) or "-"))
            line = None if p else lines.get(r["id"])
            if not mail:
                why = "no address in the row"
            elif not ADDRESS.fullmatch(mail):
                why = "not an email address"
            elif not state:
                why = "the tool says it does not work"
            elif mail in bounced or p and p["email_state"] == "Bounced" and mail == (p["email"] or "").lower():
                why = "it bounced before"
            elif not p and not line:
                why = "we don’t know this person"
            elif mail in stop or "@" + mail.split("@")[1] in stop or (slug((p or line["person"])["linkedin"]) or "-") in stop or p and p["may_write"] == "no":
                why = "must not be written to"
            elif p and p["email"] and p["email_state"] == "Verified":
                why = "we have a verified one already"
            else:
                why, i, a = state, p["id"] if p else _bring(db, line), (p or line)["account_id"]
                db.execute("update people set email = ?, email_state = ? where id = ?", (mail, state, i))
                db.execute("insert into found_emails(person_id, email, state) values (?,?,?) on conflict (person_id) do update set email = excluded.email, state = excluded.state, at = current_timestamp", (i, mail, state))
                touched.add(a)
            n[why] += 1
    say = f"Email addresses: {n.pop('Verified'):,} verified and {n['Unverified']:,} not checked were saved."
    if n.pop("Unverified"):
        say += " Who is not checked gets no email. When your tool did check them, write Verified in the column Email status and drop the file again."
    left = [f"{v:,}: {k}" for k, v in n.items() if v]
    return say + (" Left out: " + ", ".join(left) + "." if left else ""), touched
