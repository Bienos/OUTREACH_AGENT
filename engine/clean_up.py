"""Corrects once what older rules saved wrongly (config/clean_up.json). It deletes no signal: it marks them, like the buttons Wrong company and Not a real reason, and what a person marked before stays."""
import json
import pathlib
import re

from . import join
from .text import domain

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "clean_up.json").read_text())


def old_tables(db) -> int:
    """Deletes the copies of the first tables, when Pat said so in the config. -> how many rows went away"""
    gone = 0
    for t in ("people_old", "blocks_old") if CFG["old_tables"] == "drop" else ():
        there = db.execute("select to_regclass(?)", (t,)).fetchone()[0] if hasattr(db, "pg") else db.execute("select 1 from sqlite_master where name = ?", (t,)).fetchone()
        if there:
            with db:
                gone += db.execute(f"select count(*) from {t}").fetchone()[0]
                db.execute(f"drop table {t}")
    return gone


def run(db) -> dict:
    n = {"rows of old copies deleted": gone} if (gone := old_tables(db)) else {}
    for step in CFG["steps"]:
        name = f"clean up {step['name']}"
        if db.execute("select 1 from settings where name = ?", (name,)).fetchone():
            continue
        ours = lambda i: db.execute("select account_id from signals where id = ? and source_id is not null and saved_at < ?", (i, step["before"])).fetchone()      # another database has other rows under these numbers
        with db:
            for answer in ("wrong company", "not a real reason"):
                for i in filter(ours, step.get(answer, [])):
                    n["marked"] = n.get("marked", 0) + db.execute("insert or ignore into signal_reviews(signal_id, answer, note) values (?, ?, 'Cleaned up by the engine')", (i, answer)).rowcount
            for a in {ours(i)[0] for i in filter(ours, step.get("country unknown", []))}:                      # the look-up finds the right one
                n["countries emptied"] = n.get("countries emptied", 0) + db.execute("update accounts set country = '' where id = ? and origin = 'found by the Searcher'", (a,)).rowcount
            for a, wrong in step.get("size", {}).items():
                n["sizes emptied"] = n.get("sizes emptied", 0) + db.execute("update accounts set people = null where id = ? and people = ?", (a, wrong)).rowcount
                db.execute("delete from facts where account_id = ? and field = 'people' and value = ?", (a, str(wrong)))
            for new, ids in step.get("sector", {}).items():
                for a in ids:
                    if db.execute("update accounts set sector = ? where id = ? and sector = ? and added_at < ?", (new, a, step["from"], step["before"])).rowcount:
                        n["sectors corrected"] = n.get("sectors corrected", 0) + 1
                        site = domain(db.execute("select website from accounts where id = ?", (a,)).fetchone()[0] or "")
                        db.execute("insert into facts(account_id, field, value, words, link) values (?, 'sector', ?, ?, ?) on conflict (account_id, field) do update set value = excluded.value, words = excluded.words, link = excluded.link, at = current_timestamp", (a, new, f"Its own start page says so, read on {step['before'][:10]}. Before: {step['from']}", f"https://{site}/" if site else ""))
            for i in step.get("sources off", []):
                n["sources off"] = n.get("sources off", 0) + db.execute("update sources set active = 0, last_state = 'retired' where id = ? and active = 1", (i,)).rowcount
            if step.get("ask again"):                                                                               # sources that nobody ever asked, because others on the same site were refused on the first day. An older rule made them wait for a week
                n["sources asked again"] = n.get("sources asked again", 0) + db.execute("update sources set next_at = '1970-01-01', last_state = '', last_at = null, fails = 0 where active = 1 and read_count = 0 and last_state like ?", (f"%{step['ask again']}%",)).rowcount
            if step.get("banner"):                                                                                  # the notice about cookies stood where the text belongs. The Checker fetches the page again
                for s in db.execute("select s.id, s.body, f.body as was from signals s join finds f on f.id = s.find_id where s.saved_at < ? and s.body <> f.body", (step["before"],)).fetchall():
                    if re.search(step["banner"], (s["body"] or "")[:300], re.I):
                        db.execute("update signals set body = ? where id = ?", (s["was"], s["id"]))
                        db.execute("delete from texts where signal_id = ?", (s["id"],))
                        n["texts put back"] = n.get("texts put back", 0) + 1
            for old, new in step.get("join", {}).items():                                                       # the same company under two names
                there = db.execute("select 1 from accounts where id = ? and added_at < ?", (old, step["before"])).fetchone()
                why = join.one(db, old, new) if there else ""
                n["companies joined"] = n.get("companies joined", 0) + bool(there and not why)
                if why:
                    n.setdefault("not joined", []).append(f"{old}: {why}")
            db.execute("insert into settings(name, value) values (?, ?)", (name, json.dumps(n)))
    return n
