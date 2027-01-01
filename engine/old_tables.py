"""One time only: the first Closer had its own tables 'people' and 'blocks'. This moves what they hold into the tables of store.sql.
The old ones are kept as people_old and blocks_old. While the move is not finished they are called people_moving and blocks_moving, so a run that dies is picked up by the next one."""
import collections
import datetime as dt
import re

from .text import day, first_link, key, plain, slug

SOURCE = "Earlier check in Pipedrive and lemlist"
WAIT_DAYS = 90                                                                        # what the old check counted with


def _columns(db, table: str) -> set[str]:
    if hasattr(db, "pg"):
        return {r[0] for r in db.execute("select column_name from information_schema.columns where table_schema = current_schema() and table_name = ?", (table,))}
    return {r[1] for r in db.execute(f"pragma table_info({table})")}


def set_aside(db) -> bool:
    """-> True when there is something to bring over"""
    if not hasattr(db, "pg") and ("suppressed" in _columns(db, "people") or "checked_at" in _columns(db, "blocks")):      # SQLite renames no table while a trigger reads columns that the old one does not have. They are made again at the end
        for r in db.execute("select name from sqlite_master where type = 'trigger'").fetchall():
            db.execute(f"drop trigger {r[0]}")
        db.execute("pragma user_version = 0")
    if "suppressed" in _columns(db, "people"):
        db.execute("drop index if exists people_account")
        db.execute("alter table people rename to people_moving")
    if "checked_at" in _columns(db, "blocks"):
        db.execute("alter table blocks rename to blocks_moving")
    return bool(_columns(db, "people_moving") or _columns(db, "blocks_moving"))


def contact(b: dict) -> dict | None:
    """An old block -> a line of the table 'contacts'. None when nothing stood in the way."""
    state, why = b["state"], b["why"]
    quoted = re.search(r"“(.+?)”", why)
    owner = re.match(r"(.+) owns this company", why)
    until = day(b["until"])
    kind, date, what = "ask first", "", why or f"The earlier check said: {state}."      # what we can't sort stays a reason to ask
    if not state:
        return None
    if state == "Not now":
        kind, what = "client", ""
    elif state == "In lemlist":
        kind, what = "campaign", quoted[1] if quoted else ""
    elif state == "Wait" and until and until.year < 9999:
        kind, date, what = "written", (until - dt.timedelta(days=WAIT_DAYS)).isoformat(), ""
    elif "open deal in Pipedrive" in why:
        kind, what = "open deal", ""
    elif why.startswith("Marked as in talks"):
        kind, what = "in talks", ""
    elif owner:
        kind, what = "colleague", owner[1]
    return {"account_id": b["account_id"], "kind": kind, "date": date, "what": what}


def bring_over(db, there: bool) -> None:
    """Runs inside one 'with db'."""
    if not there:
        return
    accounts = {r[0]: r[1] for r in db.execute("select id, name from accounts")}
    rows = [dict(r) for r in db.execute("select * from people_moving order by id")] if _columns(db, "people_moving") else []
    rows = [p for p in rows if p["account_id"] in accounts]
    links, same, now = collections.defaultdict(list), {}, {}
    if any(p["from_signal"] for p in rows):
        for r in db.execute("select id, account_id, link from signals"):
            links[r["account_id"], first_link(r["link"])].append(r["id"])

    def keep(p):
        db.execute("insert or ignore into people(id, account_id, first, last, title, team, level, country, linkedin, email, email_state, may_write, why_not, search) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (p["id"], p["account_id"], p["first"], p["last"], p["title"], p["team"], p["level"], p["country"], p["linkedin"], p["email"].lower(), p["email_state"], "no" if p["suppressed"] else "yes", "Must not be contacted" if p["suppressed"] else "", plain(f"{p['first']} {p['last']}")))
    for p in rows:
        if not p["from_signal"]:
            keep(p)
            for k in ("l" + slug(p["linkedin"]) if p["linkedin"] else "", "n" + key(p["first"] + p["last"])):
                if k:
                    same.setdefault((p["account_id"], k), p["id"])
    for p in rows:                                                                     # the people named in a signal belong to that signal now
        if not p["from_signal"]:
            continue
        ids = links[p["account_id"], p["for_link"]] if p["for_link"] else []
        known = (same.get((p["account_id"], "l" + slug(p["linkedin"]))) if p["linkedin"] else None) or same.get((p["account_id"], "n" + key(p["first"] + p["last"])))
        for i in ids:
            db.execute("insert or ignore into signal_details(signal_id, account_id, person, title, sure, why, linkedin, email) values (?,?,?,?,?,?,?,?)", (i, p["account_id"], f"{p['first']} {p['last']}".strip(), p["title"], p["from_signal"], p["why"], p["linkedin"], p["email"]))
        if not ids and not known:
            keep(p)
        elif p["suppressed"]:
            for kind, value in (("email", p["email"].lower()), ("linkedin", slug(p["linkedin"]))):
                if value:
                    db.execute("insert or ignore into blocks(kind, value, note, source) values (?,?,?,?)", (kind, value, "Must not be contacted", SOURCE))
            db.execute("update people set may_write = 'no', why_not = 'Must not be contacted' where id = ?", (known or "",))
        if ids or known:
            now[p["account_id"], p["id"]] = known or "signal:" + (slug(p["linkedin"]) or key(p["first"] + p["last"]))
    if _columns(db, "decisions"):                                                      # an approval belongs to the same person under the new id
        for (account, was), new in now.items():
            db.execute("update decisions set person = ? where account_id = ? and person = ?", (new, account, was))
    if _columns(db, "blocks_moving"):
        for b in [dict(r) for r in db.execute("select * from blocks_moving")]:
            if key(accounts.get(b["account_id"], "")) != key(b["company"]) or not b["company"]:
                continue                                                               # checked for another company: this one still has to be checked
            db.execute("insert or ignore into company_checks(account_id, checked_at) values (?,?)", (b["account_id"], b["checked_at"][:10]))
            c = contact(b)
            if c:
                db.execute("insert or ignore into contacts(account_id, kind, date, what, source) values (?,?,?,?,?)", (c["account_id"], c["kind"], c["date"], c["what"], SOURCE))
        db.execute("alter table blocks_moving rename to blocks_old")
    if _columns(db, "people_moving"):
        db.execute("alter table people_moving rename to people_old")
