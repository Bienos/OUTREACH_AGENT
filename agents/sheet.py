"""Agent helper, the Sheet. It puts what the engine found into Pat's global lead database in Google Sheets: new companies into ACCOUNTS, the people it found into LEADS, the signals into BUYING SIGNALS.
It only adds rows below the last one. It never changes or deletes a row that is there, and it leaves the column Send to Clay alone: that is the work of agents/clay.py, with its own limit.
The table 'sheet_rows' remembers which row of the sheet is which of ours, so nothing goes in twice, and the people come back to the right company when the tab LEADS is loaded again (engine/import_people.py)."""
import collections
import datetime as dt
import json
import os
import re
import urllib.parse as up

from engine import company, outreach, score
from engine.match import Accounts, match
from engine.text import alike, domain, key, slug

from . import store, watcher

CFG = json.loads((store.ROOT / "config" / "sheet.json").read_text())
TABS = CFG["tabs"]
SCOPE, HOST = "https://www.googleapis.com/auth/spreadsheets", "https://sheets.googleapis.com/v4/spreadsheets/"


class Trouble(Exception):
    """Something that Pat has to know, in words for the website. It never holds a key."""


class Google:
    """The five questions that this helper asks. Nothing here can change or delete a cell that has something in it, see 'put'. Only a tick box can be pressed, see 'tick'."""
    def __init__(self, book: str, secret: str):
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
        try:
            who = service_account.Credentials.from_service_account_info(json.loads(secret), scopes=[SCOPE])
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Trouble("GOOGLE_SHEETS_KEY is not the whole key file of a Google service account.") from None
        self.who, self.url, self.s = who.service_account_email, HOST + up.quote(book, safe=""), AuthorizedSession(who)

    def _ask(self, how: str, path: str, **k) -> dict:
        from google.auth.exceptions import RefreshError
        try:
            r = self.s.request(how, self.url + path, timeout=120, **k)
        except RefreshError:
            raise Trouble("Google did not accept the key in GOOGLE_SHEETS_KEY.") from None
        if r.status_code == 403 and "SERVICE_DISABLED" in r.text:
            raise Trouble("The Google Sheets API is not switched on in the Google project of the key.")
        if r.status_code in (403, 404):
            raise Trouble(f"Google does not let the engine into the sheet. Share it with {self.who} as Editor, and check GLOBAL_SHEET_ID.")
        if r.status_code != 200:
            raise RuntimeError(f"Google answered {r.status_code}")
        return r.json()

    def sizes(self) -> dict[str, tuple[int, int]]:
        """{tab: (its number, how many rows it has)}"""
        a = self._ask("GET", "", params={"fields": "sheets.properties(sheetId,title,gridProperties.rowCount)"})
        return {p["title"]: (p["sheetId"], p["gridProperties"]["rowCount"]) for x in a["sheets"] for p in [x["properties"]] if "gridProperties" in p}

    def get(self, ranges: list[str], formulas=False) -> list[list[list]]:
        a = self._ask("GET", "/values:batchGet", params={"ranges": ranges, "valueRenderOption": "FORMULA" if formulas else "UNFORMATTED_VALUE"})
        return [x.get("values", []) for x in a["valueRanges"]]

    def longer(self, number: int, rows: int) -> None:
        self._ask("POST", ":batchUpdate", json={"requests": [{"appendDimension": {"sheetId": number, "dimension": "ROWS", "length": rows}}]})

    def new_tab(self, name: str) -> None:
        self._ask("POST", ":batchUpdate", json={"requests": [{"addSheet": {"properties": {"title": name}}}]})

    def tick(self, cells: list[str]) -> None:
        """Presses tick boxes, only for the Clay step (agents/clay.py)."""
        self._ask("POST", "/values:batchUpdate", json={"valueInputOption": "RAW", "data": [{"range": c, "values": [[True]]} for c in cells]})

    def put(self, area: str, rows: list[list]) -> None:
        """RAW: a name that starts with = stays a name. None leaves the cell as it is, so the formulas of the sheet can fill it."""
        self._ask("POST", "/values:batchUpdate", json={"valueInputOption": "RAW", "data": [{"range": area, "values": rows}]})


def letter(n: int) -> str:
    """0 -> A, 26 -> AA"""
    out, n = "", n + 1
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def number(day: dt.date | None) -> int | None:
    """A date the way Google Sheets keeps it, so that the format of the column shows it as a date."""
    return (day - dt.date(1899, 12, 30)).days if day else None


class Tab:
    """One tab of the sheet: where its columns are, which rows are there, and where the next one goes."""
    def __init__(self, api, what: str, sizes: dict, given=()):
        self.api, self.c = api, TABS[what]
        self.name = self.c["tab"]
        if self.name not in sizes:
            raise Trouble(f"The sheet has no tab {self.name}.")
        self.number, self.rows = sizes[self.name]
        head, *second = api.get([f"'{self.name}'!1:2"], formulas=True)[0] or [[]]
        self.at = {str(h).strip(): i for i, h in reversed([*enumerate(head)]) if str(h).strip()}
        if lost := [h for h in [*self.c["read"], self.c["reach"]] if h not in self.at]:
            raise Trouble(f"The tab {self.name} has no column {', '.join(lost)} in its first row. Nothing was added.")
        cell = str((second[0] if second else [])[self.at[self.c["reach"]]:][:1] or "")
        ends = re.search(r"(?<![!$\w])\$?[A-Z]+\$?2:\$?[A-Z]+\$?(\d*)", cell)                      # 'B2:B52145'. 'B2:B' has no end, and 'ACCOUNTS!A2:N15000' is another tab
        self.reach = int(ends[1]) if ends and ends[1] else None
        cols = api.get([f"'{self.name}'!{letter(self.at[h])}2:{letter(self.at[h])}" for h in self.c["read"]])
        n = max(map(len, cols), default=0)
        text = lambda col, i: str(col[i][0]).strip() if i < len(col) and col[i] else ""
        self.there = [dict(zip(self.c["read"], (text(c, i) for c in cols))) for i in range(n)]
        self.next = n + 2                                                                        # below the last row that has something in one of these columns
        ids = [int(m[1]) for r in self.there for m in [re.fullmatch(self.c["letter"] + r"(\d+)", r[self.c["id"]])] if m]
        self.last = max(ids, default=0)
        self.ids, self.new = {r[self.c["id"]] for r in self.there} - {""}, []
        self.last = max([self.last, *(int(m[1]) for x in given for m in [re.fullmatch(self.c["letter"] + r"(\d+)", x)] if m)])          # a number that we gave away once is never given again, also when somebody deleted its row

    def room(self) -> int:
        """How many rows still fit above the end of the formulas"""
        return max(self.reach - self.next - len(self.new) + 1, 0) if self.reach else 10**9

    def add(self, row: dict) -> str:
        """Keeps a new row for 'write'. -> its id"""
        i = f"{self.c['letter']}{self.last + len(self.new) + 1:05d}"
        self.new.append({self.c["id"]: i, **row})
        return i

    def write(self) -> None:
        if not self.new:
            return
        end = self.next + len(self.new) - 1
        if end > self.rows:
            self.api.longer(self.number, end - self.rows + CFG["more_rows"])
        if any(self.api.get([f"'{self.name}'!{letter(self.at[h])}{self.next}:{letter(self.at[h])}{end}" for h in self.c["read"]])):
            raise RuntimeError(f"somebody added rows to {self.name} in the meantime")                      # the next run counts again
        wide = max(i for h, i in self.at.items() if any(r.get(h) not in (None, "") for r in self.new)) + 1
        rows = [[next((r[h] for h in r if self.at.get(h) == i and r[h] != ""), None) for i in range(wide)] for r in self.new]
        self.api.put(f"'{self.name}'!A{self.next}:{letter(wide - 1)}{end}", rows)


# ---- what is new ----

def wanted(db, today: dt.date) -> list[dict]:
    """Every company with a signal that the sheet does not have from us yet, or with somebody new, the best score first. What was marked as wrong is not in it."""
    have = {(r["tab"], r["ours"]) for r in db.execute("select tab, ours from sheet_rows")}
    out, who_goes = [], CFG["people"]
    for i, d in ((i, d) for ids, d in company.parts(db) for i in ids if i in d["signals"]):
        new = lambda s: ("signals", s["id"]) not in have and s["link"] and s["answer"] not in company.WRONG
        if not any(map(new, d["signals"][i])) and not any(p["id"].startswith("found:") and ("leads", p["id"]) not in have for p in d["people"].get(i, [])):
            continue                                                                              # most companies, so nothing is worked out for them
        w = company.work_out(d["accounts"][i], d, today)
        signals = sorted((s for s in w["good"] if new(s)), key=lambda s: -score.points(s, today)["points"])
        line = w["line"] or {}
        own = str(w["account"]["origin"]).startswith("found") or any(s["own"] and s["fits"] != "No" for s in outreach.usable(w["now"])[0])
        sit = {}
        if line.get("state") in who_goes["ready"] or line and own and w["fits"] in who_goes["fits"] and line["state"] not in who_goes["not_states"]:
            sit = {p["id"]: p for s in w["seats"] for p in s["people"] if p["id"].startswith("found:") and not p["stop"] and p["first"] and p["last"]}
        first = line.get("person") or {}
        who = sorted(sit.values(), key=lambda p: p["id"] != first.get("contact_id", ""))[:CFG["people_per_company"]]
        x = {"account": w["account"], "same": w["same"][0] if w["same"] else "", "score": line.get("score") or 0, "signals": signals, "people": [p for p in who if ("leads", p["id"]) not in have],
             "persona": first.get("team", ""), "ask": line.get("ask", ""), "best": w["best"] or next(iter(signals), None), "outside": "" if w["fits"] == "yes" else CFG["outside"][w["fits"]] + w["fits_why"]}
        if x["signals"] or x["people"]:
            out.append(x)
    return sorted(out, key=lambda x: (-x["score"], x["account"]["id"]))


# ---- the rows, in the columns of the sheet ----

def allowed(row: dict, lists: dict) -> dict:
    """Columns with a list take only its words."""
    return {h: (v if v in lists[h] else CFG["else"].get(h, "")) if h in CFG["lists"] else v for h, v in row.items()}


def account_row(x: dict, sizes_from: str, today: dt.date) -> dict:
    a, s = x["account"], x["best"]
    return {"Company": a["name"], "Website / domain": a["website"] or "", "Country": a["country"] or "", "Sector": a["sector"] or "", "Employees": a["people"], "Buying autonomy": "Unknown", "Headcount source": sizes_from if a["people"] else "",
            "Account source URL": s["link"] if s else "", "Last researched": number(today), "Next action": x["ask"], "Research notes": f"Added {today} by the signal engine ({a['id']}). {f"Found through: {s['headline'][:300]}. " if s else ""}{f"{x['outside']} " if x["outside"] else ""}No outreach approval implied."}


def lead_row(p: dict, theirs: str, today: dt.date) -> dict:
    state = p["email_state"] if p["email"] else "Missing"
    return {"Account ID": theirs, "First name": p["first"], "Last name": p["last"], "Job title": p["title"], "Persona": p["team"], "Seniority": p["level"], "Buying role": "Unknown", "Contact country": p["country"], "LinkedIn URL": p["linkedin"], "Work email": p["email"],
            "Email status": state, "Source URL": p["found_at"] or p["linkedin"], "Research status": "New", "Outreach permission": "Review required", "Research notes": f"Added {today} by the signal engine, from {p['found'] or 'an unknown source'}. No outreach approval implied."}


def signal_row(s: dict, x: dict, theirs: str, today: dt.date) -> dict:
    words = f"\n“{s['words'][:600]}”" if s["words"] and s["words"].strip() != s["headline"].strip() else ""
    return {"Account ID": theirs, "Signal type": CFG["signal_types_by_name"].get(s["short"]) or CFG["signal_types"].get(score.kind(s)[0], "Other"), "Observed fact": f"{s['headline'][:500]}{words}\nOur name for it: {s['short']}", "Publication date": number(company.day(s["date"])),
            "Source URL": s["link"], "Confidence": {"certain": "High", "likely": "Medium"}.get(s["matched"], "Unverified"), "Relevant persona": x["persona"], "Next action": s["ask"] or score.CFG["kinds"][score.kind(s)[0]]["ask"], "Last researched": number(today), "Status": CFG["status"]["own" if s["own"] else "listed"]}


# ---- the work ----

WHO = {"accounts": ("Company", "select name from accounts where id = ?"), "leads": ("LinkedIn URL", "select linkedin from people where id = ?"), "signals": ("Source URL", "select link from signals where id = ?")}


def _settle(db, tabs: dict) -> None:
    """A run that died while it wrote: when the row stands in the sheet it is done, else it goes in again. Somebody else may have used the same id since, so the row has to be ours."""
    for r in db.execute("select tab, ours, theirs from sheet_rows where state = 'writing'").fetchall():
        column, ask = WHO[r["tab"]]
        row, mine = next((x for x in tabs[r["tab"]].there if x[tabs[r["tab"]].c["id"]] == r["theirs"]), None), db.execute(ask, (int(r["ours"]) if r["tab"] == "signals" else r["ours"],)).fetchone()
        if row and mine and row[column] == (mine[0] or "").strip():
            db.execute("update sheet_rows set state = 'added' where tab = ? and ours = ?", (r["tab"], r["ours"]))
        else:
            db.execute("delete from sheet_rows where tab = ? and ours = ?", (r["tab"], r["ours"]))


def _remember(db, tab: str, ours: str, theirs: str, state: str) -> None:
    db.execute("insert into sheet_rows(tab, ours, theirs, state) values (?,?,?,?) on conflict (tab, ours) do update set theirs = excluded.theirs, state = excluded.state, at = current_timestamp", (tab, ours, theirs, state))


def _find(x: dict, idx: Accounts) -> tuple[str, bool]:
    """-> (its id in the sheet or '', could it be one that is there). A maybe is never added, so the sheet gets no doubles."""
    a = x["account"]
    m = match({"company": a["name"], "country": a["country"] or "", "link": a["website"] or "", "account_id": x["same"] or a["id"]}, idx)
    if m["account"] and m["sure"] in ("certain", "likely"):
        return m["account"]["id"], False
    return "", bool(m["account"]) or bool(idx.by_domain.get(domain(a["website"] or ""))) or a["origin"] not in CFG["origins"]


def _collect(db, todo: list[dict], tabs: dict, lists: dict, today: dt.date) -> tuple[collections.Counter, list[str]]:
    """Decides for each company what goes in, and keeps the rows in the tabs. Nothing is written to the sheet here."""
    n, unsure, fresh = collections.Counter(), [], set()
    acc, led, sig = tabs["accounts"], tabs["leads"], tabs["signals"]
    idx = Accounts([{"id": r["Account ID"], "name": r["Company"], "country": r["Country"], "website": r["Website / domain"]} for r in acc.there if r["Account ID"] and r["Company"]])
    called = {r["Account ID"]: r["Company"] for r in acc.there if r["Account ID"] and r["Company"]}
    ours_kind = {r[0]: r[1] for r in db.execute("select r.theirs, s.signal from sheet_rows r join signals s on cast(s.id as text) = r.ours where r.tab = 'signals' and r.state in ('added', 'writing')")}
    profiles = {slug(r["LinkedIn URL"]): r["Contact ID"] for r in led.there if "/in/" in r["LinkedIn URL"] and r["Contact ID"]}
    names = {(r["Account ID"], key(r["First name"] + r["Last name"])): r["Contact ID"] for r in led.there if r["Contact ID"]}
    links = {(r["Account ID"], r["Source URL"]): r["Signal ID"] for r in sig.there if r["Signal ID"] and r["Source URL"]}
    known = {r["ours"]: r["theirs"] for r in db.execute("select ours, theirs from sheet_rows where tab = 'accounts'")}
    size_from = {r[0]: r[1] for r in db.execute("select account_id, link from facts where field = 'people'")}
    for x in todo:
        if n["companies"] >= CFG["per_run"]:
            n["companies left for the next run"] += 1
            continue
        a = x["account"]
        theirs = known.get(a["id"], "")
        if theirs and theirs not in acc.ids:
            n["companies that are gone from the sheet"] += 1                                          # somebody took the row out or joined it with another one
            continue
        if theirs and not any(alike(name, called.get(theirs, name)) for name in [a["name"], *json.loads(a["aliases"] or "[]")]) and theirs not in {y["id"] for y in idx.by_domain.get(domain(a["website"] or ""), [])}:
            n["companies whose number belongs to another one now"] += 1                                # somebody deleted rows or moved them. Nothing goes under the wrong name
            continue
        if not theirs:
            theirs, maybe = _find(x, idx)
            if maybe:
                unsure.append(a["name"])
                continue
            if not theirs and not acc.room():
                n["rows without room in ACCOUNTS"] += 1
                continue
            if theirs:
                _remember(db, "accounts", a["id"], theirs, "known")
            else:
                full = account_row(x, size_from.get(a["id"], "") or "The Codest signal engine", today)
                row = allowed(full, lists)
                if lost := [f"{h}: {full[h]}." for h in ("Country", "Sector") if full[h] and not row[h]]:         # a word that the lists of the sheet do not have stays readable
                    row["Research notes"] += " " + " ".join(lost)
                theirs = acc.add(row)
                acc.ids.add(theirs)
                idx.add({"id": theirs, "name": a["name"], "country": a["country"] or "", "website": a["website"] or ""})          # the same company under a second entry finds this row
                called[theirs] = a["name"]
                fresh.add(theirs)
                _remember(db, "accounts", a["id"], theirs, "writing")
                n["companies added"] += 1
        before = n["people added"] + n["signals added"]
        for p in x["people"]:
            if old := profiles.get(slug(p["linkedin"]) or "-") or names.get((theirs, key(p["first"] + p["last"]))):
                _remember(db, "leads", p["id"], old, "known")
            elif not led.room():
                n["rows without room in LEADS"] += 1
            else:
                _remember(db, "leads", p["id"], led.add(allowed(lead_row(p, theirs, today), lists)), "writing")
                n["people added"] += 1
        for s in x["signals"]:
            old = links.get((theirs, s["link"]))
            if old and ours_kind.get(old, s["short"]) == s["short"]:                                      # another fact from the same page is a row of its own
                _remember(db, "signals", s["id"], old, "known")
            elif not sig.room():
                n["rows without room in BUYING SIGNALS"] += 1
            else:
                i = sig.add(allowed(signal_row(s, x, theirs, today), lists))
                links[(theirs, s["link"])] = i
                ours_kind[i] = s["short"]
                _remember(db, "signals", s["id"], i, "writing")
                n["signals added"] += 1
        n["companies"] += bool(n["people added"] + n["signals added"] > before or theirs in fresh)
    return n, unsure


def in_words(n: dict, unsure: list[str], tabs: dict) -> str:
    out = [f"{n.get('companies added', 0):,} companies, {n.get('people added', 0):,} people and {n.get('signals added', 0):,} signals went into the sheet."]
    for t in tabs.values():
        if k := n.get(f"rows without room in {t.name}"):
            out.append(f"{k:,} more wait, because the formulas in {t.name} end at row {t.reach:,}. Make them longer, or open at the end, and they go in.")
    if unsure:
        out.append(f"{len(unsure):,} could be a company that is there under another name, so they were left out: {', '.join(unsure[:5])}{' and more' if len(unsure) > 5 else ''}.")
    if k := n.get("companies whose number belongs to another one now"):
        out.append(f"{k:,} wait, because another company stands at their number in the sheet now. Nothing was added to it.")
    if k := n.get("companies that are gone from the sheet"):
        out.append(f"{k:,} were taken out of the sheet and don’t go in again.")
    return " ".join(out)


def _say(db, state: str, say: str) -> None:
    with db:
        db.execute("insert into settings(name, value) values ('sheet', ?) on conflict (name) do update set value = excluded.value, at = current_timestamp", (json.dumps({"state": state, "say": say}, ensure_ascii=False),))


def run(db, today: dt.date | None = None, api=None, env=os.environ) -> dict:
    book, secret, today = env.get("GLOBAL_SHEET_ID", "").strip(), env.get("GOOGLE_SHEETS_KEY", "").strip(), today or dt.date.today()
    if not CFG["on"]:
        return {"sheet": "off"}
    if not api and not (book and secret):
        return {"sheet": "off, GOOGLE_SHEETS_KEY or GLOBAL_SHEET_ID is missing"}
    todo = wanted(db, today)
    if not todo and not db.execute("select 1 from sheet_rows where state = 'writing'").fetchone():
        return {"sheet": "nothing new"}
    run_id, n = store.start(db, "sheet"), {}
    try:
        api = api or Google(book, secret)
        sizes = api.sizes()
        tabs = {t: Tab(api, t, sizes, [r[0] for r in db.execute("select theirs from sheet_rows where tab = ?", (t,))]) for t in TABS}
        words = [*api.get([f"'{CFG['taxonomy']}'!A1:Z"])[0]]
        lists = {h: {str(r[words[0].index(c)]).strip() for r in words[1:] if len(r) > words[0].index(c)} - {""} for h, c in CFG["lists"].items() if words and c in words[0]}
        if lost := [c for h, c in CFG["lists"].items() if h not in lists]:
            raise Trouble(f"The tab {CFG['taxonomy']} has no column {', '.join(lost)}. Nothing was added.")
        if db.execute("select 1 from sheet_rows where state = 'writing'").fetchone():
            with db:
                _settle(db, tabs)
            todo = wanted(db, today)                                                             # a row that did not arrive last time is new again
        with db:                                                                                 # written down before it goes out, see _settle
            count, unsure = _collect(db, todo, tabs, lists, today)
        for what, tab in tabs.items():                                                           # the company first, its people and signals point at it
            tab.write()
            with db:
                db.execute("update sheet_rows set state = 'added' where tab = ? and state = 'writing'", (what,))
        n = {k: v for k, v in count.items() if v and k != "companies"} | ({"companies not sure": len(unsure)} if unsure else {})
        _say(db, "look" if unsure or any(k.startswith("rows without") for k in n) else "good", in_words(n, unsure, tabs))
    except Trouble as e:
        n = {"stopped": 1}
        _say(db, "look", str(e))
        print("Sheet   ", str(e), flush=True)
    except Exception as e:                                                                       # Google was away or somebody typed at the same moment: the next run tries again
        n = {"tries again": 1}
        print("Sheet    failed:", type(e).__name__, str(e)[:150] if isinstance(e, RuntimeError) else "", flush=True)
        _say(db, "look", "The last try did not work. The engine tries again with its next run.")
    store.finish(db, run_id, n)
    return n


def sources(db, api=None, env=os.environ) -> dict:
    """The pages of each company go into a tab of their own. It only adds rows. A row that somebody took out does not come back, and what stands there already is not added again."""
    book, secret, c = env.get("GLOBAL_SHEET_ID", "").strip(), env.get("GOOGLE_SHEETS_KEY", "").strip(), CFG["sources"]
    if not CFG["on"] or not api and not (book and secret):
        return {"sources": "off"}
    name, columns, ours = c["tab"], c["columns"], lambda r: f"{r['Account ID']} {r['Address']}"[:1000]
    sent = {r[0] for r in db.execute("select ours from sheet_rows where tab = 'sources'")}
    todo = [r for r in watcher.table(db) if ours(r) not in sent]
    if not todo:
        return {"sources": "nothing new"}
    try:
        api = api or Google(book, secret)
        if name not in api.sizes():
            api.new_tab(name)
        number, rows = api.sizes()[name]
        last = letter(len(columns) - 1)
        there = api.get([f"'{name}'!A1:{last}"])[0]
        if not there:
            api.put(f"'{name}'!A1:{last}1", [columns])
            there = [columns]
        if [str(h).strip() for h in there[0][:len(columns)]] != columns:
            raise Trouble(f"The first row of the tab {name} has other columns. Nothing was added.")
        have, at = {f"{r[0]} {r[5]}"[:1000] for r in there[1:] if len(r) > 5}, len(there) + 1
        new = [r for r in todo if ours(r) not in have][:c["per_run"]]
        if new:
            if at + len(new) - 1 > rows:
                api.longer(number, at + len(new) - 1 - rows + CFG["more_rows"])
            api.put(f"'{name}'!A{at}:{last}{at + len(new) - 1}", [[str(r[h]) for h in columns] for r in new])
        done = [r for r in todo if ours(r) in have] + new
        with db:
            db.executemany("insert into sheet_rows(tab, ours, theirs, state) values ('sources', ?, ?, 'added') on conflict (tab, ours) do nothing", [(ours(r), r["Account ID"]) for r in done])
        return {"added": len(new), "left for the next run": len(todo) - len(done)}
    except Trouble as e:
        return {"stopped": str(e)}
    except Exception as e:                                                                       # Google was away: the next run finds the rows that did arrive in the sheet
        return {"tries again": type(e).__name__}


def about(db) -> dict | None:
    """For the page Lead database: what happened last, and how much stands in the sheet."""
    r = db.execute("select value, at from settings where name = 'sheet'").fetchone()
    if not r:
        return None
    n = {x["tab"]: int(x["n"]) for x in db.execute("select tab, count(*) n from sheet_rows where state = 'added' group by tab")}
    return {**json.loads(r["value"]), "at": str(r["at"]), **{t: n.get(t, 0) for t in TABS}}
