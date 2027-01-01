"""Names, domains and dates. Everything that compares two companies goes through here, so there is one meaning of "the same name"."""
import datetime as dt
import functools
import re
import unicodedata

LEGAL = r"\b(plc|ltd|limited|llp|llc|gmbh|ag|se|kgaa|kg|ohg|mbh|ab|publ|asa|as|a s|aps|oyj|oy|sa|spa|s p a|nv|bv|inc|corp|corporation|co|company|sp z o o|holdings?|group|gruppe|gruppen|koncernen|the|abp|international|grupa|konzern|aktiebolag(?:et)?)\b"
LAST = re.compile(r" (?:s a|n v|b v|a b|a g|k g|p l c|s k a|sp k|s r l|srl|s a r l|sarl|sf|hf|sce|eg|e v|a o r|aor|ggmbh|spolka akcyjna|spolka z ograniczona odpowiedzialnoscia|aktiengesellschaft|gesellschaft mit beschrankter haftung|osakeyhtio(?: julkinen)?)$")      # legal forms too, but only as the last words: E.V. Cargo is a name
HOME = {"Sweden": "sverige|sweden", "Norway": "norge|norway", "Denmark": "danmark|denmark", "Finland": "suomi|finland", "Germany": "deutschland|germany", "Austria": "osterreich|austria", "Switzerland": "schweiz|suisse|switzerland", "Poland": "polska|poland", "United Kingdom": "uk|united kingdom|great britain"}
BRANCH = re.compile(r" (?:filial i [a-z]+|zweigniederlassung [a-z ]+|niederlassung [a-z ]+|oddzial w [a-z ]+|uk branch|german branch.*)$")
SHARED_HOSTS = {"linkedin.com", "google.com", "facebook.com", "medium.com", "github.com", "notion.site", "youtube.com", "gmail.com", "outlook.com", "hotmail.com", "icloud.com", "proton.me"}


@functools.lru_cache(maxsize=50000)
def key(name: str) -> str:
    """'Nordea Bank Abp' and 'nordea bank' give the same key."""
    s = unicodedata.normalize("NFKD", (name or "").replace("ß", "ss").replace("ø", "o").replace("Ø", "O").replace("æ", "ae").replace("ł", "l").replace("Ł", "L"))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    short = _bare(s)
    return (short or s).replace(" ", "")


def _bare(s: str) -> str:
    """Without the legal form. 'hansen gmbh and co kg' -> 'hansen', 'morska s a' -> 'morska'. s: small plain words, as key() makes them"""
    while (shorter := LAST.sub("", re.sub(r"\s+", " ", re.sub(LEGAL, " ", re.sub(r"\band co\b", " ", s))).strip())) != s:
        s = shorter
    return s


def at_home(name: str) -> tuple[str, str]:
    """'Ellevio Sverige AB' -> ('ellevio', 'Sweden'): the name without the country or the branch at its end, and that country. ('', '') when there is none. It is the same company only when we know one with that name in that country."""
    s = re.sub(r"[^a-z0-9]+", " ", plain(name)).strip()
    cut = BRANCH.sub("", s)
    s = _bare(cut)
    for country, words in HOME.items():
        if m := re.fullmatch(rf"(.{{3,}}) (?:{words})", s):
            return _bare(m[1]).replace(" ", ""), country
    return (s.replace(" ", ""), "") if cut != re.sub(r"[^a-z0-9]+", " ", plain(name)).strip() else ("", "")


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


def spellings(name: str) -> list[str]:
    """The ways to ask somebody else for a company, as it is written: 'Tarnhelm Aktiebolag' and 'Tarnhelm', 'Quill Group (AMBER QUILL)' and 'Quill' and 'AMBER QUILL', 'Tarnhelm Deutschland' and 'Tarnhelm'. A search that wants every word finds nobody with the legal form in it."""
    bare = re.sub(r"\([^)]*\)", " ", name or "")
    out = [name or ""]
    for part in [bare, *re.split(r"\s+[/|]\s+", bare), *(p for p in re.findall(r"\(([^)]+)\)", name or "") if len(key(p)) > 5)]:
        w = part.split()
        same = {key(part), at_home(part)[0]} - {""}
        good = [" ".join(w[i:j]) for i in range(min(3, len(w))) for j in range(i + 1, len(w) + 1) if key(" ".join(w[i:j])) in same]
        out += [" ".join(w), min(good, key=len).strip(" ,-") if good else ""]
    return list(dict.fromkeys(x for x in out if x))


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


GENERIC = {"bank", "banco", "deutsche", "british", "royal", "national", "nordic", "svenska", "norsk", "norges", "danske", "danish", "swiss", "polski", "polska", "bundes", "department", "ministry", "digital", "first", "global", "open", "data", "tech", "credit", "asset", "capital", "insurance", "united", "general", "union", "allianz", "city", "land", "stadt", "universitat", "university", "medical", "health", "energy", "smart", "next", "blue", "green", "red", "one", "new", "euro", "europa", "european", "international", "american", "north", "south", "west", "east", "central", "transport", "team", "house", "easy", "boost", "dynamic", "interstate", "paragon", "luzerner", "zurcher", "berner", "wiener", "berliner", "hamburger", "map", "pol", "circles", "ernst", "athena", "stadtwerke", "stadtwerk", "sparkasse", "volksbank", "raiffeisen", "raiffeisenbank", "klinikum", "universitatsklinikum", "krankenhaus", "energie", "scandinavian", "nordisk", "swedish", "german", "polish", "technische", "verkehrsbetriebe", "szpital", "urzad", "gmina", "kommune", "region", "the"}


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


def like(name: str, site: str) -> bool:
    """Does this address carry the name of the company? 'Calk AB' and calkrobotics.com, 'Trelleborg Group' and trelleborg.com. It never decides alone, it only says which of the links on a page can be theirs."""
    d, k = domain(site).split("."), key(name)
    one = re.sub(r"[^a-z0-9]", "", plain(d[-3] if len(d) > 2 and d[-2] in ("co", "com", "org", "gov", "ac") else d[-2] if len(d) > 1 else ""))
    return min(len(one), len(k)) >= 4 and (one.startswith(k) or k.startswith(one) and len(one) >= 0.4 * len(k))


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
