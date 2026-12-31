"""Lists the texts of the website that have no Polish yet: python3 tools/polish.py. With a word behind it, only the files with that word in their path.
It reads the texts out of the code, so it also names a few that nobody ever sees. What is missing stays English on the page, nothing breaks. New words go into config/polish/. Needs Node."""
import ast
import itertools
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
HOLE = "\0"                                                                    # the place of a value inside a text
QUIET = re.compile(r"(?:\b(?:class|style|href|id|name|type|action|method|role|rel|target|for|form|autocomplete|do|key|d|viewBox|accept|enctype|lang|hash|box|to|src|value|state|tone|Content-Type|cache|behavior|credentials)['\"]?: ?|\$\(|querySelector(?:All)?\(|closest\(|matches\(|addEventListener\(|getElementById\(|createElement\(|classList\.\w+\(|className ?\+?= ?|dataset\.\w+ ?=== ?|[!=]== ?|setAttribute\(|\.get\(|getItem\(|setItem\(|includes\(|fetch\(|\bel\(|\bto\(|case |mode: |import\(|split\(|join\(|replace\(|\[)$")


def script(t: str, i: int = 0, end: str = "") -> tuple[list, int]:
    """The texts in a piece of JavaScript -> [(is it one that shows, [every form of it])], and where the piece ends"""
    out, depth, last = [], 0, ""
    while i < len(t):
        c = t[i]
        if t.startswith("//", i) and (i == 0 or t[i - 1] in " \n;"):
            i = t.find("\n", i) if "\n" in t[i:] else len(t)
        elif t.startswith("/*", i):
            i = t.index("*/", i) + 2
        elif c == "/" and (last in "(,=:[!&|?{};\n" or not last):              # a pattern, no division
            i += 1
            inside = False
            while t[i] != "/" or inside:
                inside = t[i] == "[" or (inside and t[i] != "]")
                i += 2 if t[i] == "\\" else 1
            i, last = i + 1, "/"
        elif c in "'\"`":
            shows, start, parts, i = not QUIET.search(t[max(0, i - 40):i]), i, [""], i + 1
            while t[i] != c:
                if t[i] == "\\":
                    parts[-1] += {"n": " "}.get(t[i + 1], t[i + 1]); i += 2
                elif c == "`" and t.startswith("${", i):
                    inner, e = script(t, i + 2, "}")
                    choice = [f for ok, forms in inner if ok for f in forms] if re.search(r"\?|\|\|", t[i + 2:e]) else []
                    if ".map(" in t[i:e] or ".filter(" in t[i:e]:
                        out += inner; choice = []
                    parts += [sorted({*choice, *([""] if re.search(r": ''|&& ", t[i:e]) else []), *([HOLE] if not choice or re.search(r"\w\)? \|\| |: [a-zA-Z]", t[i:e]) else [])}), ""]
                    i = e + 1
                else:
                    parts[-1] += t[i]; i += 1
            i, last = i + 1, "'"
            out.append((shows, ["".join(x) for x in itertools.islice(itertools.product(*[[p] if isinstance(p, str) else p for p in parts]), 40)]))
        else:
            if c == end and not depth:
                return out, i
            depth += (c in "({[") - (c in ")}]")
            last = c if not c.isspace() else last
            i += 1
    return out, i


def markup(t: str) -> list[str]:
    """The texts between the tags, and those that a mouse or a screen reader shows. Works for the templates of the company pages too."""
    t = re.sub(r"<(script|style|svg)\b.*?</\1>|<!--.*?-->|\{#.*?#\}", "<b>", t, flags=re.S)
    inside = [a or b for a, b in re.findall(r"\"([^\"{}<>]*)\"|'([^'{}<>]*)'", " ".join(re.findall(r"\{[{%].*?[%}]\}", t, re.S)))]
    said = re.findall(r"(?:title|aria-label|placeholder|alt|data-say|data-wait|data-more)=\"([^\"]+)\"", t)
    t = re.sub(r"\{\{.*?\}\}", HOLE, re.sub(r"\{%.*?%\}", "\1", t, flags=re.S), flags=re.S)
    said = [re.sub(r"\{\{.*?\}\}", HOLE, re.sub(r"\{%.*?%\}", "\1", s)) for s in said]
    return [p for s in [*re.findall(r">([^<>]+)(?=<)", t), *said] for p in s.split("\1")] + [s for s in inside if " " in s or s[:1].isupper()]


def python(t: str) -> list[str]:
    tree, skip, out = ast.parse(t), set(), []

    def forms(n) -> list[str]:
        if isinstance(n, ast.Constant):
            return [str(n.value)]
        if isinstance(n, ast.JoinedStr):
            return ["".join(x) for x in itertools.islice(itertools.product(*(forms(v) for v in n.values)), 40)]
        if isinstance(n, ast.FormattedValue):
            return forms(n.value)
        if isinstance(n, ast.IfExp):
            return forms(n.body) + forms(n.orelse)
        return [HOLE]
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and n.body and isinstance(n.body[0], ast.Expr):
            skip.add(id(n.body[0].value))
        if isinstance(n, ast.JoinedStr) and id(n) not in skip:
            skip.update(id(x) for x in ast.walk(n) if x is not n)
            out += forms(n)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "print":
            skip.update(id(x) for x in ast.walk(n))                            # the log
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip and (" " in n.value or n.value[:1].isupper()):
            out.append(n.value)
    return [s for s in out if not re.search(r"\b(select|update|insert|delete|create|with) .*\b(from|set|into|table|index|as)\b", s, re.S)]


def texts() -> dict[str, list[str]]:
    """file -> its texts, in the order of the page"""
    out = {}
    for f in [*sorted((ROOT / "dashboard").glob("*.html")), ROOT / "dashboard/assets/live.js", *sorted((ROOT / "web/templates").glob("*.html")), *sorted((ROOT / "engine").glob("*.py")), *sorted((ROOT / "agents").glob("*.py")), ROOT / "serve.py", ROOT / "web/app.py"]:
        t = f.read_text()
        if f.suffix == ".py":
            got = python(t)
        else:
            code = [t] if f.suffix == ".js" else re.findall(r"<script>(.*?)</script>", t, re.S)
            got = [s for c in code for ok, forms in script(c)[0] if ok for s in forms if " " in s or s[:1].isupper()] + ([] if f.suffix == ".js" else markup(t))
        clean = [re.sub(r"\s+", " ", s).strip() for s in got]
        out[str(f.relative_to(ROOT))] = list(dict.fromkeys(s for s in clean if re.search(r"[A-Za-z]{2}", s) and not re.search(r"<\w|https?://|^[a-z]+[-_/]\S*$|[;{}]\S|^/|\w=\w", s)))
    return out


def missing(rows: list[str]) -> list[str]:
    """Those that the page would show in English. A hole is tried as a number and as a word."""
    ask = [[s.replace(HOLE, v) for v in ("7", "Xyzzy")] for s in rows]
    code = "const {make} = require(process.argv[1]), i = JSON.parse(require('fs').readFileSync(0)), say = make(i.words); console.log(JSON.stringify(i.ask.map(l => l.some(s => say(s) != null))))"
    from engine import polish
    r = subprocess.run(["node", "-e", code, str(ROOT / "dashboard/assets/polish.js")], input=json.dumps({"words": polish.WORDS, "ask": ask}), capture_output=True, text=True, check=True)
    return [s for s, ok in zip(rows, json.loads(r.stdout)) if not ok]


if __name__ == "__main__":
    for name, rows in texts().items():
        if any(w in name for w in sys.argv[1:] or [""]) and (rows := missing(rows)):
            print(f"\n{name}: {len(rows)}")
            print("\n".join("  " + s.replace(HOLE, "{}") for s in rows))
