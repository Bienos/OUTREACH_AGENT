"""Which companies have to be worked out again. The database notes it by itself when something changes that a line depends on, so the hourly run looks at some companies and not at all of them. Once a day, with new rules and with a new company all of them are worked out (engine/company.py, update)."""

OF = {"signal_details": "{r}.account_id", "people": "{r}.account_id", "contacts": "{r}.account_id", "committee": "{r}.account_id", "company_checks": "{r}.account_id", "talks": "{r}.account_id", "ways": "{r}.account_id", "messages": "{r}.account_id", "signals": "{r}.account_id", "accounts": "{r}.id",
      "checks": "(select account_id from signals where id = {r}.signal_id)", "signal_reviews": "(select account_id from signals where id = {r}.signal_id)", "still_open": "(select account_id from signals where id = {r}.signal_id)", "blocks": "'*'"}          # table: its company. '*' is all of them
ONLY = {"messages": " of sent_at, person"}                                        # an update of these columns only
NEW = {"accounts": "'*'"}                                                         # a new company may be the other entry of one that we know


def _note(company: str) -> str:
    return f"insert into touched(account_id) select coalesce({company}, '-') where true on conflict (account_id) do update set n = touched.n + 1;"


def sqlite() -> str:
    return "\n".join(f"drop trigger if exists t_{t}_{e[:6]};\ncreate trigger t_{t}_{e[:6]} after {e}{ONLY.get(t, '') if e == 'update' else ''} on {t} begin {_note((NEW.get(t, c) if e == 'insert' else c).format(r='old' if e == 'delete' else 'new'))} end;"
                     for t, c in OF.items() for e in ("insert", "update", "delete"))


def postgres() -> str:
    out = []
    for t, c in OF.items():
        for e in ("insert", "update", "delete"):
            name = f"t_{t}_{e}"
            out.append(f"create or replace function {name}() returns trigger language plpgsql as $$ begin {_note((NEW.get(t, c) if e == 'insert' else c).format(r='old' if e == 'delete' else 'new'))} return null; end $$;\n"
                       f"create or replace trigger {name} after {e}{ONLY.get(t, '') if e == 'update' else ''} on {t} for each row execute function {name}();")
    return "\n".join(out)


def waiting(db) -> dict[str, int]:
    return {r[0]: r[1] for r in db.execute("select account_id, n from touched")}


def done(db, was: dict[str, int]) -> None:
    """Takes the notes away. One that came in the meantime has another number and stays."""
    with db:
        db.executemany("delete from touched where account_id = ? and n = ?", list(was.items()))
