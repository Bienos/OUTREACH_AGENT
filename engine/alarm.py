"""What is broken and needs a person: a part of the engine that did not finish, a source that gave signals and stopped, and an engine that stands still. It only reads."""
import datetime as dt
import json
import pathlib

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "alarm.json").read_text())


def agents(db, over: bool = False) -> list[dict]:
    """Parts whose last run did not finish. over: the whole run is over, so nothing can still be at work. new: the run before it did finish."""
    newest, out = db.execute("select max(id) from runs").fetchone()[0], []
    for agent, name in CFG["names"].items():
        runs = db.execute("select id, ended from runs where agent = ? order by id desc limit 2", (agent,)).fetchall()
        if runs and not runs[0]["ended"] and (over or runs[0]["id"] != newest):
            out.append({"say": f"{name} did not finish its last run. It tries again every hour.", "to": "/searches", "new": len(runs) < 2 or bool(runs[1]["ended"])})
    return out


def sources(db, since: str = "") -> list[dict]:
    """Sources that gave signals before and can't be read any more. since: the start of this run, new are those that crossed the line in it."""
    rows = [dict(r) for r in db.execute("select name, fails, active, last_at from sources where (fails >= ? or active = 0) and fails > 0 and id in (select source_id from signals where source_id is not null) order by name", (CFG["source_fails"],))]
    if not rows:
        return []
    n, show = len(rows), CFG["show_sources"]
    names = ", ".join(r["name"] for r in rows[:show]) + (f" and {n - show} more" if n > show else "")
    return [{"say": f"{n} {'source' if n == 1 else 'sources'} that gave signals before can't be read any more: {names}.", "to": "/searches?gave=1#list",
             "new": bool(since) and any(r["fails"] == CFG["source_fails"] and (r["last_at"] or "") >= since for r in rows)}]


def silent(last: str, now: dt.datetime) -> list[dict]:
    """last: the last sign of the engine, in UTC like 'now'. An engine that never ran is not broken, it is new."""
    if not last or now - dt.datetime.fromisoformat(last[:19].replace("T", " ")) < dt.timedelta(hours=CFG["silent_hours"]):
        return []
    hours = int((now - dt.datetime.fromisoformat(last[:19].replace("T", " "))).total_seconds() // 3600)
    return [{"say": f"The engine has not worked for {hours} hours. Look in Render, signal-engine.", "to": "/searches", "new": False}]


def after_run(db, since: str) -> tuple[list[str], bool]:
    """For the end of a run on the server: -> (all open problems, is one of them new)"""
    found = agents(db, over=True) + sources(db, since)
    return [a["say"] for a in found], any(a["new"] for a in found)
