"""One search for everything: companies, people, signals, our texts, what we sent and what came back. The table 'searchable' holds one row for each of them, with all its words in small letters without marks. It is worked out from the other tables and can always be made again.
Only rows that changed are written. On Postgres an index of word parts (pg_trgm) finds a word in the middle of a million rows at once."""
import json
import pathlib

from .text import plain

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "history.json").read_text())
KINDS = list(CFG["kinds"])
_t = lambda x: f"coalesce({x}, '')"
_n = lambda x: f"coalesce(length({x}), 0)"
# kind: (ref, company, person, title, what stands under it, day, all words, mark). The mark changes when one of the words does. Long texts are compared by their length
FROM = {
    "company": ("a.id", "a.id", "''", "a.name", f"{_t('a.country')} || '|' || {_t('a.sector')}", "''", f"a.name || ' ' || {_t('a.aliases')} || ' ' || {_t('a.website')} || ' ' || {_t('a.country')} || ' ' || {_t('a.sector')}", "a.name || a.aliases || coalesce(a.website, '') || coalesce(a.country, '') || coalesce(a.sector, '')", "accounts a"),
    "person": ("p.id", "p.account_id", "p.id", "trim(p.first || ' ' || p.last)", "p.title || '|' || a.name", "''", "p.first || ' ' || p.last || ' ' || p.title || ' ' || a.name || ' ' || p.email", "p.first || p.last || p.title || p.email || p.account_id || a.name", "people p join accounts a on a.id = p.account_id"),
    "signal": ("cast(s.id as text)", "s.account_id", "''", "s.signal", "s.title || '|' || a.name", f"coalesce(nullif(s.published, ''), substr(s.saved_at, 1, 10))", f"s.signal || ' ' || s.title || ' ' || a.name || ' ' || {_t('s.proof')} || ' ' || {_t('s.body')}", f"s.signal || a.name || {_n('s.title')} || '-' || {_n('s.body')} || '-' || {_n('s.proof')} || s.account_id", "signals s join accounts a on a.id = s.account_id"),
    "text": ("cast(m.id as text)", "m.account_id", "m.person", "''", "a.name", "substr(m.made_at, 1, 10)", "m.given || '\n' || m.fields", f"m.state || {_n('m.fields')} || '-' || {_n('m.given')} || m.approved_at || m.person", "messages m join accounts a on a.id = m.account_id where m.state <> 'old'"),
    "sent": ("w.id", "min(w.account_id)", "''", "max(w.name)", "max(w.subject) || '|' || max(a.name)", "max(w.date)", "max(w.name) || ' ' || max(w.subject) || ' ' || max(a.name) || ' ' || coalesce(max(l.text), '')", f"max(w.name) || max(w.subject) || {_n('max(l.text)')}", "wrote w join accounts a on a.id = w.account_id left join letters l on l.id = w.id group by w.id"),
    "answer": ("r.id", "r.account_id", "''", "trim(r.first || ' ' || r.last)", "r.preview || '|' || coalesce(a.name, r.company)", "substr(r.at, 1, 10)", "r.first || ' ' || r.last || ' ' || r.email || ' ' || coalesce(a.name, r.company) || ' ' || r.preview || ' ' || r.text", f"r.first || r.last || r.account_id || {_n('r.preview')} || '-' || {_n('r.text')}", "replies r left join accounts a on a.id = r.account_id")}


def ready(db) -> bool:
    """Makes the index, once. Without the extension the search works too, only slower. -> is it there"""
    if not hasattr(db, "pg"):
        return False
    if db.execute("select to_regclass('searchable_words')").fetchone()[0]:
        return True
    try:
        db.pg.execute("create extension if not exists pg_trgm")
        db.pg.execute("create index if not exists searchable_words on searchable using gin (words gin_trgm_ops)")
        return True
    except Exception as e:
        print("The search works without its index:", type(e).__name__, str(e)[:200], flush=True)
        return False


def _ours(text: str, name: str) -> tuple[str, str]:
    """Our own texts are kept as JSON. -> (the person, all words)"""
    given, _, fields = text.partition("\n")
    p = json.loads(given or "{}").get("person", {})
    return f"{p.get('first', '')} {p.get('last', '')}".strip(), " ".join([p.get("first", ""), p.get("last", ""), name, *(str(v) for v in json.loads(fields or "{}").values())])


def refresh(db) -> dict:
    """Brings the search up to date. -> how many rows of each kind changed"""
    n = {}
    for kind, (ref, company, person, title, say, day, words, mark, source) in FROM.items():
        group = source.partition(" group by ")
        base = f"select {ref} as ref, {company} as account_id, {person} as person, {title} as title, {say} as say, {day} as day, {words} as words, {mark} as mark from {group[0]}" + (" group by " + group[2] if group[2] else "")
        rows = db.execute(f"select x.* from ({base}) x left join searchable s on s.kind = ? and s.ref = x.ref where s.mark is null or s.mark <> x.mark", (kind,)).fetchall()
        for i in range(0, len(rows), CFG["batch"]):
            out = []
            for r in rows[i:i + CFG["batch"]]:
                r = dict(r)
                name, text = _ours(r["words"], r["say"]) if kind == "text" else (r["title"], r["words"])
                subject = json.loads(r["words"].partition("\n")[2] or "{}").get("sigSubject", "") + "|" + r["say"] if kind == "text" else r["say"]
                out.append((kind, r["ref"], r["account_id"] or "", r["person"], name, subject[:600], (r["day"] or "")[:10], plain(text[:CFG["text_most"]]), r["mark"]))
            with db:
                db.executemany("insert into searchable(kind, ref, account_id, person, title, say, day, words, mark) values (?,?,?,?,?,?,?,?,?) on conflict (kind, ref) do update set account_id = excluded.account_id, person = excluded.person, title = excluded.title, say = excluded.say, day = excluded.day, words = excluded.words, mark = excluded.mark", out)
            n[kind] = n.get(kind, 0) + len(out)
        if hasattr(db, "pg") and len(rows) > 1000:
            db.pg.execute("analyze searchable")
        with db:
            gone = db.execute(f"delete from searchable where kind = ? and not exists (select 1 from (select {ref} as ref from {group[0]}) x where x.ref = searchable.ref)", (kind,)).rowcount
        if gone:
            n[f"{kind} gone"] = gone
    n["index"] = ready(db)
    return n


def _link(r: dict) -> str:
    import urllib.parse as up
    firm = f"/companies/{up.quote(r['account_id'], safe='')}"
    if r["kind"] == "person":
        return f"{firm}/people/{up.quote(r['ref'], safe='')}"
    if r["kind"] == "signal":
        return f"{firm}/signals#s{r['ref']}"
    return f"{firm}/history" if r["account_id"] and r["kind"] != "company" else firm if r["account_id"] else "/conversations"


def find(db, q: dict) -> dict:
    """q: q, kind, page. Every word has to be there, in any order. What begins with the words comes first, then the kinds in their order, then the newest."""
    words = plain(q.get("q", "")).split()[:6]
    kind = q.get("kind") if q.get("kind") in KINDS else ""
    if not words or max(map(len, words)) < 2:
        return {"rows": [], "found": 0, "all": 0, "page": 1, "pages": 1, "kinds": {}, "short": bool(words)}
    like = ["%" + "".join("!" + c if c in "!%_" else c for c in w) + "%" for w in words]
    where = " and ".join(["words like ? escape '!'"] * len(like))
    kinds = {r[0]: int(r[1]) for r in db.execute(f"select kind, count(*) from searchable where {where} group by kind", like)}
    found = kinds.get(kind, 0) if kind else sum(kinds.values())
    pages, page = max(1, -(-found // CFG["per_page"])), q.get("page", "")
    n = min(max(1, int(page) if page.isascii() and page.isdigit() and len(page) < 7 else 1), pages)
    first = " ".join(words).replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
    order = "case when words like ? escape '!' then 0 else 1 end, case kind " + " ".join(f"when '{k}' then {i}" for i, k in enumerate(KINDS)) + " end, day desc, title, ref"
    rows = [dict(r) for r in db.execute(f"select kind, ref, account_id, person, title, say, day from searchable where {where}{' and kind = ?' if kind else ''} order by {order} limit {CFG['per_page']} offset {(n - 1) * CFG['per_page']}", [*like, *([kind] if kind else []), first])]
    for r in rows:
        r["link"], r["say"] = _link(r), [x for x in r["say"].split("|") if x.strip()]
    return {"rows": rows, "found": found, "all": sum(kinds.values()), "page": n, "pages": pages, "kinds": {k: kinds[k] for k in KINDS if k in kinds}, "short": False}
