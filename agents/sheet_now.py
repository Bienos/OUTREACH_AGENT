"""Agent helper, the tab COMPANIES NOW in the global Google Sheet: one row for each company we work on, as it stands today, and one column where Pat writes his decision.
The tab belongs to the engine. It brings the other columns up to date with each run and never touches the column of the decision, and it touches no other tab. A decision goes the same way as a press on the website (agents/closer.py), so all rules count for it, and nothing is sent from here.
A row is known by its Account ID in the first column, so the tab may be sorted and filtered. Off until Pat says yes: "on" under 'now' in config/sheet.json."""
import collections
import json
import os

from engine import company

from . import closer, store
from .sheet import CFG, Google, Trouble, letter

NOW = CFG["now"]
COLUMNS, TAB = NOW["columns"], NOW["tab"]
YOURS, SAID = COLUMNS.index(NOW["yours"]), COLUMNS.index(NOW["said"])
LAST = letter(len(COLUMNS) - 1)


class Own(Google):
    """What this helper may do on top: make its own tab and change cells in it. Every other tab, and the column of the decision, is refused here."""
    def make(self, name: str) -> None:
        self.new_tab(name)
        number = self.sizes()[name][0]
        self.put(f"'{name}'!A1:{LAST}1", [COLUMNS])
        yours = {"sheetId": number, "startRowIndex": 1, "startColumnIndex": YOURS, "endColumnIndex": YOURS + 1}
        self._ask("POST", ":batchUpdate", json={"requests": [
            {"updateSheetProperties": {"properties": {"sheetId": number, "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": SAID + 2}}, "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount"}},
            {"setDataValidation": {"range": yours, "rule": {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": w} for w in NOW["choices"]]}, "inputMessage": NOW["hint"], "showCustomUi": True}}},
            {"addProtectedRange": {"protectedRange": {"range": {"sheetId": number}, "unprotectedRanges": [yours], "description": "The engine fills this tab. Only the decision is yours.", "editors": {"users": [self.who]}}}}]})

    def set(self, rows: dict[int, list]) -> None:
        """rows: {number of the row in the sheet: all columns}. The column of the decision stays as it is."""
        data = [{"range": f"'{TAB}'!{letter(a)}{i}:{letter(b - 1)}{i}", "values": [row[a:b]]} for i, row in rows.items() for a, b in ((0, YOURS), (YOURS + 1, len(COLUMNS))) if a < b]
        for i in range(0, len(data), 1000):
            self._ask("POST", "/values:batchUpdate", json={"valueInputOption": "RAW", "data": data[i:i + 1000]})


def lines(db) -> dict[str, list]:
    """{company: its row, without the decision}"""
    talks = {r[0]: r[1] for r in db.execute("select account_id, state from talks")}
    answers = {r[0]: str(r[1])[:10] for r in db.execute("select account_id, max(at) from replies where account_id <> '' group by account_id")}
    firms = {r["account_id"]: dict(r) for r in db.execute("select account_id, name, country, sector, people, last_contact from lines where score is not null")}
    out = {}
    for r in db.execute("select account_id, state, score, line from outreach order by score desc, account_id").fetchall():
        a, x = firms.get(r["account_id"]), json.loads(r["line"])
        if a:
            p = x.get("person") or {}
            out[r["account_id"]] = {"Account ID": r["account_id"], "Company": a["name"], "Country": a["country"], "Sector": a["sector"], "Employees": a["people"] or "", "State": r["state"], "Why": x.get("state_why", ""), "Points": round(r["score"]), "Reason": x.get("happened", ""), "Reason date": x.get("date", ""),
                                    "Person": p.get("name", ""), "Job title": p.get("title", ""), "LinkedIn": p.get("linkedin", ""), "Last contact": a["last_contact"], "Last answer": answers.get(r["account_id"], ""), "Conversation": talks.get(r["account_id"], ""), "person": p.get("contact_id", "")}
    return out


def _read(api) -> list[list[str]]:
    """Every row under the head, as text. [] when the tab is not there yet"""
    if TAB not in api.sizes():
        return []
    head, *rows = api.get([f"'{TAB}'!A1:{LAST}"])[0] or [[]]
    if [str(h).strip() for h in head] != COLUMNS:
        raise Trouble(f"The first row of the tab {TAB} has other columns. Nothing was read or written.")
    return [[("" if v is None else str(v)).strip() for v in r] + [""] * (len(COLUMNS) - len(r)) for r in rows]


def _word(text: str) -> str | None:
    """'yes', 'Tak' -> approve. None for a word that we don't know"""
    return next((d for d, words in NOW["words"].items() if text.strip().lower() in words), None) if text.strip() else ""


def take(db, api=None, env=os.environ) -> dict:
    """What Pat wrote since the last look. Only a cell that changed counts, so a later press on the website is not turned back."""
    if not (api := _door(api, env)):
        return {"decisions": "off"}
    n, rows = collections.Counter(), _read(api)
    twice = {i for i, k in collections.Counter(r[0] for r in rows if r[0]).items() if k > 1}
    before, db.who = db.who, "sheet"
    try:
        known = {r["account_id"]: dict(r) for r in db.execute("select * from sheet_now")}
        now = {r["account_id"]: (r["state"], r["person"]) for r in db.execute("select account_id, state, person from outreach")}
        for r in rows:
            a, text, was = r[0], r[YOURS], known.get(r[0])
            if not was or a in twice or text == was["choice"]:
                n["twice in the tab, left out"] += a in twice and bool(text)
                continue
            what, (state, person) = _word(text), now.get(a, ("", ""))
            if what is None:
                said = NOW["says"]["unknown"]
            elif not person or person != was["person"]:
                said = NOW["says"]["changed"]
            elif what == "approve" and state != "Ready":
                said = NOW["says"]["not ready"]
            else:
                said = NOW["says"]["saved" if what else "taken back"] if closer.decide(db, a, person, what, "Written in the Google Sheet" if what else "") else NOW["says"]["changed"]
            n["saved" if said in (NOW["says"]["saved"], NOW["says"]["taken back"]) else "not saved"] += 1
            with db:
                db.execute("update sheet_now set choice = ?, said = ?, at = current_timestamp where account_id = ?", (text, said, a))
    finally:
        db.who = before
    return {k: v for k, v in n.items() if v} or {"decisions": "nothing new"}


def write(db, api=None, env=os.environ) -> dict:
    """Brings the rows that are there up to date, and adds companies that are new on our desk at the end. It deletes no row."""
    if not (api := _door(api, env)):
        return {"tab": "off"}
    all_, n = lines(db), {}
    if TAB not in api.sizes():
        api.make(TAB)
    rows = _read(api)
    said = {r["account_id"]: r["said"] for r in db.execute("select account_id, said from sheet_now")}
    cells = lambda x, a: [x.get(c, "") if c not in (NOW["yours"], NOW["said"]) else said.get(a, "") if c == NOW["said"] else "" for c in COLUMNS]
    change, here = {}, {r[0] for r in rows if r[0]}
    for i, r in enumerate(rows, 2):
        if r[0] in all_ or r[0] in said:                                                             # any other row is somebody's own
            new = cells(all_.get(r[0], {**dict(zip(COLUMNS, r)), "State": "Not now", "Why": NOW["says"]["gone"]}), r[0])
            new[0] = r[0]
            if [str(v) for k, v in enumerate(new) if k != YOURS] != [v for k, v in enumerate(r) if k != YOURS]:
                change[i] = new
    add = [(a, x) for a, x in all_.items() if a not in here and x["State"] in NOW["states"]][:max(0, NOW["most"] - len(here))]
    if change and [r[0] for r in _read(api)] != [r[0] for r in rows]:                                  # somebody sorts it right now
        return {"tab": "somebody is working in it, the next run tries again"}
    shown = [(a, all_[a]["person"]) for a in here if a in all_] + [(a, x["person"]) for a, x in add]
    with db:                                                                                         # first, so that a decision for the old person never counts for the new one
        db.executemany("insert into sheet_now(account_id, person) values (?,?) on conflict (account_id) do update set person = excluded.person", shown)
    if change:
        api.set(change)
        n["brought up to date"] = len(change)
    if add:
        number, size = api.sizes()[TAB]
        first, last = len(rows) + 2, len(rows) + 1 + len(add)
        if last > size:
            api.longer(number, last - size + CFG["more_rows"])
        api.set({i: cells(x, a) for i, (a, x) in enumerate(add, first)})
        n["added"] = len(add)
    return n or {"tab": "nothing new"}


def _door(api, env):
    book, secret = env.get("GLOBAL_SHEET_ID", "").strip(), env.get("GOOGLE_SHEETS_KEY", "").strip()
    return None if not NOW["on"] else api or (Own(book, secret) if book and secret else None)


def safely(work, db) -> dict:
    """Google may be away. Then the run goes on, and the next one tries again."""
    try:
        return work(db)
    except Trouble as e:
        return {"stopped": str(e)}
    except RuntimeError as e:
        return {"tries again": str(e)[:150]}
