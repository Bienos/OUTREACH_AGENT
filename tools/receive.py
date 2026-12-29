"""Temporary helper: takes people and blocks from the lead database over HTTPS and saves it in DATABASE_URL. For a computer that cannot reach the database itself.
It answers only to the token whose SHA-256 is in IMPORT_TOKEN_SHA256, writes only into the two tables below, and cannot read anything out except row counts.
While it runs it holds the 'one run at a time' lock, so the engine waits. Suspend the service when the copy is done."""
import hashlib
import hmac
import http.server
import json
import os
import pathlib
import sys
import urllib.parse as up

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from agents import store  # noqa: E402
from engine import import_sheets  # noqa: E402

BIGGEST = 5_000_000
TABLES = {"people": "id", "blocks": "account_id"}


def save(table: str) -> str:
    """New rows are added, known ones brought up to date. A person who must not be contacted stays that way. Rows of a company that we do not have are left out."""
    names = [c for c in (import_sheets.PERSON if table == "people" else ["account_id", "company", "state", "why", "until", "checked_at"])]
    new = ", ".join(f"{c} = greatest({table}.{c}, excluded.{c})" if c == "suppressed" else f"{c} = excluded.{c}" for c in names if c != TABLES[table])
    return f"insert into {table} ({', '.join(names)}) select {', '.join('r.' + c for c in names)} from json_populate_recordset(null::{table}, %s::json) r where exists (select 1 from accounts a where a.id = r.account_id) on conflict ({TABLES[table]}) do update set {new}"


def make(db, token_hash: str):
    class Handler(http.server.BaseHTTPRequestHandler):
        def say(self, code: int, what):
            data = json.dumps(what).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.say(200, "ok")

        def do_POST(self):
            given = hashlib.sha256(self.headers.get("x-import-token", "").encode()).hexdigest()
            size = int(self.headers.get("Content-Length") or 0)
            if not token_hash or not hmac.compare_digest(given, token_hash) or size > BIGGEST:
                self.close_connection = True
                return self.say(403, "no")
            rows, table = self.rfile.read(size).decode(), up.parse_qs(up.urlparse(self.path).query).get("table", [""])[0]
            try:
                if table == "done":
                    return self.say(200, {t: db.execute(f"select count(*) from {t}").fetchone()[0] for t in TABLES})
                if table not in TABLES:
                    return self.say(400, "unknown table")
                self.say(200, {"saved": db.pg.execute(save(table), (rows,)).rowcount})
            except Exception as e:
                self.say(500, type(e).__name__)
                print(type(e).__name__, str(e)[:300], flush=True)

        def log_message(self, *a): pass
    return Handler


if __name__ == "__main__":
    base = store.connect(os.environ["DATABASE_URL"])
    print("Holds the lock:", base.only_run(), flush=True)
    http.server.HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), make(base, os.environ.get("IMPORT_TOKEN_SHA256", ""))).serve_forever()
