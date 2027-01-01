"""python3 run.py once      search what is due, match it, read the unclear ones, match again, check links, once a day look in Pipedrive and lemlist, then write one line per company (close)
python3 run.py search|match|check|guard|close|status
python3 run.py lemlist   counts what was sent, fetches the answers, adds approved people to the campaign of their signal (on or off in config/lemlist.json)
python3 run.py logos     gets the logos of companies from their own websites (config/logos.json)
python3 run.py faces     gets the photos of everyone on Leads, Campaigns and the buying committees first, and deletes the ones that are not needed (config/faces.json)
python3 run.py watch     looks for the job lists and news feeds of companies that fit and puts them on the source list (config/watch.json). Free
python3 run.py find      looks for people at companies where nobody is known, a few in each run (auto in config/find_people.json). Free
python3 run.py sheet     adds new companies, their people and signals to the global Google Sheet (config/sheet.json). It only adds rows
python3 run.py clay      reads the email addresses that Clay found in the global Google Sheet, and sends it people who are Ready, a few each day (config/clay.json). It costs Clay credits
python3 run.py treg      looks for the email addresses of people who are Ready and have none, a few each day (config/treg.json). It costs about a cent for each and needs TREG_TOKEN
python3 run.py order     finds out who is who, keeps what lemlist will forget and updates the search. Part of each run (engine/persons.py, engine/history.py)
python3 run.py write     writes texts for WRITER_LIMIT approved people, 0 is off, all is no limit. It costs money
python3 run.py log       writes meetings into Pipedrive (off in config/pipedrive.json)
python3 run.py seed      puts the general sources from config/sources.json into the database
python3 run.py try       shows what the Reader would answer for READER_TRY finds (50), saves nothing
python3 serve.py        shows the website on http://localhost:10000, it needs DASHBOARD_PASSWORD
python3 run.py leads file.xlsx   makes data/people.csv from an Excel download of the lead database, tab LEADS
python3 run.py people data/   imports people.csv, contact_history.csv, do_not_contact.csv and signal_details.csv from that folder
                         A third word is the day they were taken from Pipedrive and lemlist, such as 2026-12-29. Without it the date of contact_history.csv counts
python3 run.py web      shows the companies on http://127.0.0.1:8000, only on this computer (WEB_PORT)
python3 run.py example  fills data/example.db with 12 invented companies. See them with SIGNAL_DB=data/example.db python3 run.py web
python3 run.py move      copies data/signals.db (or SIGNAL_DB) into the empty Postgres database in DATABASE_URL"""
import datetime as dt
import json
import os
import pathlib
import sqlite3
import sys
import time

from agents import approver, beside, checker, clay, closer, crm, faces, finder, guard, inbox, leads, lemlist, letters, logos, matcher, reader_ai, scout, searcher, sheet, sheet_now, store, treg, watcher, writer
from engine import alarm, clean_up, company, dashboard, example, facts, history, join, import_people, lead_sheet, limits, persons, search, topics

BEGAN = time.monotonic()
BROKE = []                                                            # helpers of the database that did not finish


def helper(name: str, work) -> None:
    """Keeps the database in order: who is who, the history, the search. The run goes on without it, and ends as failed so that somebody looks."""
    try:
        if hasattr(db, "pg"):                                         # one question may take so long at most. Once one of them held up the whole engine
            db.pg.execute("set statement_timeout = '180s'")
        print(f"{name:<8}", work(), flush=True)
    except Exception as e:
        BROKE.append(name)
        print(f"{name:<8}", "failed:", type(e).__name__, str(e)[:300], flush=True)
    finally:
        if hasattr(db, "pg"):
            db.pg.execute("set statement_timeout = 0")


if __name__ == "__main__":
    file, server = pathlib.Path(os.environ.get("SIGNAL_DB", "data/signals.db")), os.environ.get("DATABASE_URL", "")
    what = sys.argv[1] if len(sys.argv) > 1 else "status"
    if what == "leads":                                               # only files, no database
        lead_sheet.run(sys.argv[2] if len(sys.argv) > 2 else "")
        raise SystemExit
    if what == "example":                                             # always its own file, never the real database
        file, server = file.parent / "example.db", ""
        if file.exists():
            raise SystemExit(f"{file} is already there. Delete it to make a new one.")
    if os.environ.get("RENDER") and not server:                       # a file on the server is gone after each run
        raise SystemExit("DATABASE_URL is missing. Add it in Render, signal-engine, Environment.")
    if not server:
        file.parent.mkdir(parents=True, exist_ok=True)
    if what == "move" and not (server and file.exists()):
        raise SystemExit("Moving needs DATABASE_URL and the SQLite file.")
    db, began = store.connect(server or str(file)), dt.datetime.now().isoformat(timespec="seconds")
    if server and what in ("search", "scout", "match", "check", "guard", "close", "lemlist", "letters", "write", "log", "logos", "faces", "find", "watch", "leads-in", "sheet", "clay", "treg", "once", "move", "order", "people") and not db.only_run():
        raise SystemExit("Another run is still busy. This one stops here.")
    if what == "move":
        store.connect(str(file)).close()                              # a file from the first Closer gets the tables of today
        old = sqlite3.connect(f"file:{file}?mode=ro", uri=True)
        print("Copied  ", store.move(old, db))
    if what in ("seed", "once"):                                      # a source that is new in the file is read from the next run on
        file_ = json.loads((store.ROOT / "config" / "sources.json").read_text())
        rows, gone = file_["sources"], file_.get("retired", [])
        rows = rows if what == "seed" or db.execute("select 1 from sources where id = ?", (rows[-1][0],)).fetchone() else []      # a database that was never filled stays as it is
        with db:
            n = db.executemany("insert or ignore into sources(id, name, reader, address, country, kind, every_hours) values (?,?,?,?,?,?,?)", rows).rowcount
        if n > 0 or what == "seed":
            print(n, "sources added")
        with db:
            n, off = searcher.rhythm(db, rows), searcher.retire(db, gone)
        if n:
            print(n, "sources got the rhythm of config/sources.json")
        if off:
            print(off, "sources are retired")
    if what == "once" and (n := clean_up.run(db)):
        print("Clean up", n, flush=True)
    if what in ("leads-in", "once"):                                  # first, so that this run already works with the new people
        print("Leads   ", leads.run(db), flush=True)
    if what in ("clay", "once"):                                      # what Clay found since the last run, before the companies are sorted and the texts are written
        print("Clay    ", "back", clay.back(db), flush=True)
    if what in ("search", "once"):
        print("Searcher starts", flush=True)
        print("Searcher", searcher.run(db, limit=int(os.environ.get("LIMIT") or 0), readers=os.environ["READERS"].split(",") if os.environ.get("READERS") else None, workers=int(os.environ.get("WORKERS", 40))))
        print("Sources ", searcher.line(db), flush=True)
    if what in ("scout", "once"):
        print("Scout   ", scout.run(db, float(os.environ.get("SCOUT_BUDGET") or 0)), flush=True)
    if what in ("match", "scout", "once"):
        print("Matcher ", matcher.Matcher(db).run())
        r = reader_ai.run(db, limit=limits.said(os.environ.get("READER_LIMIT"), 200))
        print("Reader  ", r)
        if r.get("sent back to the Matcher"):
            print("Matcher ", matcher.Matcher(db).run())
    if what in ("check", "scout", "once"):
        print("Proof   ", inbox.confirm(db), flush=True)
    if what in ("check", "once"):
        print("Checker ", checker.run(db), flush=True)
    if what in ("match", "check", "once"):
        print("Facts   ", facts.run(db), facts.refit(db), "signals fit in another way now", flush=True)
    if what in ("match", "once"):                                     # the websites are there now, so two entries of one company can be seen
        helper("Joined", lambda: join.auto(db))
    if what in ("scout", "once"):
        print("Look-up ", scout.fill(db, float(os.environ.get("SCOUT_BUDGET") or 0)), flush=True)
        print("Web cost", f"{scout.spent(db, dt.datetime.now(dt.timezone.utc).date()):.2f} of {float(os.environ.get('SCOUT_BUDGET') or 0):.2f} dollars this month", flush=True)
    if what in ("watch", "once"):                                     # after the look-up, which brings the websites of new companies
        print("Watcher ", watcher.run(db), flush=True)
    if what in ("guard", "once"):
        print("Guard   ", guard.run(db, force=what == "guard"), flush=True)
    if what == "people":
        import_people.run(db, sys.argv[2] if len(sys.argv) > 2 else "data/", sys.argv[3] if len(sys.argv) > 3 else "")
    if what in ("match", "check", "people"):
        print("Lines   ", company.refresh(db), "companies changed", flush=True)
    if what == "example":
        print(example.fill(db), f"invented companies in {file}. See them with: SIGNAL_DB={file} python3 run.py web")
    if what == "web":
        import web.app
        db.close()
        web.app.serve(server or str(file), int(os.environ.get("WEB_PORT", 8000)))
        raise SystemExit
    if what in ("close", "once"):
        print("Closer  ", closer.run(db), flush=True)
        print("Missing ", closer.missing(db), flush=True)
        print("Links   ", checker.stuck(db), "companies wait for their link", flush=True)
    if what in ("find", "once"):                                      # before the Approver and the photos, so that both see who is new
        print("Finder  ", finder.auto(db), flush=True)
        print("Nobody  ", finder.nobody(db), flush=True)
        helper("Sites", lambda: finder.sites(db))                     # the Watcher of the next run looks there for jobs and news
    if what in ("faces", "once"):                                     # before the Writer: with many new people it takes hours, and Pat does not want to wait so long for the photos
        helper("Faces", lambda: faces.run(db, first=bool(server)))        # the committees and Leads follow beside the other steps
    if what in ("order", "once"):                                     # after everybody who brings people
        helper("Persons", lambda: persons.refresh(db))
        helper("Sent", lambda: history.keep_sent(db))
        helper("Topics", lambda: topics.refresh(db))
        helper("Search", lambda: search.refresh(db))
    if what in ("treg", "once"):                                      # before lemlist and the Writer, so that an address counts in this run already
        helper("Treg", lambda: treg.run(db))
    if what in ("sheet", "once"):                                     # what Pat wrote in the tab COMPANIES NOW, before the Approver looks
        helper("Choices", lambda: sheet_now.safely(sheet_now.take, db))
    if what == "once":
        print("Approver", approver.people(db), flush=True)
        if writer.most() and os.environ.get("ANTHROPIC_API_KEY"):
            with db:                                                  # before anyone is added to lemlist
                print("Renewed ", writer.renew(db), "sets go back to the Writer", flush=True)
    if what in ("lemlist", "once"):                                   # answers first: a company that wrote back gets no new text
        print("Lemlist ", lemlist.run(db), flush=True)
        if no := lemlist.said_no(db):
            print("Refused ", no, flush=True)
        for name, n in dashboard.totals(db):                          # only counts, to compare with the numbers in lemlist
            print("Campaign", name, n, flush=True)
    if what in ("letters", "once"):                                   # what our emails said, for Contact so far
        print("Letters ", letters.run(db), flush=True)
    long = []                                                         # what takes hours goes on beside the other steps: everyone else on Leads, and the logos of all companies
    if server and what in ("faces", "once"):
        long.append(beside.Beside("Faces", server, lambda db, more: faces.run(db, more=more)))
    if server and what in ("logos", "once"):
        long.append(beside.Beside("Logos", server, lambda db, more: logos.run(db, more=more)))
    if what in ("sheet", "once"):                                     # after the Finder, so that new people go in with their company, and before the Writer, which takes long
        print("Sheet   ", sheet.run(db), flush=True)
        print("Sheet   ", "tab SOURCES", sheet.sources(db), flush=True)
    if what == "once":                                                # what an earlier run wrote and did not get to approve
        print("Approver", approver.texts(db), flush=True)
    if what in ("write", "once"):
        print("Writer  ", writer.run(db, writer.most()), dict(writer.USED), flush=True)
        print("Approver", approver.texts(db), flush=True)
    if what in ("log", "once"):
        print("Log     ", crm.run(db), flush=True)
    if what in ("sheet", "once"):
        helper("Now", lambda: sheet_now.safely(sheet_now.write, db))
    if what in ("clay", "once"):                                      # after the sheet, so that new people have their row
        print("Clay    ", "sent", clay.send(db), flush=True)
    if what in ("logos", "once") and not server:                      # last, because nothing waits for it
        print("Logos   ", logos.run(db), flush=True)
    if what == "try" or (what == "once" and int(os.environ.get("READER_TRY") or 0)):
        for a in reader_ai.trial(db, int(os.environ.get("READER_TRY") or 50)):
            print("Trial   ", json.dumps(a, ensure_ascii=False), flush=True)
    if what in ("match", "once", "try") and reader_ai.USED:
        print("Tokens  ", dict(reader_ai.USED))
    if what in ("search", "match", "once"):                             # proof that the run was kept
        n = lambda q: db.execute(q).fetchone()[0]
        print("Saved in the database:", n("select count(*) from signals where source_id is not null"), "signals found by the engine,", n("select count(*) from finds"), "finds,", n("select count(*) from finds where state = 'needs reader'"), "waiting for the Reader,", n("select count(*) from seen"), "items seen,", n("select count(*) from accounts"), "companies")
    for x in long:
        x.finish(BEGAN + faces.CFG["busy_minutes"] * 60)
    if what == "once":                                                # the very last step: everything is saved, now say what is broken
        problems, new = alarm.after_run(db, began)
        for p in problems:
            print("Problem ", p, flush=True)
        if BROKE:
            raise SystemExit(f"These helpers of the database failed: {', '.join(BROKE)}. Everything else is saved.")
        if new:
            raise SystemExit("Something new is broken, see the lines above. The run ends as failed so that Render sends a mail. What was found is saved.")
    if what == "status":
        for q in ("select reader, count(*) n, sum(case when last_state = 'read' then 1 else 0 end) works, sum(read_count) items, sum(find_count) finds from sources group by reader order by n desc", "select state, count(*) n from finds group by state", "select signal, count(*) n from signals where source_id is not null group by signal order by n desc"):
            for r in db.execute(q):
                print(*[str(x) for x in r], sep="\t")
            print()
