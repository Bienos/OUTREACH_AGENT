"""The website in Polish. Whoever presses PL in the bar gets a cookie, and from then on each page brings dashboard/assets/polish.js with the words of config/polish/.
Only the screen changes. The engine, the database and everything that goes to somebody stay as they are."""
import hashlib
import http.cookies
import json
import pathlib
import urllib.parse as up

HERE = pathlib.Path(__file__).parent.parent
WORDS = {en: pl for f in sorted((HERE / "config" / "polish").glob("*.json")) for en, pl in json.loads(f.read_text()).items()}
SCRIPT = (HERE / "dashboard" / "assets" / "polish.js").read_text().replace("/*WORDS*/{}", json.dumps(WORDS, ensure_ascii=False, separators=(",", ":")), 1).encode()
ADDRESS = "/polish.js"                                                        # behind the password: the words say how the engine works
TAG = f'<script src="{ADDRESS}?{hashlib.sha256(SCRIPT).hexdigest()[:8]}"></script>'          # new words get a new address, so no browser keeps the old ones
SWITCH, SWITCHED = (f'<nav class="lang" aria-label="{label}">' + "".join(f'<b lang="{i}" title="{name}">{i.upper()}</b>' if i == now else f'<a href="/language?to={i}" lang="{i}" hreflang="{i}" title="{name}">{i.upper()}</a>' for i, name in (("en", "English"), ("pl", "Polski"))) + "</nav>" for now, label in (("en", "Language"), ("pl", "Język")))          # the same for a page in English and one in Polish


def on(cookie: str) -> bool:
    try:
        c = http.cookies.SimpleCookie(cookie or "").get("language")
    except http.cookies.CookieError:
        return False
    return bool(c) and c.value == "pl"


def dress(html: str) -> str:
    """The page with the script in front of everything, so that nobody sees the English first. A short message has no head and gets it too."""
    html = html.replace('<html lang="en-GB">', '<html lang="pl">', 1).replace(SWITCH, SWITCHED, 1)
    return html.replace("<head>", "<head>\n" + TAG, 1) if "<head>" in html else TAG + html


def door(html: str) -> str:
    """The login page. It stands before the password, so its few words are changed here and not in the browser."""
    html = html.replace('<html lang="en-GB">', '<html lang="pl">', 1).replace(SWITCH, SWITCHED, 1)
    for en, pl in json.loads((HERE / "config" / "polish" / "login.json").read_text()).items():
        html = html.replace(f">{en}<", f">{pl}<")
    return html


def choice(query: str) -> str:
    """The cookie for a press on EN or PL."""
    pl = up.parse_qs(query).get("to") == ["pl"]
    return f"language={'pl' if pl else ''}; Path=/; Max-Age={31536000 if pl else 0}; HttpOnly; Secure; SameSite=Lax"


def back(referer: str, host: str) -> str:
    """The page where somebody pressed it, with its filters. Never another website."""
    u = up.urlparse(referer or "")
    return u.path + ("?" + u.query if u.query else "") if host and u.netloc == host and u.path.startswith("/") and not u.path.startswith("//") else "/"
