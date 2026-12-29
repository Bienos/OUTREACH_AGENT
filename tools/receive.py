"""Temporary helper: takes the private CSV files over HTTPS and imports them into DATABASE_URL. For a computer that cannot reach the database itself.
It answers only to the token whose SHA-256 is in IMPORT_TOKEN_SHA256, imports only the four files of engine/import_people.py, and gives back only counts and what is wrong with a file.
Send each file with POST /?file=people.csv, then POST /?done=2026-12-29 with the day the contact history was taken. Nothing is saved before that.
While it runs it holds the 'one run at a time' lock, so the engine waits. Suspend the service when the copy is done."""
import hashlib
import hmac
import http.server
import json
import os
import pathlib
import sys
import tempfile
import urllib.parse as up

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from agents import store  # noqa: E402
from engine import company, import_people  # noqa: E402

BIGGEST = 40_000_000
FILES = {import_people.CFG[t]["file"] for t in import_people.FILES}


def make(db, token_hash: str, folder: str):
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
            size = self.headers.get("Content-Length") or "0"
            if not token_hash or not hmac.compare_digest(given, token_hash) or not size.isdigit() or int(size) > BIGGEST:
                self.close_connection = True
                return self.say(403, "no")
            data, q = self.rfile.read(int(size)), up.parse_qs(up.urlparse(self.path).query)
            name, done = q.get("file", [""])[0], q.get("done", [""])[0]
            try:
                if name in FILES:
                    (pathlib.Path(folder) / name).write_bytes(data)
                    return self.say(200, {"received": len(data)})
                if not done:
                    return self.say(400, "unknown file")
                out = import_people.run(db, folder, done, say=lambda *a: None)
                for f in FILES:
                    (pathlib.Path(folder) / f).unlink(missing_ok=True)
                self.say(200, {**out, "lines changed": company.refresh(db)})
            except SystemExit as e:
                self.say(400, str(e))
            except Exception as e:
                self.say(500, type(e).__name__)
                print(type(e).__name__, str(e)[:300], flush=True)

        def log_message(self, *a): pass
    return Handler


if __name__ == "__main__":
    base = store.connect(os.environ["DATABASE_URL"])
    print("Holds the lock:", base.only_run(), flush=True)
    with tempfile.TemporaryDirectory() as private:
        http.server.HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), make(base, os.environ.get("IMPORT_TOKEN_SHA256", ""), private)).serve_forever()
