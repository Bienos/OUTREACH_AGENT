"""Agent helper, the logos. For each company it opens the start page of the company's own website and keeps the small sign that the page gives to browsers and phones. No LinkedIn, no paid service, no AI.
Only the website that we already have for the company counts, and only when it does not lead to a site with another name: a wrong logo is worse than none. Without a logo the pages show the first letters.
What it found goes into the table 'logos'. Companies with a signal come first, then all the others: Pat asked for them on 1 January 2027."""
import base64
import collections
import concurrent.futures as cf
import html
import json
import re
import struct
import urllib.parse as up

import requests

from engine import limits
from engine.text import domain

from . import picture, store
from .readers import Refused, Web

CFG = json.loads((store.ROOT / "config" / "logos.json").read_text())
RUNS = re.compile(rb"<script|<foreignobject|<!entity|<iframe|\son\w+\s*=|javascript:", re.I)               # a drawing may hold more than a drawing. Then we leave it


def kind(data: bytes) -> str:
    """What the picture is, by its content. '' when it is none, or a dot of a few pixels."""
    k = picture.kind(data)
    if k == "image/png" and len(data) >= 24:
        return k if min(struct.unpack(">II", data[16:24])) >= CFG["smallest"] else ""
    if k:
        return k
    if data[:4] == b"\x00\x00\x01\x00" and len(data) > 6:                                                # several sizes in one file, 0 stands for 256
        return "image/x-icon" if max((data[i] or 256 for i in range(6, min(len(data), 6 + 16 * data[4]), 16)), default=0) >= CFG["smallest"] else ""
    return "image/svg+xml" if re.match(rb"\s*(<\?xml[^>]*>|<!--.*?-->|<!doctype svg[^>\[]*>|\s)*<svg[\s>]", data[:4000], re.I | re.S) and not RUNS.search(data) else ""


def name_of(site: str) -> str:
    """The part of an address that is the name: 'northmoor' in careers.northmoor.co.uk"""
    parts = domain(site).split(".")[:-1]
    while len(parts) > 1 and parts[-1] in ("co", "com", "org", "net", "gov", "ac"):
        parts.pop()
    return parts[-1] if parts else ""


def signs(page: str, base: str) -> list[str]:
    """The addresses of the signs that a page names, the best first: the one for phones, then the big ones."""
    out = []
    for tag in re.findall(r"<link\b[^>]*>", page, re.I):
        at = {k.lower(): html.unescape(a or b or c) for k, a, b, c in re.findall(r"""([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", tag)}
        rel, link = at.get("rel", "").lower().split(), up.urljoin(base, at.get("href", "").strip())
        phone = any(r.startswith("apple-touch-icon") for r in rel)
        if not (phone or "icon" in rel) or not link.startswith("https://"):
            continue
        size = max((int(n) for n in re.findall(r"(\d+)x\d+", at.get("sizes", ""), re.I)), default=0)
        out.append((not phone, not link.split("?")[0].lower().endswith(".svg"), -size, len(out), link))
    return list(dict.fromkeys([x[-1] for x in sorted(out)] + [up.urljoin(base, "/apple-touch-icon.png"), up.urljoin(base, "/favicon.ico")]))


def find(web, site: str) -> tuple[str, str, bytes, str]:
    """-> (found | none | said no | no answer, why or its address, the picture, its kind)"""
    host, page = domain(site), None
    if not host:
        return "none", "No website of its own", b"", ""
    for start in (f"https://{host}/", f"https://www.{host}/"):
        try:
            if not web.allowed(start):
                return "said no", "Its rules (robots.txt) say no", b"", ""
            page = web.get(start)
            break
        except Refused as e:
            return "said no", str(e)[:120], b"", ""
        except requests.HTTPError as e:
            return "no answer", f"Answered {getattr(e.response, 'status_code', 0)}", b"", ""
        except Exception as e:                                                          # some sites answer only with www
            why = type(e).__name__
    if not page:
        return "no answer", why, b"", ""
    there = page[1].url
    if name_of(there) != name_of(host):
        return "none", f"The website leads to {domain(there) or 'a shared site'}"[:120], b"", ""
    for link in signs(page[0].decode("utf8", "replace"), there)[:CFG["tries"]]:
        try:
            if not web.allowed(link) and not (CFG["stores_without_rules"] and web.no_rules(link)):
                continue
            data = web.get(link)[0]
        except Refused as e:
            return "said no", str(e)[:120], b"", ""
        except Exception:
            continue
        if len(data) <= CFG["biggest_kb"] * 1000 and kind(data):
            data = picture.small(data, CFG["side"], CFG["quality"])
            return "found", link[:500], data, kind(data)
    return "none", "No picture that we can show", b"", ""


def todo(db, limit: int) -> list[tuple[str, str]]:
    """Companies with a website, those with a signal first, and there the highest score. A new website is looked at again. No answer gets three tries, and a site without a sign one more look after a while. A site that said no is not asked again.
    'No sign that we can show' was the note before 30 December 2026, when pictures in a store without rules were left out: those are looked at once more at once."""
    days = f"datetime('now', '-{int(CFG['again_days']) * 1440} minutes')"
    return [(r[0], r[1]) for r in db.execute(f"""select a.id, a.website from accounts a left join lines l on l.account_id = a.id left join logos g on g.account_id = a.id
      where a.website <> '' and (g.account_id is null or g.site <> a.website or (g.state in ('no answer', 'none') and g.tries < 3 and g.at < {days}) or g.note = 'No sign that we can show')
      order by case when l.signals > 0 then 0 else 1 end, case when g.account_id is null then 0 else 1 end, l.score is null, l.score desc, a.id limit ?""", (limit,))]


def keep(db, account: str, site: str, got: tuple) -> None:
    state, why, data, k = got
    with db:
        db.execute("""insert into logos(account_id, site, state, note, kind, data) values (?,?,?,?,?,?) on conflict (account_id) do update set tries = case when logos.site = excluded.site then logos.tries + 1 else 1 end,
          site = excluded.site, state = excluded.state, note = excluded.note, kind = excluded.kind, data = excluded.data, at = current_timestamp""", (account, site, state, why, k, base64.b64encode(data).decode()))


def shrink(db) -> int:
    """Logos from before they were made small. Everything else about them stays."""
    n = 0
    for r in db.execute("select account_id, data from logos where state = 'found' and kind not in ('image/webp', 'image/svg+xml')").fetchall():
        data = picture.small(base64.b64decode(r[1]), CFG["side"], CFG["quality"])
        if kind(data) == "image/webp":
            with db:
                n += db.execute("update logos set kind = 'image/webp', data = ? where account_id = ?", (base64.b64encode(data).decode(), r[0])).rowcount
    return n


def due(db, account: str) -> str:
    """The website to look at when somebody opens the page of a company that has no logo yet, else ''. A site that said no is not asked again, and the others once a day at most."""
    r = db.execute("""select a.website from accounts a left join logos g on g.account_id = a.id where a.id = ? and a.website <> ''
      and (g.account_id is null or g.site <> a.website or (g.state in ('no answer', 'none') and g.at < datetime('now', '-1440 minutes')) or g.note = 'No sign that we can show')""", (account,)).fetchone()
    return r[0] if r and CFG["per_run"] != 0 else ""


def run(db, limit=None, web=None, more=lambda: True) -> dict:
    """A few websites at a time, as long as more() says yes."""
    limit, n = limits.most(CFG["per_run"]) if limit is None else limit, collections.Counter()
    if limit < 1:
        return {"logos": "off"}
    if made := shrink(db):
        n["made small"] = made
    while n["websites opened"] < limit and more() and (rows := todo(db, min(CFG["group"], limit - n["websites opened"]))):
        door = web or Web()                                                              # a new one each time: it remembers the rules of every website
        with cf.ThreadPoolExecutor(CFG["at_once"]) as ex:
            jobs = {ex.submit(find, door, site): (a, site) for a, site in rows}
            for f in cf.as_completed(jobs):
                keep(db, *jobs[f], f.result())
                n["websites opened"] += 1
                n[f.result()[0]] += 1
    if not n["websites opened"]:
        return {"logos": "nothing left to look for", **{k: v for k, v in n.items() if v}}
    store.finish(db, store.start(db, "logos"), dict(n))                                  # written down at its end, because it may take hours
    return dict(n)
