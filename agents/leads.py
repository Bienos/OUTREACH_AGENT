"""The lead database that Pat drops on the page Lead database. The website only takes the file and keeps it in the table 'uploads', because it has little memory.
The engine loads it at the start of its next run, before the companies are sorted. The file is deleted when it is loaded, only the counts stay."""
import base64
import gzip
import pathlib
import tempfile
import zlib

from engine import import_people, lead_sheet

from . import clay, emails, sheet, treg

BIGGEST, OPENED = 40_000_000, 250_000_000                                                # bytes that may arrive, and bytes when it is unpacked
KEEP = 10                                                                              # so many results stay on the page


def _open(data: bytes, most: int) -> bytes:
    if data[:2] != b"\x1f\x8b":
        return data[:most]
    try:
        return zlib.decompressobj(31).decompress(data, most)
    except zlib.error:
        return b""


def take(db, data: bytes) -> str:
    """'' when the file is kept for the engine, else what is wrong with it. A file with found email addresses is small and read at once."""
    start = _open(data, 200_000)
    if len(data) < 5_000_000 and emails.read(start if start[:4] != b"PK\x03\x04" else data) is not None and emails.take(db, _open(data, 20_000_000)) is not None:
        return ""
    excel = start[:4] == b"PK\x03\x04"
    if not excel and b"Contact ID" not in start:
        return "This is not the tab LEADS: it has no column Contact ID. In Google Sheets open the tab LEADS and choose File, Download, Comma-separated values (.csv)."
    packed = data if excel or data[:2] == b"\x1f\x8b" else gzip.compress(data, 6)
    with db:
        db.execute("update uploads set state = 'replaced', data = '' where state = 'waiting'")      # only the newest one counts
        db.execute("insert into uploads(kind, data) values (?,?)", ("xlsx" if excel else "csv", base64.b64encode(packed).decode()))
    return ""


def run(db, say=print) -> dict:
    r = db.execute("select id, kind, data from uploads where state = 'waiting' order by id desc limit 1").fetchone()
    if not r:
        return {"lead database": "no new file"}
    with tempfile.TemporaryDirectory() as folder:
        try:
            file = pathlib.Path(folder) / f"leads.{r['kind']}"
            file.write_bytes(_open(base64.b64decode(r["data"]), OPENED))
            lead_sheet.run(str(file), folder, say=say)
            out = import_people.run(db, folder, say=lambda *a: None)["people"]
            state, words = "done", f"{out['read']:,} people read, {out['saved']:,} are in the database now" + "".join(f". {n:,}: {why}" for why, n in out["skipped"].items()) + "."
        except (SystemExit, Exception) as e:                                             # a bad file must not stop the hourly run
            out, state, words = {}, "failed", str(e) if isinstance(e, SystemExit) else f"The file could not be read ({type(e).__name__}). Nothing was changed."
    with db:
        db.execute("update uploads set state = ?, say = ?, data = '', done_at = current_timestamp where id = ?", (state, words[:1000], r["id"]))
        db.execute("delete from uploads where id <= ?", (r["id"] - KEEP,))
    return {"lead database": state, **out}


def about(db) -> dict:
    """For the page: what is in the database, and the last files."""
    n = db.execute("select count(*), sum(case when email <> '' then 1 else 0 end), sum(case when email <> '' and email_state = 'Verified' then 1 else 0 end), sum(case when linkedin <> '' then 1 else 0 end), sum(case when may_write = 'no' then 1 else 0 end), (select count(*) from (select distinct account_id from people) firms) from people").fetchone()
    return {**dict(zip(("people", "emails", "verified", "linkedin", "no", "companies"), (int(x or 0) for x in n))), "to_find": len(emails.waiting(db)), "sheet": sheet.about(db), "clay": clay.about(db), "treg": treg.about(db), "files": [dict(r) for r in db.execute("select state, say, at, done_at from uploads order by id desc limit 5")]}
