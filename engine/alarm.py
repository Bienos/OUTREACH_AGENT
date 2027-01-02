"""What is broken and needs a person: a part of the engine that did not finish, a source that gave signals and stopped, and an engine that stands still. It only reads."""
import datetime as dt
import json
import pathlib

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "alarm.json").read_text())
STEPS = json.loads((pathlib.Path(__file__).parent.parent / "config" / "run.json").read_text())["names"]


def agents(db, over: bool = False) -> list[dict]:
    """Parts whose last run did not finish. over: the whole run is over, so nothing can still be at work. new: the run before it did finish."""
    newest, out = db.execute("select max(id) from runs").fetchone()[0], []
    for agent, name in CFG["names"].items():
        runs = db.execute("select id, ended from runs where agent = ? order by id desc limit 2", (agent,)).fetchall()
        if runs and not runs[0]["ended"] and (over or runs[0]["id"] != newest):
            out.append({"say": f"{name} did not finish its last run. It tries again every hour.", "to": "/searches", "new": len(runs) < 2 or bool(runs[1]["ended"])})
    return out


def quiet(db, now: dt.datetime | None = None) -> list[dict]:
    """Failures that leave no run open: a step that writes the same trouble again and again, and one that does not start any more, mostly because its key is gone."""
    now, out, k = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None), [], CFG["repeat_runs"]
    for agent, words in CFG["repeats"].items():
        last = [any(w in json.loads(r[0] or "{}") for w in words) for r in db.execute("select numbers from runs where agent = ? and ended is not null order by id desc limit ?", (agent, k + 1))]
        if len(last) >= k and all(last[:k]):
            out.append({"say": f"{CFG['names'][agent]} did not work {k} times in a row. Look in the log in Render, signal-engine.", "to": "/searches", "new": len(last) <= k or not last[k]})
    newest = db.execute("select max(started) from runs").fetchone()[0]
    for agent, most in CFG["expected"].items():
        last = db.execute("select max(started) from runs where agent = ?", (agent,)).fetchone()[0]
        if last and newest and (gap := (dt.datetime.fromisoformat(str(newest)[:19]) - dt.datetime.fromisoformat(str(last)[:19])).total_seconds() / 3600) > most:
            out.append({"say": f"{CFG['names'][agent]} has not worked for {int(gap)} hours, although the engine runs. Look if its key is still in Render, signal-engine.", "to": "/searches", "new": gap <= most + 1.5})
    return out


def broken(db) -> list[dict]:
    """Steps that stopped with an error in the last run, while the others went on (agents/steps.py). Those that left their run open are in agents() already."""
    row = db.execute("select value from settings where name = 'broken'").fetchone()
    said = {a["say"].split(" did not finish")[0] for a in agents(db, over=True)}
    return [{"say": f"{STEPS.get(n, n)} stopped with an error in the last run. The other steps went on.", "to": "/searches", "new": x["new"]} for n, x in (json.loads(row[0]) if row else {}).items() if STEPS.get(n, n) not in said]


def sources(db, since: str = "") -> list[dict]:
    """Sources that gave signals before and can't be read any more. since: the start of this run, new are those that crossed the line in it."""
    rows = [dict(r) for r in db.execute("select name, fails, active, last_at from sources where (fails >= ? or active = 0) and fails > 0 and id in (select source_id from signals where source_id is not null) order by name", (CFG["source_fails"],))]
    if not rows:
        return []
    n, show = len(rows), CFG["show_sources"]
    names = ", ".join(r["name"] for r in rows[:show]) + (f" and {n - show} more" if n > show else "")
    return [{"say": f"{n} {'source' if n == 1 else 'sources'} that gave signals before can't be read any more: {names}.", "to": "/searches?gave=1#list",
             "new": bool(since) and any(r["fails"] == CFG["source_fails"] and (r["last_at"] or "") >= since for r in rows)}]


def emptied(db) -> list[dict]:
    """Sources that gave signals, still open, and show nothing any more. Nothing fails there, so nobody would see it."""
    rows = [r[0] for r in db.execute("select s.name from silent q join sources s on s.id = q.source_id where s.active = 1 and s.find_count > 0 and q.times >= ? order by s.name", (CFG["empty_visits"],))]
    return [{"say": f"{len(rows)} {'source' if len(rows) == 1 else 'sources'} that gave signals before open but show nothing any more: {', '.join(rows[:CFG['show_sources']])}. The site was probably built again.", "to": "/searches?gave=1#list", "new": False}] if rows else []


def disk(db, used: int | None = None) -> list[dict]:
    """A database without room stops everything. used: bytes, only for the tests."""
    if used is None:
        used = db.execute("select pg_database_size(current_database())").fetchone()[0] if hasattr(db, "pg") else 0
    share = used / (CFG["disk_mb"] * 1024 * 1024)
    return [{"say": f"The database fills {share:.0%} of its disk. Make the disk bigger in Render, signal-engine-db, before it is full.", "to": "/searches", "new": False}] if share >= CFG["disk_full"] else []


def silent(last: str, now: dt.datetime) -> list[dict]:
    """last: the last sign of the engine, in UTC like 'now'. An engine that never ran is not broken, it is new."""
    if not last or now - dt.datetime.fromisoformat(last[:19].replace("T", " ")) < dt.timedelta(hours=CFG["silent_hours"]):
        return []
    hours = int((now - dt.datetime.fromisoformat(last[:19].replace("T", " "))).total_seconds() // 3600)
    return [{"say": f"The engine has not worked for {hours} hours. Look in Render, signal-engine.", "to": "/searches", "new": False}]


def after_run(db, since: str) -> tuple[list[str], bool]:
    """For the end of a run on the server: -> (all open problems, is one of them new)"""
    found = agents(db, over=True) + broken(db) + quiet(db) + sources(db, since) + emptied(db) + disk(db)
    return [a["say"] for a in found], any(a["new"] for a in found)
