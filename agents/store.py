"""One small database that both agents share."""
import json
import pathlib
import sqlite3

ROOT = pathlib.Path(__file__).parent.parent


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("pragma journal_mode=wal")
    db.executescript((ROOT / "store.sql").read_text())
    return db


def start(db, agent: str) -> int:
    with db:
        return db.execute("insert into runs(agent, started) values (?, current_timestamp)", (agent,)).lastrowid


def finish(db, run: int, numbers: dict) -> None:
    with db:
        db.execute("update runs set ended = current_timestamp, numbers = ? where id = ?", (json.dumps(numbers), run))
