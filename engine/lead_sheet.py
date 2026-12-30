"""The lead database as a download (CSV of the tab LEADS, or Excel) -> people.csv, ready for 'run.py people'. It reads a file on this computer and never opens the Google Sheet."""
import collections
import csv
import pathlib

import openpyxl

COLUMNS = {"person_id": "Contact ID", "account_id": "Account ID", "first_name": "First name", "last_name": "Last name", "job_title": "Job title", "team": "Persona", "level": "Seniority", "country": "Contact country",
           "linkedin": "LinkedIn URL", "email": "Work email", "email_state": "Email status"}          # a heading may go on after these words: 'Employer check (export 21 Dec)'
DOUBT = "Check first if they still work there"
CHECKS = {"employer": "Employer check", "mail": "Email verification"}


def _lines(path: pathlib.Path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        first = f.readline()
        f.seek(0)
        yield from csv.reader(f, delimiter=";" if first.count(";") > first.count(",") else ",")


def _table(path: pathlib.Path, tab: str):
    """-> (where each column is, the rows below the headings)"""
    if path.suffix.lower() == ".csv":
        name, rows = tab, _lines(path)
    else:
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        name = next((n for n in book.sheetnames if n.strip().lower() == tab.lower()), None)
        if not name:
            raise SystemExit(f"{path.name} has no tab {tab}. It has: {', '.join(book.sheetnames)}.")
        rows = book[name].iter_rows(values_only=True)
    for n, row in enumerate(rows):
        heads = [str(c or "").strip().lower() for c in row]
        find = lambda words: next((i for i, h in enumerate(heads) if h.startswith(words.lower())), None)
        if find("Contact ID") is not None:
            where = {f: find(w) for f, w in {**COLUMNS, **CHECKS}.items()}
            lost = [{**COLUMNS, **CHECKS}[f] for f, i in where.items() if i is None]
            if lost:                                                                              # without the checks a wrong address would look fine
                raise SystemExit(f"The tab {name} has no column {', '.join(lost)}. Nothing was written.")
            return where, rows
        if n > 20:
            break
    raise SystemExit(f"The tab {name} has no row with the heading Contact ID. Nothing was written.")


def person(get) -> dict:
    """Everyone comes along, because the buying committee shows them too. Who may not be written to says so."""
    p = {f: get(f) for f in COLUMNS}
    if get("mail").startswith("Clay:"):                                                           # marked as: do not send to this address
        p["email_state"] = "Invalid"                                                              # the import then leaves the address out, and knows which one it was
    doubt = get("employer").startswith("Check employer")
    return {**p, "may_write": "no" if doubt else "yes", "why_not": DOUBT if doubt else ""}


def run(source: str, folder: str = "data/", say=print) -> dict:
    path, out = pathlib.Path(source), pathlib.Path(folder) / "people.csv"
    if not path.exists() or path.suffix.lower() not in (".xlsx", ".csv"):
        raise SystemExit(f"{source} is not a CSV or Excel file. In Google Sheets open the tab LEADS and choose File, Download, Comma-separated values (.csv).")
    if out.exists():
        raise SystemExit(f"{out} is already there. Move it away first, so that nothing is lost.")
    where, rows = _table(path, "LEADS")
    people, n = [], collections.Counter()
    for row in rows:
        if not any(c not in (None, "") for c in row):
            continue
        n["rows read"] += 1
        p = person(lambda f: str(row[where[f]] if where[f] < len(row) and row[where[f]] is not None else "").strip())
        if not p["person_id"] or not p["account_id"]:
            n["left out, no Contact ID or Account ID"] += 1
            continue
        n["people"] += 1
        n["of them: don't write"] += p["may_write"] == "no"
        people.append(p)
    if not people:
        raise SystemExit("The tab LEADS has no people. Nothing was written.")
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, list(people[0]))
        w.writeheader()
        w.writerows(people)
    say(f"{out}: " + ", ".join(f"{v:,} {k}" for k, v in n.items()))
    return dict(n)
