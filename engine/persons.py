"""One number for one human, where they work, and the button that forgets them.
The number is the id of their first row in 'people'. 'person_keys' says which LinkedIn profiles, email addresses and ids belong to it, so a name from a signal, a campaign or an answer leads to the same human. Nobody is ever joined for good: a wrong key can be taken out again.
Who is forgotten leaves every table. Only the address and the profile stay on the block list, so that nobody writes to them. The database itself keeps them out (sqlite, postgres), because lemlist and the lead database bring the same people again every day."""
import datetime as dt

from .text import key, slug

FORGOTTEN = "Forgotten on request"
SAME = "select lower(regexp_replace(regexp_replace(split_part(coalesce(u, ''), '?', 1), '/+$', ''), '^.*/', ''))"          # as slug() in engine/text.py

# ---- the door: no agent can bring a forgotten person back ----

_is = lambda kind, value: f"exists (select 1 from blocks b where b.kind = '{kind}' and b.value = {value} and b.note = '{FORGOTTEN}')"
DOOR = {          # table: when a new row is about somebody who was forgotten
    "people": f"{_is('email', 'lower(new.email)')} or {_is('linkedin', 'slug_of(new.linkedin)')}",
    "campaign_people": f"{_is('email', 'lower(new.email)')} or {_is('linkedin', 'slug_of(new.linkedin)')}",
    "contacts": _is("email", "lower(new.person)"), "wrote": f"{_is('email', 'lower(new.person)')} or exists (select 1 from touches t join blocks b on b.kind = 'contact' and b.value = t.contact_id and b.note = '{FORGOTTEN}' where t.id = new.id)",
    "profiles": _is("linkedin", "new.slug"), "faces": _is("linkedin", "new.slug"), "found_emails": _is("email", "lower(new.email)"),
    "signal_details": f"{_is('email', 'lower(new.email)')} or {_is('linkedin', 'slug_of(new.linkedin)')}"}


def sqlite() -> str:
    """slug_of() is a function of the connection, see agents/store.py."""
    return "\n".join(f"drop trigger if exists forgotten_{t};\ncreate trigger forgotten_{t} before insert on {t} when {when} begin select raise(ignore); end;" for t, when in DOOR.items())


def postgres() -> str:
    return "\n".join([f"create or replace function slug_of(u text) returns text language sql immutable as $$ {SAME} $$;", "create or replace function stay_out() returns trigger language plpgsql as $$ begin return null; end $$;",
                      *(f"create or replace function forgotten_{t}() returns trigger language plpgsql as $$ begin if {when} then return null; end if; return new; end $$;\ncreate or replace trigger forgotten_{t} before insert on {t} for each row execute function forgotten_{t}();" for t, when in DOOR.items())])


# ---- who is who ----

def refresh(db, today: dt.date | None = None) -> dict:
    """Gives every new person, address and job its place. -> what is new. Nothing is guessed: two keys that lead to different people are marked 'check' and a person looks at them."""
    day, n = (today or dt.date.today()).isoformat(), {}
    add = lambda sql, *args: db.execute(sql, args).rowcount
    with db:
        for t in ("person_keys", "jobs"):                                                       # the wrong person, taken out again with 'It was the wrong company', or joined with their row from the file
            add(f"delete from {t} where not exists (select 1 from people p where p.id = {t}.person_id)")
        n["new keys"] = add("insert into person_keys(kind, value, person_id, source) select 'linkedin', slug_of(linkedin), min(id), 'people' from people where linkedin like '%/in/%' and not exists (select 1 from person_keys h where h.kind = 'linkedin' and h.value = slug_of(linkedin)) group by slug_of(linkedin) on conflict do nothing")
        n["new keys"] += add("insert into person_keys(kind, value, person_id, source) select 'email', lower(p.email), min(coalesce(k.person_id, p.id)), 'people' from people p left join person_keys k on k.kind = 'linkedin' and p.linkedin like '%/in/%' and k.value = slug_of(p.linkedin) where p.email <> '' and not exists (select 1 from person_keys h where h.kind = 'email' and h.value = lower(p.email)) group by lower(p.email) on conflict do nothing")
        number = "coalesce((select k.person_id from person_keys k where k.kind = 'linkedin' and p.linkedin like '%/in/%' and k.value = slug_of(p.linkedin)), (select k.person_id from person_keys k where k.kind = 'email' and p.email <> '' and k.value = lower(p.email)), p.id)"
        n["new people"] = add(f"insert into person_keys(kind, value, person_id, source) select 'id', p.id, {number}, 'people' from people p where not exists (select 1 from person_keys h where h.kind = 'id' and h.value = p.id)")
        if hasattr(db, "pg") and n["new people"] > 1000:                                         # the first time the database knows nothing about this table and would choose the slowest way
            db.pg.execute("analyze person_keys")
        for t in ("signal_details", "campaign_people"):                                          # the address of somebody whose profile we know, and the other way round
            one = f"(select k.person_id from person_keys k where k.kind = 'linkedin' and x.linkedin like '%/in/%' and k.value = slug_of(x.linkedin))"
            two = f"(select k.person_id from person_keys k where k.kind = 'email' and x.email <> '' and k.value = lower(x.email))"
            n["new keys"] += add(f"insert into person_keys(kind, value, person_id, source) select 'email', lower(x.email), min({one}), '{t}' from {t} x where x.email <> '' and not exists (select 1 from person_keys h where h.kind = 'email' and h.value = lower(x.email)) and {one} is not null group by lower(x.email) having count(distinct {one}) = 1 on conflict do nothing")
            n["new keys"] += add(f"insert into person_keys(kind, value, person_id, source) select 'linkedin', slug_of(x.linkedin), min({two}), '{t}' from {t} x where x.linkedin like '%/in/%' and not exists (select 1 from person_keys h where h.kind = 'linkedin' and h.value = slug_of(x.linkedin)) and {two} is not null group by slug_of(x.linkedin) having count(distinct {two}) = 1 on conflict do nothing")
            apart = db.execute(f"select distinct b.value from {t} x join person_keys a on a.kind = 'linkedin' and a.value = slug_of(x.linkedin) join person_keys b on b.kind = 'email' and b.value = lower(x.email) where x.email <> '' and x.linkedin like '%/in/%' and b.sure = 'yes' and a.person_id <> b.person_id").fetchall()
            db.executemany("update person_keys set sure = 'check' where kind = 'email' and value = ?", [(r[0],) for r in apart])          # two steps: as one question the database looked at every key for every row
        here = "j.row_id = p.id and j.until = '' and j.account_id = p.account_id and j.title = p.title"
        n["jobs that ended"] = add(f"update jobs set until = ? where until = '' and not exists (select 1 from people p where p.id = jobs.row_id and p.account_id = jobs.account_id and p.title = jobs.title)", day)
        add(f"insert into jobs(row_id, person_id, account_id, title, since, seen_at) select p.id, k.person_id, p.account_id, p.title, p.since, ? from people p join person_keys k on k.kind = 'id' and k.value = p.id where not exists (select 1 from jobs j where {here}) on conflict do nothing", day)
    n["to look at"] = db.execute("select count(*) from person_keys where sure = 'check'").fetchone()[0]
    return n


def number(db, *, id: str = "", linkedin: str = "", email: str = "") -> str:
    """-> the number of this human, or '' when we don't know them. An unsure key does not count."""
    for kind, value in (("id", id), ("linkedin", slug(linkedin) if "/in/" in linkedin.lower() else ""), ("email", email.strip().lower())):
        r = value and db.execute("select person_id from person_keys where kind = ? and value = ? and sure = 'yes'", (kind, value)).fetchone()
        if r:
            return r[0]
    return ""


def jobs(db, id: str) -> list[dict]:
    """Every job we know of this human, the newest first."""
    n = number(db, id=id) or id
    return [dict(r) for r in db.execute("select j.row_id, j.account_id, a.name as company, j.title, j.since, j.until, j.seen_at from jobs j join accounts a on a.id = j.account_id where j.person_id = ? order by j.until <> '', j.until desc, j.seen_at desc, a.name", (n,))]


# ---- forgotten ----

def _in(values) -> tuple[str, list]:
    values = sorted(v for v in values if v) or ["-"]
    return f"({', '.join('?' * len(values))})", values


def _only_named(db, id: str, account: str) -> list[dict]:
    """Somebody whom we know only from a signal has no row in 'people'. Their id is made of the profile or the name, as in engine/company.py."""
    out = []
    for r in db.execute("select account_id, person, linkedin, email from signal_details where account_id = ? and person <> ''", (account,)):
        first, _, last = r["person"].strip().partition(" ")
        if id in ("signal:" + (slug(r["linkedin"]) or "-"), "signal:" + key(first + last)):
            out.append({"id": id, "account_id": account, "first": first, "last": last, "linkedin": r["linkedin"], "email": r["email"]})
    return out


def traces(db, id: str, account: str = "") -> dict[str, set] | None:
    """Everything that leads to this human: the ids of their rows, their addresses, profiles and numbers in lemlist. None when we don't know them. account: needed for somebody who stands only in a signal"""
    n = number(db, id=id) or id
    rows = [dict(r) for r in db.execute("select id, account_id, first, last, linkedin, email from people where id = ? or id in (select value from person_keys where kind = 'id' and person_id = ?)", (id, n))]
    rows = rows or (_only_named(db, id, account) if id.startswith("signal:") else [])
    if not rows:
        return None
    keys = {k: {r[0] for r in db.execute("select value from person_keys where person_id = ? and kind = ? and sure = 'yes'", (n, k))} for k in ("email", "linkedin")}
    t = {"id": {n, *(r["id"] for r in rows)}, "email": keys["email"] | {r["email"].lower() for r in rows}, "linkedin": keys["linkedin"] | {slug(r["linkedin"]) for r in rows if "/in/" in r["linkedin"]}, "account": {r["account_id"] for r in rows}, "name": {f"{r['first']} {r['last']}".strip() for r in rows}}
    for x in ("email", "linkedin", "name"):
        t[x] -= {""}
    t["id"] |= {f"{p}:{s}" for p in ("signal", "found") for s in t["linkedin"]}
    mine = lambda r: (r["email"] or "").lower() in t["email"] or ("/in/" in (r["linkedin"] or "") and slug(r["linkedin"]) in t["linkedin"])
    marks, args = _in(t["account"])
    for table in ("campaign_people", "replies", "signal_details"):
        got = [dict(r) for r in db.execute(f"select * from {table} where account_id in {marks} or account_id = ''", args) if mine(r) or table == "signal_details" and r["person"].strip() in t["name"]]
        t[table] = {str(r[{"campaign_people": "lead_id", "replies": "id", "signal_details": "signal_id"}[table]]) for r in got}
        t["email"] |= {r["email"].lower() for r in got if r["email"]}
    mails, mail_args = _in(t["email"])
    names, name_args = _in(t["name"])
    answers, answer_args = _in(t["replies"])
    t["contact"] = {r[0] for r in db.execute(f"select contact_id from mails where id in {answers}", answer_args)} | {r[0] for r in db.execute(f"select contact_id from touches where contact_id <> '' and id in (select id from wrote where person in {mails} or (person = '' and name in {names} and account_id in {marks}))", [*mail_args, *name_args, *args])}
    t["contact"] -= {""}
    contacts, contact_args = _in(t["contact"])
    t["wrote"] = {r[0] for r in db.execute(f"select id from wrote where person in {mails} or id in (select id from touches where contact_id in {contacts}) or (person = '' and name in {names} and account_id in {marks})", [*mail_args, *contact_args, *name_args, *args])}
    t["mails"] = {r[0] for r in db.execute(f"select id from mails where contact_id in {contacts} or id in {answers}", [*contact_args, *answer_args])}
    ids, id_args = _in(t["id"])
    t["messages"] = {str(r[0]) for r in db.execute(f"select id from messages where person in {ids}", id_args)}
    return t


def forget(db, id: str, account: str = "") -> dict | None:
    """Takes this human out of every table, and puts the address and the profile on the block list. -> the companies to work out again, and how many rows are gone. What stands in lemlist, Pipedrive and the Google Sheet has to be deleted there."""
    t, gone = traces(db, id, account), 0
    if not t:
        return None
    numbers = lambda of: {int(x) for x in t[of]}

    def out(table: str, column: str, values, where: str = ""):
        nonlocal gone
        marks, args = _in(values)
        gone += db.execute(f"delete from {table} where {column} in {marks}{where}", args).rowcount if values else 0
    with db:
        for kind in ("email", "linkedin", "contact"):
            db.executemany("insert into blocks(kind, value, note, source) values (?,?,?,'Website') on conflict (kind, value) do update set note = excluded.note", [(kind, v, FORGOTTEN) for v in sorted(t[kind])])
        for table in ("launches", "placed", "linkedin_steps"):
            out(table, "message_id", numbers("messages"))
        out("messages", "id", numbers("messages"))
        for table in ("decisions", "ways", "committee", "idea_people"):
            out(table, "person", t["id"])
        for table in ("found_people", "found_emails", "clay", "treg"):
            out(table, "person_id", t["id"])
        for table in ("profiles", "faces"):
            out(table, "slug", t["linkedin"])
        out("found_emails", "email", t["email"])
        for table in ("letters", "touches", "wrote"):
            out(table, "id", t["wrote"])
        for table, column in (("pages", "mail_id"), ("mails", "id")):
            out(table, column, t["mails"])
        for table, column in (("boxes", "reply_id"), ("outbox", "reply_id"), ("drafts", "reply_id"), ("replies", "id")):
            out(table, column, t["replies"])
        out("contacts", "person", t["email"] | t["id"])
        out("campaign_people", "lead_id", t["campaign_people"])
        out("sheet_rows", "ours", t["id"], " and tab = 'leads'")
        ids, args = _in(t["id"])
        db.execute(f"update meetings set person = '', name = '', notes = '' where person in {ids}", args)
        for table in ("history", "sheet_now"):
            db.execute(f"update {table} set person = '' where person in {ids}", args)
        db.execute(f"update history set row_id = '' where what = 'people' and row_id in {ids}", args)
        marks, args = _in(numbers("signal_details") or {-1})
        db.execute(f"update signal_details set person = '', title = '', sure = '', why = '', linkedin = '', email = '' where signal_id in {marks}", args)
        for kind, refs in (("person", t["id"]), ("text", t["messages"]), ("sent", t["wrote"]), ("answer", t["replies"])):
            out("searchable", "ref", refs, f" and kind = '{kind}'")
        out("jobs", "person_id", t["id"])
        out("person_keys", "person_id", t["id"])
        out("people", "id", t["id"])
        for a in sorted(t["account"]):
            out("outreach", "account_id", {a})                                                  # the line holds their name. It is worked out again right after this
            db.execute("insert into history(account_id, what, row_id, field, now, who) values (?, 'people', '', 'forgotten', 'yes', ?)", (a, db.who))
        db.execute("delete from counted")
        if db.execute("select to_regclass('people_old')").fetchone()[0] if hasattr(db, "pg") else db.execute("select 1 from sqlite_master where name = 'people_old'").fetchone():      # the copy of the first table, as long as it is there
            old = {r[0] for r in db.execute("select id, email, linkedin from people_old") if r[0] in t["id"] or r[1].lower() in t["email"] or slug(r[2]) in t["linkedin"]}
            out("people_old", "id", old)
    return {"accounts": sorted(t["account"]), "rows": gone}
