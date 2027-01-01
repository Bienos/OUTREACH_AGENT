"""What changed, when and by whom. The database writes it down by itself, with triggers, so no part of the code can forget it. Lines are only added.
Only the numbers of our own rows stand in it, never a name or an address. It holds what other tables do not keep: a new state, new points, another decision. What has its own date, such as an email we sent, is read from there (engine/timeline.py)."""

WATCH = {       # table: (the company, the person, the number of the row, the columns that count). {r} is the new row
    "lines": ("{r}.account_id", "''", "{r}.account_id", ("state", "score")),
    "decisions": ("{r}.account_id", "{r}.person", "{r}.account_id", ("decision", "person")),
    "messages": ("{r}.account_id", "{r}.person", "{r}.id", ("state",)),
    "replies": ("{r}.account_id", "''", "{r}.id", ("kind", "state", "account_id")),
    "talks": ("{r}.account_id", "''", "{r}.account_id", ("state", "next_at")),
    "meetings": ("{r}.account_id", "{r}.person", "{r}.id", ("state", "day")),
    "people": ("{r}.account_id", "{r}.id", "{r}.id", ("title", "email_state", "may_write", "account_id")),
    "accounts": ("{r}.id", "''", "{r}.id", ("country", "sector", "people")),
    "signal_reviews": ("(select account_id from signals where id = {r}.signal_id)", "''", "{r}.signal_id", ("answer",)),
}
FIRST = {"lines": ("state", "score"), "decisions": ("decision",), "messages": ("state",), "talks": ("state",), "meetings": ("state",), "signal_reviews": ("answer",)}          # here a new row is news too. New companies, people, signals and answers have their own date already
START = "the first day"                                                          # who: the state and the points of each company when the history began


def _put(table: str, field: str, new: bool) -> str:
    company, person, row, _ = WATCH[table]
    of = lambda x: x.format(r="new")
    text = lambda x: f"coalesce(cast({x} as text), '')"
    return (f"insert into history(account_id, person, what, row_id, field, was, now, who) values ({text(of(company))}, {text(of(person))}, '{table}', {text(of(row))}, '{field}', "
            f"{"''" if new else text('old.' + field)}, {text('new.' + field)}, who_now());")


def sqlite() -> str:
    """who_now() is a function of the connection, see agents/store.py."""
    out = []
    for t, (*_, fields) in WATCH.items():
        for f in fields:
            out.append(f"drop trigger if exists h_{t}_{f};\ncreate trigger h_{t}_{f} after update of {f} on {t} when old.{f} is not new.{f} begin {_put(t, f, False)} end;")
        if t in FIRST:
            out.append(f"drop trigger if exists h_{t}_new;\ncreate trigger h_{t}_new after insert on {t} begin {" ".join(_put(t, f, True) for f in FIRST[t])} end;")
    return "\n".join(out)


def postgres() -> str:
    out = ["create or replace function who_now() returns text language sql stable as $$ select coalesce(current_setting('app.who', true), '') $$;"]
    make = lambda name, body, event, t, when="": (f"create or replace function {name}() returns trigger language plpgsql as $$ begin {body} return null; end $$;\n"
                                                  f"create or replace trigger {name} after {event} on {t} for each row {when}execute function {name}();")
    for t, (*_, fields) in WATCH.items():
        other = [f"old.{f} is distinct from new.{f}" for f in fields]
        out.append(make(f"h_{t}", " ".join(f"if {o} then {_put(t, f, False)} end if;" for o, f in zip(other, fields)), "update", t, f"when ({' or '.join(other)}) "))
        if t in FIRST:
            out.append(make(f"h_{t}_new", " ".join(_put(t, f, True) for f in FIRST[t]), "insert", t))
    return "\n".join(out)


def keep_sent(db) -> int:
    """Every message that lemlist told us about, by number only. lemlist shows the last 90 days, and with each check the older ones leave the table 'wrote'. -> how many are new"""
    with db:
        return db.execute("""insert into history(at, account_id, person, what, row_id, field, now, who) select w.date, w.account_id, coalesce((select k.person_id from person_keys k where k.kind = 'email' and k.value = w.person and k.sure = 'yes'), ''), 'wrote', w.id, 'sent', w.way, 'lemlist'
          from wrote w where not exists (select 1 from history h where h.what = 'wrote' and h.row_id = w.id and h.account_id = w.account_id)""").rowcount


def begin(db) -> int:
    """Once: where every company with a signal stands today, so that the first change has a 'before'. -> how many lines"""
    if db.execute("select 1 from history limit 1").fetchone():
        return 0
    return sum(db.execute(f"insert into history(account_id, what, row_id, field, now, who) select account_id, 'lines', account_id, '{f}', cast({f} as text), ? from lines where score is not null", (START,)).rowcount for f in ("state", "score"))
