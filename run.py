"""python3 run.py once      search what is due, match it, read the unclear ones, match again, check links, once a day look in Pipedrive and lemlist, then write one line per company (close)
python3 run.py search|match|check|guard|close|status
python3 run.py lemlist   counts what was sent, fetches the answers, adds approved people to the campaign of their signal (on or off in config/lemlist.json)
python3 run.py logos     gets the logos of companies from their own websites (config/logos.json)
python3 run.py faces     gets the photos of everyone on Leads, Campaigns and the buying committees first, and deletes the ones that are not needed (config/faces.json)
python3 run.py watch     looks for the job lists and news feeds of companies that fit and puts them on the source list (config/watch.json). Free
python3 run.py registers adds large companies that we miss from open public registers (config/registers.json). Free, once a month by itself
python3 run.py chiefs    makes a reason of everyone who became head of technology in the last months, from the profiles that we have (config/chiefs.json). Free
python3 run.py find      fills in the size, sector and country of companies from lemlist (firms in config/find_people.json), and looks for people at companies where nobody is known, a few in each run (auto in config/find_people.json). Free
python3 run.py sheet     adds new companies, their people and signals to the global Google Sheet (config/sheet.json). It only adds rows
python3 run.py clay      reads the email addresses that Clay found in the global Google Sheet, and sends it people who are Ready, a few each day (config/clay.json). It costs Clay credits
python3 run.py treg      looks for the email addresses of people who are Ready and have none, a few each day (config/treg.json). It costs about a cent for each and needs TREG_TOKEN
python3 run.py order     finds out who is who, keeps what lemlist will forget and updates the search. Part of each run (engine/persons.py, engine/history.py)
python3 run.py write     writes texts for WRITER_LIMIT approved people, 0 is off, all is no limit. It costs money
python3 run.py log       writes meetings into Pipedrive (off in config/pipedrive.json)
python3 run.py recall    counts how many events that others found the engine found by itself. Once a week by itself, or for a list of your own: recall data/events.csv (config/recall.json). Free
python3 run.py grades    says what each source is worth, by the rules in config/grades.json. It only reads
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

from agents import advert_reader, approver, beside, checker, chiefs, clay, closer, crm, faces, finder, firms, guard, inbox, leads, leavers, lemlist, letters, logos, matcher, offices, reader_ai, recall, registers, scout, sorter, searcher, sheet, sheet_now, steps, store, treg, watcher, writer
from engine import alarm, clean_up, company, dashboard, example, facts, history, join, import_people, lead_sheet, limits, persons, search, topics

BEGAN = time.monotonic()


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
    if server and what in ("search", "sort", "scout", "chiefs", "match", "check", "guard", "close", "lemlist", "letters", "write", "log", "logos", "faces", "find", "watch", "registers", "leads-in", "sheet", "clay", "treg", "once", "move", "order", "people") and not db.only_run(steps.CFG["wait_seconds"], steps.CFG["ask_seconds"]):
        raise SystemExit("Another run is still busy. This one stops here.")
    step, order = steps.Steps(db, go_on=what == "once"), steps.CFG["helper_seconds"]
    if what == "move":
        store.connect(str(file)).close()                              # a file from the first Closer gets the tables of today
        old = sqlite3.connect(f"file:{file}?mode=ro", uri=True)
        print("Copied  ", store.move(old, db))
    if what in ("seed", "once"):                                      # a source that is new in the file is read from the next run on
        def general_sources():
            file_ = json.loads((store.ROOT / "config" / "sources.json").read_text())
            rows, gone = file_["sources"], file_.get("retired", [])
            rows = rows if what == "seed" or db.execute("select 1 from sources where id = ?", (rows[-1][0],)).fetchone() else []      # a database that was never filled stays as it is
            with db:
                n = db.executemany("insert or ignore into sources(id, name, reader, address, country, kind, every_hours) values (?,?,?,?,?,?,?)", rows).rowcount
            if n > 0 or what == "seed":
                print(n, "sources added")
            with db:
                n, off, new = searcher.rhythm(db, rows), searcher.retire(db, gone), searcher.moved(db, rows)
            if n:
                print(n, "sources got the rhythm of config/sources.json")
            if off:
                print(off, "sources are retired")
            if new:
                print(new, "sources have a new address")
        step("Sources in", general_sources)
    if what == "once":
        step("Clean up", lambda: clean_up.run(db) or None)
    if what in ("leads-in", "once"):                                  # first, so that this run already works with the new people
        step("Leads", lambda: leads.run(db))
    if what in ("clay", "once"):                                      # what Clay found since the last run, before the companies are sorted and the texts are written
        step("Clay back", lambda: ("back", clay.back(db)), "Clay")
    if what in ("search", "once"):
        print("Searcher starts", flush=True)
        step("Searcher", lambda: searcher.run(db, limit=int(os.environ.get("LIMIT") or 0), readers=os.environ["READERS"].split(",") if os.environ.get("READERS") else None, workers=int(os.environ.get("WORKERS", 40))))
        step("Sources", lambda: searcher.line(db))
    if what in ("scout", "once"):
        step("Scout", lambda: scout.run(db, float(os.environ.get("SCOUT_BUDGET") or 0)))
    if what in ("sort", "once"):                                      # before the Matcher, so that this run already works with what it found
        step("Sorter", lambda: sorter.run(db))
        step("Adverts", lambda: advert_reader.run(db))
    if what in ("chiefs", "once"):                                    # new heads of technology whom we know by their profile. Before the Matcher too
        step("Chiefs", lambda: chiefs.run(db))
    if what in ("match", "once"):                                     # before the Matcher, which says at once if a company fits
        step("Offices", lambda: offices.run(db), most=order)
    if what in ("match", "scout", "once"):
        step("Matcher", lambda: matcher.Matcher(db).run())
        r = step("Reader", lambda: reader_ai.run(db, limit=limits.said(os.environ.get("READER_LIMIT"), 200)))
        if r and r.get("sent back to the Matcher"):
            step("Matcher", lambda: matcher.Matcher(db).run())
    if what in ("check", "scout", "once"):
        step("Proof", lambda: inbox.confirm(db))
    if what in ("check", "once"):
        step("Checker", lambda: checker.run(db))
    if what in ("match", "check", "once"):
        step("Facts", lambda: (facts.run(db), facts.refit(db), "signals fit in another way now"))
    if what in ("match", "once"):                                     # the websites are there now, so two entries of one company can be seen
        step("Joined", lambda: join.auto(db), most=order)
    if what in ("scout", "once"):
        step("Look-up", lambda: scout.fill(db, float(os.environ.get("SCOUT_BUDGET") or 0)))
        step("Web cost", lambda: f"{scout.spent(db, dt.datetime.now(dt.timezone.utc).date()):.2f} of {float(os.environ.get('SCOUT_BUDGET') or 0):.2f} dollars this month")
    if what in ("registers", "once"):                                 # large companies that we miss, once a month. Before the Watcher, which looks at them first
        step("Registers", lambda: registers.run(db), most=order)
    if what in ("watch", "once"):                                     # after the look-up, which brings the websites of new companies
        step("Watcher", lambda: watcher.run(db))
    if what in ("guard", "once"):
        step("Guard", lambda: guard.run(db, force=what == "guard"))
    if what == "people":
        import_people.run(db, sys.argv[2] if len(sys.argv) > 2 else "data/", sys.argv[3] if len(sys.argv) > 3 else "")
    if what in ("match", "check", "people"):
        step("Lines", lambda: (company.refresh(db), "companies changed"))
    if what == "example":
        print(example.fill(db), f"invented companies in {file}. See them with: SIGNAL_DB={file} python3 run.py web")
    if what == "web":
        import web.app
        db.close()
        web.app.serve(server or str(file), int(os.environ.get("WEB_PORT", 8000)))
        raise SystemExit
    if what in ("close", "once"):
        step("Leavers", lambda: leavers.run(db), most=order)           # who left is not chosen any more
        step("Closer", lambda: closer.run(db))
        step("Missing", lambda: closer.missing(db))
        step("Links", lambda: (checker.stuck(db), "companies wait for their link"))
    if what in ("recall", "once"):                                    # after the Closer, which says who fits
        step("Recall", lambda: recall.run(db, sys.argv[2] if what == "recall" and len(sys.argv) > 2 else "", force=what == "recall"), most=order)
    if what in ("find", "once"):                                      # before the Approver and the photos, so that both see who is new
        step("Firms", lambda: firms.run(db), most=order)              # first: it needs few of the 2,000 searches that lemlist allows in a day, and the Finder can use up all of them
        step("Finder", lambda: finder.auto(db))
        step("Nobody", lambda: finder.nobody(db))
        step("Sites", lambda: finder.sites(db), most=order)  # the Watcher of the next run looks there for jobs and news
    if what in ("faces", "once"):                                     # before the Writer: with many new people it takes hours, and Pat does not want to wait so long for the photos
        step("Faces", lambda: faces.run(db, first=bool(server)), most=order)  # the committees and Leads follow beside the other steps
    if what in ("order", "once"):                                     # after everybody who brings people
        step("Persons", lambda: persons.refresh(db), most=order)
        step("Sent", lambda: history.keep_sent(db), most=order)
        step("Topics", lambda: topics.refresh(db), most=order)
        step("Search", lambda: search.refresh(db), most=order)
    long = []                                                         # what takes hours goes on beside the other steps: everyone else on Leads, and the logos of all companies. Before treg and the Writer, which take long too
    if server and what in ("faces", "once"):
        long.append(beside.Beside("Faces", server, lambda db, more: faces.run(db, more=more)))
    if server and what in ("logos", "once"):
        long.append(beside.Beside("Logos", server, lambda db, more: logos.run(db, more=more)))
    if what in ("treg", "once"):                                      # before lemlist and the Writer, so that an address counts in this run already
        step("Treg", lambda: treg.run(db), most=order)
    if what in ("sheet", "once"):                                     # what Pat wrote in the tab COMPANIES NOW, before the Approver looks
        step("Choices", lambda: sheet_now.safely(sheet_now.take, db), most=order)
    if what == "once":
        step("Approver people", lambda: approver.people(db), "Approver")
        if writer.most() and os.environ.get("ANTHROPIC_API_KEY"):
            def renew():
                with db:                                              # before anyone is added to lemlist
                    return writer.renew(db), "sets go back to the Writer"
            step("Renewed", renew)
    if what in ("lemlist", "once"):                                   # answers first: a company that wrote back gets no new text
        step("Lemlist", lambda: lemlist.run(db))
        step("Refused", lambda: lemlist.said_no(db) or None)
        for name, n in step("Campaigns", lambda: dashboard.totals(db), quiet=True) or ():      # only counts, to compare with the numbers in lemlist
            print("Campaign", name, n, flush=True)
    if what in ("letters", "once"):                                   # what our emails said, for Contact so far
        step("Letters", lambda: letters.run(db))
    if what in ("sheet", "once"):                                     # after the Finder, so that new people go in with their company, and before the Writer, which takes long
        step("Sheet", lambda: sheet.run(db))
        step("Sheet sources", lambda: ("tab SOURCES", sheet.sources(db)), "Sheet")
    if what == "once":                                                # what an earlier run wrote and did not get to approve
        step("Approver texts", lambda: approver.texts(db), "Approver")
    if what in ("write", "once"):
        step("Writer", lambda: (writer.run(db, writer.most()), dict(writer.USED)))
        step("Approver texts", lambda: approver.texts(db), "Approver")
    if what in ("log", "once"):
        step("Log", lambda: crm.run(db))
    if what in ("sheet", "once"):
        step("Now", lambda: sheet_now.safely(sheet_now.write, db), most=order)
    if what in ("clay", "once"):                                      # after the sheet, so that new people have their row
        step("Clay sent", lambda: ("sent", clay.send(db)), "Clay")
    if what in ("logos", "once") and not server:                      # last, because nothing waits for it
        step("Logos", lambda: logos.run(db))
    if what == "try" or (what == "once" and int(os.environ.get("READER_TRY") or 0)):
        for a in step("Trial", lambda: list(reader_ai.trial(db, int(os.environ.get("READER_TRY") or 50))), quiet=True) or ():
            print("Trial   ", json.dumps(a, ensure_ascii=False), flush=True)
    if what in ("match", "once", "try") and reader_ai.USED:
        print("Tokens  ", dict(reader_ai.USED))
    if what in ("search", "match", "once"):                             # proof that the run was kept
        n = lambda q: db.execute(q).fetchone()[0]
        print("Saved in the database:", n("select count(*) from signals where source_id is not null"), "signals found by the engine,", n("select count(*) from finds"), "finds,", n("select count(*) from finds where state = 'needs reader'"), "waiting for the Reader,", n("select count(*) from seen"), "items seen,", n("select count(*) from accounts"), "companies")
    for x in long:
        x.finish(BEGAN + faces.CFG["busy_minutes"] * 60)
    if what == "once":                                                # the very last step: everything is saved, now say what is broken
        step.save()
        problems, new = alarm.after_run(db, began)
        for p in problems:
            print("Problem ", p, flush=True)
        if new:
            raise SystemExit("Something new is broken, see the lines above. The run ends as failed so that Render sends a mail. What was found is saved.")
    if what == "grades":
        from engine import grades
        print(*grades.show(db), sep="\n")
    if what == "status":
        for q in ("select reader, count(*) n, sum(case when last_state = 'read' then 1 else 0 end) works, sum(read_count) items, sum(find_count) finds from sources group by reader order by n desc", "select state, count(*) n from finds group by state", "select signal, count(*) n from signals where source_id is not null group by signal order by n desc"):
            for r in db.execute(q):
                print(*[str(x) for x in r], sep="\t")
            print()
