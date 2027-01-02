"""What each source is worth, by rules that stand in config/grades.json. It only reads the database. Shown with python3 run.py grades."""
import collections
import datetime as dt
import json
import pathlib

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "grades.json").read_text())


def grade(s: dict, today: dt.date) -> tuple[str, str]:
    """-> (grade, why). s: a row of 'sources' with fits (of its company), good (signals that nobody called wrong) and since (the first day it was read)"""
    state, days = s["last_state"] or "", (today - dt.date.fromisoformat(s["since"][:10])).days if s["since"] else 0
    if s["account_id"] and s["fits"] == "no":
        return "switch off", "the company does not fit"
    if s["good"]:
        return "stays", "it gave a signal"
    if state.startswith("said no") and "429" not in state:
        return "switch off", "the site says no"
    if state.startswith("failed") and s["fails"] >= CFG["fails"]:
        return "repair", "it does not open any more"
    if not s["last_at"]:
        return "too young", "it was never read"
    if state == "read" and not s["read_count"]:
        return "repair", "it opens and shows nothing"
    if s["kind"] in CFG["other_use"]:
        return "other use", "it speaks about the customers of somebody else"
    if days < CFG["young_days"]:
        return "too young", "nothing yet, and it is new"
    if s["account_id"] or days < CFG["off_days"]:
        return "read less", "nothing so far"
    return "switch off", "nothing for a long time"


def rows(db) -> list[dict]:
    wrong = "select 1 from signal_reviews v where v.signal_id = g.id and v.answer <> 'right'"
    return [dict(r) for r in db.execute(f"""select s.*, coalesce(l.fits, '') as fits, coalesce(g.good, 0) as good, coalesce(f.since, '') as since from sources s left join lines l on l.account_id = s.account_id
      left join (select g.source_id, count(*) as good from signals g where g.source_id is not null and not exists ({wrong}) group by g.source_id) g on g.source_id = s.id
      left join (select source_id, min(first_at) as since from seen group by source_id) f on f.source_id = s.id where s.active = 1""").fetchall()]


def table(db, today: dt.date | None = None) -> dict:
    """-> {(kind, grade, why): how many}"""
    today, n = today or dt.date.today(), collections.Counter()
    for s in rows(db):
        n[(s["kind"] or "", *grade({**s, "since": str(s["since"])}, today))] += 1
    return dict(n)


def show(db, today: dt.date | None = None) -> list[str]:
    n, out = table(db, today), []
    kinds, total = collections.defaultdict(collections.Counter), collections.Counter()
    for (kind, g, why), k in n.items():
        kinds[kind][g] += k
        total[(g, why)] += k
    out.append("\t".join(["kind", *CFG["grades"]]))
    out += ["\t".join([kind, *(str(c[g]) for g in CFG["grades"])]) for kind, c in sorted(kinds.items(), key=lambda x: -sum(x[1].values()))]
    out.append("")
    return out + [f"{k}\t{g}: {why}" for (g, why), k in total.most_common()]
