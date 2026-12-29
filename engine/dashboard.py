"""The dashboard: one HTML file with everything in it. It shows what the engine did, how far each find came and how far to trust it.
Every number is counted from the database at the moment the page is written. The file holds company data, so it belongs in data/ and never in Git."""
import base64
import collections
import datetime as dt
import json
import os
import pathlib

HERE = pathlib.Path(__file__).parent.parent / "dashboard"
READER_NAMES = {"page": "News pages", "rss": "News feeds", "workable": "Job pages on Workable", "ted": "Tenders", "find_a_tender": "Tenders"}            # every other reader reads job pages
BY_HEADLINE = {"likely", "check"}                   # the company was found by its name in a headline, not named by the source


def source_state(state: str, last_at) -> tuple[str, str]:
    """-> (read | no | failed | never, the reason in plain words)"""
    s = state or ""
    if not last_at:
        return "never", "Not read yet, waiting for its turn"
    if s == "read":
        return "read", ""
    if "slow down" in s or "429" in s:
        return "no", "Asked us to slow down"
    if "robots.txt" in s:
        return "no", "Its rules (robots.txt) say no"
    if s.startswith("said no"):
        return "no", "Refused to answer"
    if " 404 " in s or " 410 " in s:
        return "failed", "The page is gone, needs a new address"
    return "failed", "No connection or an error on their side"


def _stage(run) -> dict:
    if not run:
        return {"tone": "off", "say": "Has not run yet"}
    if run["ended"]:
        return {"tone": "good", "say": "Finished its last run"}
    return {"tone": "look", "say": "Did not finish its last run"}


def numbers(db, today=None, env=os.environ) -> dict:
    today = (today or dt.date.today()).isoformat()
    one = lambda q: db.execute(q).fetchone()[0] or 0

    sources, why, kinds = collections.Counter(), collections.Counter(), {}
    for s in db.execute("select reader, last_state, last_at, read_count from sources"):
        state, reason = source_state(s["last_state"], s["last_at"])
        sources[state] += 1
        if reason:
            why[state, reason] += 1
        k = kinds.setdefault(READER_NAMES.get(s["reader"], "Other job pages"), collections.Counter())
        k[state] += 1
        k["items"] += int(s["read_count"] or 0)

    finds = {r["state"]: int(r["n"]) for r in db.execute("select state, count(*) n from finds group by state")}
    second = {r[0] for r in db.execute("select distinct signal_id from proofs")}
    rows, reviewed = [], 0
    for r in db.execute("select s.id, a.name, a.country, a.sector, a.people, s.signal, s.title, s.proof, s.link, s.published, s.sure, s.how, s.fits, s.fits_why, s.points, s.state from signals s join accounts a on a.id = s.account_id where s.source_id is not null order by s.points desc, s.published desc, s.id"):
        reviewed += r["state"] != "new"
        rows.append({"company": r["name"], "country": r["country"] or "", "sector": r["sector"] or "", "people": r["people"], "signal": r["signal"], "title": r["title"], "words": r["proof"] or "", "link": r["link"] or "", "date": r["published"] or "",
                     "sure": r["sure"], "how": r["how"], "fits": r["fits"] or "unknown", "why": r["fits_why"] or "", "points": round(r["points"] or 0), "second": r["id"] in second})
    count = lambda key: dict(collections.Counter(r[key] for r in rows).most_common())

    runs = [{"id": r["id"], "agent": r["agent"], "started": str(r["started"])[:19], "ended": str(r["ended"] or "")[:19], "numbers": json.loads(r["numbers"] or "{}")} for r in db.execute("select * from runs order by id desc limit 12")]
    last = {a: next((r for r in runs if r["agent"] == a), None) for a in ("searcher", "matcher")}
    waiting = finds.get("needs reader", 0)
    reader = {"tone": "good", "say": "On"} if env.get("ANTHROPIC_API_KEY") and env.get("READER_LIMIT") != "0" else {"tone": "off", "say": "Off" if env.get("ANTHROPIC_API_KEY") else "Off, needs a key"}
    return {
        "as_of": max((r["ended"] or r["started"] for r in runs), default=""), "today": today,
        "stages": {"searcher": _stage(last["searcher"]), "matcher": _stage(last["matcher"]), "reader": reader, "outreach": {"tone": "off", "say": "Not connected yet"},
                   "timer": {"tone": "good", "say": "Runs on the server"} if env.get("RENDER") else {"tone": "off", "say": "Started by hand"}},
        "sources": {k: sources[k] for k in ("read", "never", "no", "failed")}, "source_why": [{"state": s, "why": w, "n": n} for (s, w), n in why.most_common()],
        "source_kinds": sorted(({"name": k, "all": sum(c[s] for s in ("read", "never", "no", "failed")), "read": c["read"], "items": c["items"]} for k, c in kinds.items()), key=lambda x: -x["all"]),
        "items": sum(c["items"] for c in kinds.values()),
        "finds": {"matched": finds.get("matched", 0), "new": finds.get("new company", 0), "reader": waiting, "line": finds.get("waiting", 0) + finds.get("taken", 0), "dropped": finds.get("dropped", 0)},
        "signals": rows, "companies": len({r["company"] for r in rows}), "fits": {k: count("fits").get(k, 0) for k in ("yes", "check", "unknown", "no")},
        "trust": {"link": sum(r["link"].startswith("http") for r in rows), "date": sum(bool(r["date"]) for r in rows), "words": sum(bool(r["words"]) for r in rows), "company": sum(r["sure"] not in BY_HEADLINE for r in rows),
                  "size": sum(r["fits"] != "unknown" for r in rows), "second": sum(r["second"] for r in rows), "reviewed": reviewed},
        "sheet": {"all": one("select count(*) from signals where source_id is null"), "no_date": one("select count(*) from signals where source_id is null and coalesce(published, '') = ''"),
                  "future": one(f"select count(*) from signals where source_id is null and published > '{today}'")},
        "accounts": one("select count(*) from accounts"), "runs": runs,
    }


def page(db, **k) -> str:
    html = (HERE / "template.html").read_text()
    for f in sorted((HERE / "assets").iterdir()):
        kind = {".woff2": "font/woff2", ".webp": "image/webp", ".svg": "image/svg+xml"}.get(f.suffix)
        if kind:
            html = html.replace(f"assets/{f.name}", f"data:{kind};base64,{base64.b64encode(f.read_bytes()).decode()}")
    data = json.dumps(numbers(db, **k), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")          # a headline can hold </script>
    return html.replace("/*DATA*/null", data)
