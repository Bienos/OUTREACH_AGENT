"""Names, domains and dates. Everything that compares two companies goes through here, so there is one meaning of "the same name"."""
import datetime as dt
import functools
import re
import unicodedata

LEGAL = r"\b(plc|ltd|limited|llp|llc|gmbh|ag|se|kgaa|kg|ohg|mbh|ab|publ|asa|as|a s|aps|oyj|oy|sa|spa|s p a|nv|bv|inc|corp|corporation|co|company|sp z o o|holdings?|group|gruppe|gruppen|koncernen|the|abp|international|grupa|konzern)\b"
SHARED_HOSTS = {"linkedin.com", "google.com", "facebook.com", "medium.com", "github.com", "notion.site", "youtube.com", "gmail.com", "outlook.com", "hotmail.com", "icloud.com", "proton.me"}


@functools.lru_cache(maxsize=50000)
def key(name: str) -> str:
    """'Nordea Bank Abp' and 'nordea bank' give the same key."""
    s = unicodedata.normalize("NFKD", (name or "").replace("ß", "ss").replace("ø", "o").replace("Ø", "O").replace("æ", "ae").replace("ł", "l").replace("Ł", "L"))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    short = re.sub(r"\s+", " ", re.sub(LEGAL, " ", s)).strip()
    return (short or s.strip()).replace(" ", "")


def plain(text: str) -> str:
    """For searching: small letters without marks, so that 'lodz' finds 'Łódź' and 'strasse' finds 'Straße'."""
    s = (text or "").lower().replace("ß", "ss").replace("ø", "o").replace("æ", "ae").replace("ł", "l").replace("đ", "d")
    return re.sub(r"\s+", " ", "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))).strip()


def names(name: str) -> list[str]:
    """Every name inside one cell: 'SEB (Skandinaviska Enskilda Banken)' and 'Nordea Bank Abp / Nordea Group' hold two each."""
    parts = [name or ""]
    parts += [p for p in re.findall(r"\(([^)]+)\)", name or "") if len(key(p)) > 5]      # short ones, like (SGN), belong to many companies
    bare = re.sub(r"\([^)]*\)", " ", name or "")
    parts += [bare] + re.split(r"\s+/\s+|\s+\|\s+", bare)
    out = []
    for p in parts:
        k = key(p)
        if len(k) > 1 and k not in out:
            out.append(k)
    return out


def words(name: str) -> set[str]:
    s = "".join(c for c in unicodedata.normalize("NFKD", name or "") if not unicodedata.combining(c)).lower()
    s = re.sub(LEGAL, " ", re.sub(r"[^a-z0-9]+", " ", s))
    return {w for w in s.split() if len(w) > 2 or w.isdigit()}


def alike(a: str, b: str) -> bool:
    """Good enough to trust an ID that somebody already gave: the same key, one inside the other, or half of the words shared."""
    ka, kb = names(a), names(b)
    if set(ka) & set(kb):
        return True
    if any(min(len(x), len(y)) >= 4 and (x.startswith(y) or y.startswith(x)) for x in ka for y in kb):
        return True
    wa, wb = words(a), words(b)
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.5


GENERIC = {"bank", "banco", "deutsche", "british", "royal", "national", "nordic", "svenska", "norsk", "norges", "danske", "danish", "swiss", "polski", "polska", "bundes", "department", "ministry", "digital", "first", "global", "open", "data", "tech", "credit", "asset", "capital", "insurance", "united", "general", "union", "allianz", "city", "land", "stadt", "universitat", "university", "medical", "health", "energy", "smart", "next", "blue", "green", "red", "one", "new", "euro", "europa", "european", "international", "american", "north", "south", "west", "east", "central", "transport", "team", "house", "easy", "boost", "dynamic", "interstate", "paragon", "luzerner", "zurcher", "berner", "wiener", "berliner", "hamburger", "map", "pol", "circles", "ernst", "athena"}


def brand(name: str) -> str:
    """The word a whole group shares: 'PKO Leasing' and 'PKO Bank Polski' are both 'pko'. Empty when the first word says nothing."""
    w = re.sub(r"[^a-z0-9 ]+", " ", "".join(c for c in unicodedata.normalize("NFKD", name or "") if not unicodedata.combining(c)).lower()).split()
    return w[0] if w and len(w[0]) >= 3 and w[0] not in GENERIC and not re.fullmatch(LEGAL, w[0]) else ""


def slug(url: str) -> str:
    """The last part of a LinkedIn address: the same person whatever the country prefix or slash."""
    return (url or "").split("?")[0].rstrip("/").split("/")[-1].lower()


def domain(url: str) -> str:
    u = re.sub(r"^https?://", "", (url or "").strip().lower()).split("/")[0].split("?")[0].split("@")[-1].split(":")[0]
    u = re.sub(r"^www\d?\.", "", u)
    return u if "." in u and not any(u == h or u.endswith("." + h) for h in SHARED_HOSTS) else ""


JOB_SITE = re.compile(r"^(?:jobs?\w*|careers?\w*|karriere?|karriär|kariera|lediga-jobb|work)\.")
JOB_SYSTEM = re.compile(r"(?:teamtailor|varbi|reachmee|jobylon|greenhouse|ashbyhq|lever|smartrecruiters|personio|recruitee|workable|myworkdayjobs|successfactors|softgarden|linkedin|facebook)\.")


def employer_site(url: str) -> str:
    """'https://jobs.northmoor.example/open' -> 'northmoor.example'. '' for the address of a job system, because that is not the company."""
    d = JOB_SITE.sub("", domain(url))
    return "" if JOB_SYSTEM.search(d + ".") or "." not in d else d


def tender_name(title: str) -> str:
    """'Sweden – IT services: consulting, software development, Internet and support – New customer system' -> 'New customer system'. The start is the same for hundreds of notices."""
    parts = re.split(r" – ", title or "")
    return " – ".join(parts[2:]).strip() or title if len(parts) > 2 else title


def first_link(text: str) -> str:
    m = re.search(r"https?://[^\s|,)\]]+", text or "")
    return m[0] if m else ""


def day(value: str):
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", value or "")
    if not m:
        return None
    try:
        return dt.date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def number(value):
    s = re.sub(r"[^\d]", "", str(value or "").split(".")[0])
    return int(s) if s else None
