"""python3 run.py once      search what is due, then match it, read the unclear ones, match again
python3 run.py search|match|status
python3 run.py seed      puts the general sources from config/sources.json into the database"""
import json
import os
import pathlib
import sys

from agents import matcher, reader_ai, searcher, store

if __name__ == "__main__":
    path = pathlib.Path(os.environ.get("SIGNAL_DB", "data/signals.db"))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = store.connect(str(path))
    what = sys.argv[1] if len(sys.argv) > 1 else "status"
    if what == "seed":
        rows = json.loads((store.ROOT / "config" / "sources.json").read_text())["sources"]
        with db:
            n = db.executemany("insert or ignore into sources(id, name, reader, address, country, kind, every_hours) values (?,?,?,?,?,?,?)", rows).rowcount
        print(n, "sources added")
    if what in ("search", "once"):
        print("Searcher", searcher.run(db, limit=int(os.environ.get("LIMIT", 5000)), readers=os.environ["READERS"].split(",") if os.environ.get("READERS") else None))
    if what in ("match", "once"):
        print("Matcher ", matcher.Matcher(db).run())
        r = reader_ai.run(db)
        print("Reader  ", r)
        if r.get("sent back to the Matcher"):
            print("Matcher ", matcher.Matcher(db).run())
    if what == "status":
        for q in ("select reader, count(*) n, sum(last_state = 'read') works, sum(read_count) items, sum(find_count) finds from sources group by reader order by n desc", "select state, count(*) n from finds group by state", "select signal, count(*) n from signals where source_id is not null group by signal order by n desc"):
            for r in db.execute(q):
                print(*[str(x) for x in r], sep="\t")
            print()
