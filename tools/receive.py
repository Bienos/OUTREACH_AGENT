"""Temporary helper: takes the first copy of the data over HTTPS and saves it in DATABASE_URL. For a computer that cannot reach the database itself.
It answers only to the token whose SHA-256 is in IMPORT_TOKEN_SHA256, writes only into our own tables, and cannot read anything out except row counts.
While it runs it holds the 'one run at a time' lock, so the engine waits. Take the service away when the copy is done."""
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

BIGGEST = 5_000_000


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
                if table == "done":                                                                    # new rows must get numbers after the copied ones
                    for t in store.NUMBERED:
                        db.execute(f"select setval(pg_get_serial_sequence('{t}', 'id'), greatest((select max(id) from {t}), 1))")
                    return self.say(200, {t: db.execute(f"select count(*) from {t}").fetchone()[0] for t in store.TABLES})
                if table not in store.TABLES:
                    return self.say(400, "unknown table")
                self.say(200, {"saved": db.pg.execute(f"insert into {table} select * from json_populate_recordset(null::{table}, %s::json) on conflict do nothing", (rows,)).rowcount})
            except Exception as e:
                self.say(500, type(e).__name__)
                print(type(e).__name__, str(e)[:300], flush=True)

        def log_message(self, *a): pass
    return Handler


if __name__ == "__main__":
    base = store.connect(os.environ["DATABASE_URL"])
    print("Holds the lock:", base.only_run(), flush=True)
    http.server.HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), make(base, os.environ.get("IMPORT_TOKEN_SHA256", ""))).serve_forever()
