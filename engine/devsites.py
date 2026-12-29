"""What a company's engineers publish: npm, Maven Central, NuGet, PyPI and Docker Hub.
A package counts only when something ties it to the company's own website. The same name alone is never enough.
We keep facts about the company. Names and emails of single developers are used for the check and then dropped."""
import datetime as dt
import re

from .text import domain, key

SECOND = {"co", "com", "org", "gov", "ac", "net", "edu"}
SHARED = {"github", "gitlab", "npmjs", "gmail", "googlemail", "outlook", "hotmail", "yahoo", "icloud", "bitbucket", "readthedocs", "users", "medium", "google", "microsoft", "proton", "protonmail", "live", "me"}
OLD = [("angular", "AngularJS", r"^angular$", 2), ("vue", "Vue 2", r"^vue$", 3), ("react", "React 16 or older", r"^react$", 17), ("@angular/core", "Angular 15 or older", r"^@angular/core$", 16)]
OLD_TOOLS = {"jquery": "jQuery", "gulp": "Gulp", "grunt": "Grunt", "backbone": "Backbone", "bower": "Bower", "moment": "Moment.js", "request": "request (no longer maintained)", "node-sass": "node-sass (no longer maintained)", "tslint": "TSLint (no longer maintained)", "enzyme": "Enzyme (no longer maintained)"}
STACK = {"react": "React", "vue": "Vue", "@angular/core": "Angular", "svelte": "Svelte", "typescript": "TypeScript", "next": "Next.js", "nuxt": "Nuxt", "react-native": "React Native", "express": "Express", "@nestjs/core": "NestJS", "graphql": "GraphQL", "lit": "Lit", "@stencil/core": "Stencil", "ember-source": "Ember", "electron": "Electron", "webpack": "Webpack", "vite": "Vite"}


def core(site: str) -> str:
    """zalando.co.uk -> zalando"""
    p = domain(site).split(".")
    if len(p) < 2:
        return ""
    return p[-3] if len(p) > 2 and p[-2] in SECOND else p[-2]


def slugs(name: str, site: str) -> list[str]:
    c = core(site)
    words = re.sub(r"[^a-z0-9 ]", "", re.sub(r"\(.*?\)", "", name.lower())).split()
    out = [c, key(name), "-".join(words[:3]) if len(words) > 1 else ""]
    return list(dict.fromkeys(s for s in out if len(s) >= 3))


def belongs(urls: list[str], emails: list[str], site: str) -> str:
    """-> 'certain' (own website or own email address) or '' """
    c, own = core(site), domain(site)
    if not c or c in SHARED:
        return ""
    for e in emails:
        d = (e or "").split("@")[-1].lower()
        if d and (d == own or d.endswith("." + own) or (len(c) >= 5 and core(d) == c)):
            return "certain"
    for u in urls:
        d = domain(re.sub(r"^git\+|^git://|^ssh://git@", "https://", u or "").replace("https://https://", "https://"))
        if d and (d == own or d.endswith("." + own) or (len(c) >= 5 and core(d) == c)):
            return "certain"
    return ""


def day(s: str):
    try:
        return dt.date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def npm(found: dict, site: str, scope: str) -> dict | None:
    """found: answer of https://registry.npmjs.org/-/v1/search?text=@SCOPE
    The search also returns packages that only mention the name, so everything outside @SCOPE/ is dropped first."""
    packages, proof = [], ""
    for o in found.get("objects", []):
        p = o["package"]
        if not p["name"].startswith("@" + scope + "/"):
            continue
        links = p.get("links") or {}
        mails = [m.get("email", "") for m in p.get("maintainers") or []] + [(p.get("publisher") or {}).get("email", "")]
        proof = proof or belongs([links.get("homepage", ""), links.get("repository", ""), links.get("bugs", "")], mails, site)
        packages.append({"name": p["name"], "version": p.get("version", ""), "date": day(p.get("date") or o.get("updated")), "about": (p.get("description") or "")[:140], "downloads": (o.get("downloads") or {}).get("monthly", 0)})
    if not packages or not proof:
        return None
    packages.sort(key=lambda x: x["date"] or dt.date.min, reverse=True)
    return {"where": "npm", "count": len(packages), "last": packages[0]["date"], "packages": packages}


def lowest(spec: str) -> int | None:
    """'^16.8.0 || ^17' -> 17: the newest version the package still accepts."""
    nums = [int(n) for n in re.findall(r"(?:^|[\s^~>=|v])(\d+)(?:\.|\b)", " " + (spec or ""))]
    if not nums or re.search(r">=?\s*\d", spec) and "<" not in spec:
        return None
    return max(nums)


def technologies(manifests: list[dict]) -> tuple[list[str], list[str]]:
    """package.json files -> (what they use, what is old)"""
    use, old = [], []
    for m in manifests:
        deps = {**(m.get("devDependencies") or {}), **(m.get("peerDependencies") or {}), **(m.get("dependencies") or {})}
        for k, v in STACK.items():
            if k in deps:
                use.append(v)
        for k, label, _, below in OLD:
            v = lowest(str(deps.get(k, "")))
            if v is not None and v < below:
                old.append(label)
        for k, label in OLD_TOOLS.items():
            if k in deps:
                old.append(label)
    return list(dict.fromkeys(use)), list(dict.fromkeys(old))


def verdict(parts: list[dict], old: list[str], new_names: list[str], today) -> tuple[str, str]:
    """-> (what it tells us, one sentence). This is a second reason or a detail for the message, never a reason alone."""
    last = max([p["last"] for p in parts if p.get("last")], default=None)
    age = (today - last).days if last else None
    if new_names and age is not None and age <= 90:
        return "Building something new", f"New packages in the last 90 days: {', '.join(new_names[:3])}."
    if old and age is not None and age <= 365:
        return "Uses old technology", f"Packages from the last year still use {', '.join(old[:3])}."
    if age is not None and age > 730 and sum(p["count"] for p in parts) >= 5:      # one old test package says nothing
        return "Went quiet", f"Nothing new since {last:%B %Y}."
    if age is not None and age <= 90:
        return "Active", f"Last package on {last:%-d %B %Y}."
    return "Some activity", f"Last package in {last:%B %Y}." if last else "Packages exist, no date shown."
