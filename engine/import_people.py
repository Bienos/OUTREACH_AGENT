"""Private CSV files -> the tables people, blocks, contacts and signal_details. All four files are read and checked first, then saved together or not at all.
It never touches 'committee' and 'signal_reviews': what Pat chose or marked stays."""
import collections
import csv
import datetime as dt
import json
import pathlib
import re

from .lead_sheet import DOUBT
from .text import day, key, plain, slug

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "import.json").read_text())
DAILY = "Daily check"                                                                                                       # the source that agents/guard.py writes. Its rows are fresher than any file
FILES = ["people", "blocks", "contacts", "signal_details"]
UPDATE = {"people": ("id", ["account_id", "first", "last", "title", "team", "level", "country", "linkedin", "email", "email_state", "since", "may_write", "why_not", "search"]),
          "signal_details": ("signal_id", ["account_id", "category", "text", "means", "proof", "can_use", "fits", "country", "person", "title", "sure", "why", "linkedin", "email", "ask", "offer", "watch"])}


def _name(header: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (header or "").lower()).strip("_")


def read(path: pathlib.Path, what: str) -> tuple[list[dict], list[str]]:
    """-> (rows with our field names, columns that we do not use)"""
    c = CFG[what]
    with open(path, encoding="utf-8-sig", newline="") as f:
        first = f.readline()
        f.seek(0)
        table = csv.reader(f, delimiter=";" if first.count(";") > first.count(",") else ",")
        heads = [_name(h) for h in next(table, [])]
        where = {field: next((heads.index(n) for n in names if n in heads), None) for field, names in c["columns"].items()}
        lost = [f for f in c["needed"] if where[f] is None]
        if what == "people" and where["name"] is None and (where["first"] is None or where["last"] is None):
            lost.append("name, or first and last name")
        if what == "blocks" and where["email"] is None and where["linkedin"] is None and where["value"] is None:
            lost.append("email or linkedin")
        if lost:
            raise SystemExit(f"{path.name}: no column for {', '.join(lost)}. The file has: {', '.join(heads) or 'nothing'}. Add the right name in config/import.json. Nothing was saved.")
        rows = [{f: (r[i].strip() if i is not None and i < len(r) else "") for f, i in where.items()} for r in table if any(x.strip() for x in r)]
    if not rows:
        raise SystemExit(f"{path.name} has no rows. Nothing was saved.")
    return rows, [h for i, h in enumerate(heads) if i not in where.values()]


def link(url: str) -> str:
    return url if not url or re.match(r"https?://", url, re.I) else "https://" + url.lstrip("/") if re.match(r"([a-z]+\.)?linkedin\.com/", url, re.I) else ""


def people(rows: list[dict], accounts: set) -> tuple[list[dict], collections.Counter]:
    out, skipped = {}, collections.Counter()
    for r in rows:
        first, last = (r["first"], r["last"]) if r["first"] or r["last"] else (r.get("name", "").split(" ", 1) + [""])[:2]
        if r["account_id"] not in accounts:
            skipped["the company is not in the database"] += 1
            continue
        if not key(first + last):
            skipped["no name"] += 1
            continue
        url = link(r["linkedin"])
        i = r["id"] or f"{r['account_id']}:{slug(url) or key(first + last)}"
        write = {"yes": "yes", "true": "yes", "1": "yes", "": "yes"}.get(r["may_write"].lower(), "no")                       # any other word is taken as a no
        if i in out:
            skipped["the same person twice"] += 1
            if write == "no":                                                                                               # a no in one of two rows counts
                out[i].update(may_write="no", why_not=out[i]["why_not"] or r["why_not"])
            continue
        out[i] = {**{f: r[f] for f in ("account_id", "title", "team", "level", "country", "since", "why_not")}, "id": i, "first": first, "last": last, "linkedin": url, "email": "" if r["email_state"].lower().startswith("invalid") else r["email"].lower(), "email_state": r["email_state"].capitalize(), "may_write": write, "search": plain(f"{first} {last}"),
                  "refused": r["email"].lower() if r["email_state"].lower().startswith("invalid") else ""}                 # not saved, see ours()
    return list(out.values()), skipped


def ours(r: dict, found: dict | None) -> bool:
    """True when the address that Pat's own tool found is better than what the file says. The file wins when it has a checked one, and when it says that exactly this address does not work."""
    if not found or r["email"] and r["email_state"] == "Verified" or r["refused"] == found["email"]:
        return False
    return not r["email"] or found["state"] == "Verified"


def keep(db, rows: list[dict], skipped: collections.Counter) -> list[dict]:
    """A newer file must not undo what we learned: a person who must not be written to stays that way, an address that bounced does not come back, and one that Pat's tool found stays. Only people who changed are given back."""
    found = {r["person_id"]: r for r in db.execute("select person_id, email, state from found_emails")}
    names, out = UPDATE["people"][1], []
    was = {r["id"]: tuple(r[n] for n in names) for r in db.execute(f"select id, {', '.join(names)} from people")}
    for r in rows:
        if old := dict(zip(names, was.get(r["id"], ()))):
            if old["may_write"] == "no" and r["may_write"] == "yes" and old["why_not"] != DOUBT:
                r.update(may_write="no", why_not=old["why_not"])
                skipped["still not to be written to, as before"] += 1
            if old["email_state"] == "Bounced" and r["email"]:
                r.update(email="", email_state="Bounced")
                skipped["address left out, it bounced"] += 1
            elif old["email_state"] != "Bounced" and ours(r, found.get(r["id"])):
                r.update(email=found[r["id"]]["email"], email_state=found[r["id"]]["state"])
            if tuple(r[n] for n in names) == was[r["id"]]:
                continue
        out.append(r)
    return out


def blocks(rows: list[dict]) -> tuple[list[dict], collections.Counter]:
    out, skipped = {}, collections.Counter()
    for r in rows:
        found = [("email", r["email"].lower()), ("linkedin", slug(r["linkedin"]))]
        if r["value"]:
            found.append(("email", r["value"].lower()) if "@" in r["value"] else ("linkedin", slug(r["value"])))
        found = [x for x in found if x[1]]
        if not found:
            skipped["no email and no profile"] += 1
        elif all(x in out for x in found):
            skipped["the same email or profile twice"] += 1
        for k, v in found:
            out.setdefault((k, v), {"kind": k, "value": v, "note": r["note"], "source": r["source"]})
    return list(out.values()), skipped


def contacts(rows: list[dict], accounts: set) -> tuple[list[dict], collections.Counter]:
    words = {w: k for k, ws in CFG["contacts"]["kinds"].items() for w in ws}
    strange = sorted({r["kind"] for r in rows if _name(r["kind"]).replace("_", " ") not in words})
    if strange:                                                                                                             # a client that we do not recognise would look free to write to
        raise SystemExit(f"contact_history.csv: we don't know what these mean: {', '.join(strange[:12]) or 'an empty kind'}. Add them to 'kinds' in config/import.json. Nothing was saved.")
    out, skipped = {}, collections.Counter()
    for r in rows:
        if r["account_id"] not in accounts:
            skipped["the company is not in the database"] += 1
            continue
        date = day(r["date"])
        c = {"account_id": r["account_id"], "person": r["person"], "kind": words[_name(r["kind"]).replace("_", " ")], "date": date.isoformat() if date else "", "what": r["what"], "source": r["source"]}
        if r["date"] and not date:
            skipped["saved without the date, we could not read it"] += 1
        k = tuple(c[f] for f in ("account_id", "person", "kind", "date", "what"))
        if k in out:
            skipped["the same line twice"] += 1
        out[k] = c
    return list(out.values()), skipped


def signal_details(rows: list[dict], signals: dict) -> tuple[list[dict], collections.Counter]:
    out, skipped = {}, collections.Counter()
    for r in rows:
        i = int(r["signal_id"]) if r["signal_id"].isascii() and r["signal_id"].isdigit() else None
        if i not in signals:
            skipped["the signal is not in the database"] += 1
        elif signals[i] != r["account_id"]:
            skipped["the signal belongs to another company in the database"] += 1
        else:
            skipped["the same signal twice"] += i in out
            out[i] = {**r, "signal_id": i, "linkedin": link(r["linkedin"])}
    return list(out.values()), +skipped


def save(db, table: str, rows: list[dict]) -> None:
    if not rows:
        return
    names = list(rows[0])
    end = ""
    if table in UPDATE:
        k, fields = UPDATE[table]
        end = f" on conflict ({k}) do update set " + ", ".join(f"{f} = excluded.{f}" for f in fields)
    db.executemany(f"insert {'' if end else 'or ignore '}into {table}({', '.join(names)}) values ({', '.join('?' * len(names))}){end}", [tuple(r[n] for n in names) for r in rows])


def follow(db, old: str, new: str) -> None:
    """A person got another id. What was decided and written for them goes along."""
    for t in ("decisions", "ways", "messages", "committee", "meetings", "contacts"):
        db.execute(f"update {t} set person = ? where person = ?", (new, old))
    db.execute("update history set person = ? where person = ?", (new, old))
    for t in ("person_keys", "jobs"):
        db.execute(f"update {t} set person_id = ? where person_id = ?", (new, old))
    db.execute("update treg set person_id = ? where person_id = ? and not exists (select 1 from treg where person_id = ?)", (new, old, new))      # nobody is paid for twice


def _same_person(db, rows: list[dict]) -> int:
    """Someone whom the button Find people brought before is in the file now. The row from the file stays, and what was decided and written for the person goes along."""
    by_id = {r["id"]: r for r in rows}
    found = {(r["account_id"], slug(r["linkedin"])): r["id"] for r in db.execute("select id, account_id, linkedin from people where id like 'found:%'").fetchall()}
    pairs = [(r["id"], found[k]) for r in rows for k in [(r["account_id"], slug(r["linkedin"]))] if k[1] and k in found and found[k] != r["id"]]
    for new, old in pairs:
        follow(db, old, new)
        if mail := db.execute("select email, state from found_emails where person_id = ?", (old,)).fetchone():             # the address goes along too
            if ours(by_id[new], mail):
                db.execute("update people set email = ?, email_state = ? where id = ?", (mail["email"], mail["state"], new))
            db.execute("insert or ignore into found_emails(person_id, email, state) values (?,?,?)", (new, mail["email"], mail["state"]))
            db.execute("delete from found_emails where person_id = ?", (old,))
        if no := db.execute("select why_not from people where id = ? and may_write = 'no'", (old,)).fetchone():           # a no stays a no
            db.execute("update people set may_write = 'no', why_not = ? where id = ?", (no[0], new))
        db.execute("delete from found_people where person_id = ?", (old,))
        db.execute("delete from people where id = ?", (old,))
    return len(pairs)


def load(db, given: dict[str, list[dict]], checked: str = "") -> dict:
    """given: rows per file, with our field names. checked: the day the contact history was taken from Pipedrive and lemlist. It is about all companies, also the ones without a line in it. Saves them together. -> what came in and what was skipped"""
    accounts = {r[0] for r in db.execute("select id from accounts")}
    signals = {r[0]: r[1] for r in db.execute("select id, account_id from signals")}
    known_as = {r["theirs"]: r["ours"] for r in db.execute("select ours, theirs from sheet_rows where tab = 'accounts' and state <> 'writing' order by ours desc") if r["theirs"] not in accounts and r["ours"] in accounts}      # the engine's own companies have another number in the sheet (agents/sheet.py)
    make = {"people": lambda r: people([{**x, "account_id": known_as.get(x["account_id"], x["account_id"])} for x in r], accounts), "blocks": blocks, "contacts": lambda r: contacts(r, accounts), "signal_details": lambda r: signal_details(r, signals)}
    done = {t: make[t](given[t]) for t in FILES if t in given}
    with db:
        for t, (rows, _) in done.items():
            if t == "contacts":                                                                                             # a deal that is closed since the last file must go. What we wrote stays
                db.execute("delete from contacts where kind <> 'written' and source <> ?", (DAILY,))
            save(db, t, [{f: r[f] for f in ("id", *UPDATE[t][1])} for r in keep(db, rows, done[t][1])] if t == "people" else rows)
            if t == "people":
                _same_person(db, rows)
        if "contacts" in given and day(checked):
            db.executemany("insert into company_checks(account_id, checked_at) values (?,?) on conflict (account_id) do update set checked_at = excluded.checked_at where excluded.checked_at > company_checks.checked_at", [(a, checked) for a in accounts])
    return {t: {"read": len(given[t]), "saved": len(rows), "skipped": dict(skipped)} for t, (rows, skipped) in done.items()}


def run(db, folder: str, checked: str = "", say=print) -> dict:
    given, history, today = {}, pathlib.Path(folder) / CFG["contacts"]["file"], dt.date.today().isoformat()
    if checked and (not day(checked) or checked > today):
        raise SystemExit(f"{checked} is not a day in the past, such as 2026-12-29. Nothing was saved.")
    if not checked and history.exists():
        checked = min(dt.date.fromtimestamp(history.stat().st_mtime).isoformat(), today)
    for t in FILES:
        path = pathlib.Path(folder) / CFG[t]["file"]
        if not path.exists():
            say(f"{path.name}: not in {folder}, left out")
            continue
        given[t], unused = read(path, t)
        if unused:
            say(f"{path.name}: columns that we do not use: {', '.join(unused)}")
    if not given:
        raise SystemExit(f"None of the files is in {folder}.")
    for field, known in CFG["words_we_know"].items():
        new = collections.Counter(r[field] for r in given.get("signal_details", []) if r[field] and not any(r[field].startswith(k) for k in known))
        if new:
            say(f"signal_details.csv: words in '{field}' that the score does not know, please check: {', '.join(f'{w} ({n})' for w, n in new.most_common(8))}")
    out = load(db, given, checked)
    if "contacts" in given:
        say(f"Pipedrive and lemlist count as checked on {checked}, for all companies in the database")
    for t, r in out.items():
        say(f"{CFG[t]['file']}: {r['read']:,} rows read, {r['saved']:,} saved" + "".join(f"; {n:,} × {why}" for why, n in r["skipped"].items()))
    return out
