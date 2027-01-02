"""Articles that tell the news of many companies at once, such as 'the new IT chiefs of October'. The headline names nobody, so the word rules saw nothing in them.
The reader opens a page that lists the newest articles of a paper, follows the headlines that are such a roundup (title in config/look_for.json, roundups), and makes one item of each paragraph that starts with a company in bold.
Nothing is guessed: the company, the words and the day stand in the paragraph. Rules only, no AI. robots.txt counts for the list and for each article."""
import datetime as dt
import html
import re
import urllib.parse as up

from engine.text import employer_site, like

from .readers import LOOK, Refused, follow_rules, item, page, plain

CFG = LOOK["roundups"]
TITLE, ROLE, COMES, LEAVES, END, NO_COMPANY = (re.compile(CFG[k], re.I) for k in ("title", "role", "comes", "leaves", "end", "no_company"))
PARAGRAPH = re.compile(r"<(p|li)\b[^>]*>\s*<(strong|b)\b[^>]*>(.*?)</\2>(.*?)</\1>", re.S | re.I)
HREF = re.compile(r"<a\b[^>]*?href=[\"']([^\"'#]+)", re.I)
CHANGED = re.compile(r'"date(?:Modified|Published)"\s*:\s*"(\d{4}-\d{2}-\d{2})')
MONTHS = {m: n for names in CFG["months"] for n, m in enumerate(names.split(), 1)}
DAY = re.compile(rf"(\bbis (?:zum )?|\b(?:until|till) )?(?:(\d{{1,2}})\.?\s+)?\b({'|'.join(MONTHS)})\s+(?:(\d{{1,2}}),\s+)?(20\d\d)\b", re.I)
squash = lambda s: "".join(c for c in s.lower() if c.isalnum())


def starts(text: str, latest: dt.date) -> str:
    """The day of the change: the last day that the paragraph names, without the end of a contract ('bis zum 31. Dezember 2029'). Only a month and a year mean its first day. '' when it names none."""
    days = []
    for until, before, month, after, year in DAY.findall(text):
        try:
            d = dt.date(int(year), MONTHS[month.lower()], int(before or after or 1))
        except ValueError:                                                                  # the 31st of a month that has none
            continue
        if not until and d <= latest:
            days.append(d)
    return max(days).isoformat() if days else ""


def entries(text: str, url: str, today: dt.date) -> list[dict]:
    """One article -> one item for each company in it"""
    told, out = max(CHANGED.findall(text), default=""), []
    for _, _, head, rest in PARAGRAPH.findall(text):
        name, words = plain(head).strip(" :–-"), re.sub(r" +(?=[.,;])", "", END.sub("", plain(rest))).strip(" :–-")
        if not 2 <= len(name) <= 70 or len(words) < 40 or NO_COMPANY.search(name) or not ROLE.search(words):
            continue
        first = re.escape(re.split(r"[\s(]", name)[0])
        named = squash(name) in squash(words) or len(first) >= 3 and re.search(rf"(?<!\w){first}", words, re.I)
        day = starts(words, today + dt.timedelta(days=CFG["ahead"]))
        later = day > today.isoformat()
        signal = CFG["signal_leaves"] if LEAVES.search(words) and not COMES.search(words) else CFG["signal_later"] if later else CFG["signal"]
        site = next((d for d in map(employer_site, HREF.findall(rest)) if d and like(name, d) and like(name, d.split(".", 1)[0] + ".x")), "")          # 'newsroom.northmoor.example' is not its website
        proof = words if len(words) <= 320 else words[:320].rsplit(" ", 1)[0]
        short = proof if len(proof) <= 170 else proof[:170].rsplit(" ", 1)[0] + "…"
        x = item(f"{squash(name)}|{day or squash(words)[:60]}", f"{name}: {short}" if named else proof, words + (f" . Employer website: {site}" if site else ""), url, told if later else day, name if named else "")      # a day that is still to come is no day of the news: that is the one of the article
        out.append({**x, "signal": signal, "proof": proof})
    return out


def read(web, address: str, today: dt.date) -> list[dict]:
    """address: the front page of a paper, or one roundup itself"""
    found = [i["link"] for i in page(web, {"address": address}) if TITLE.search(i["title"])][:CFG["articles"]]
    out = {}
    for url in found or [address]:
        follow_rules(web, url)
        try:
            data, r = web.get(url)
        except Refused:
            raise
        except Exception:                                                                  # one article that is gone may not cost the others
            if url == address:
                raise
            continue
        for x in entries(data.decode(getattr(r, "encoding", None) or "utf8", "replace"), url, today):
            out.setdefault(x["item"], x)                                                   # the month and the year tell the same change, it counts once
    return list(out.values())
