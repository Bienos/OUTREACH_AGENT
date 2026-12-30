"""Emails with their look. What they wrote is shown in their own fonts, sizes and colours. A reply gets the same shape as the campaign emails in lemlist: no font of its own, line breaks, and the same signature. lemlist adds the older messages below it."""
import html
import html.parser
import json
import pathlib
import re

from . import message, talks

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "replies.json").read_text())
NAME = message.CFG["sender"].split()[0]
KEEP = {"div": "", "span": "", "p": "", "br": "", "b": "", "strong": "", "i": "", "em": "", "u": "", "font": "color size face", "a": "href", "img": "src width height alt", "table": "width cellpadding cellspacing border", "tbody": "", "tr": "", "td": "width valign align"}
EMPTY, GONE = {"br", "img", "hr"}, {"script", "style", "head", "title", "iframe", "object", "svg"}
BAD_STYLE = re.compile(r"url\s*\(|expression|javascript|position|behavior|@import|[{}<>\\]", re.I)


class _Clean(html.parser.HTMLParser):
    """Keeps the look of a pasted signature and nothing that could run."""
    keep = KEEP

    def style(self, v: str) -> str:
        return ";".join(x.strip() for x in v.split(";") if x.strip() and not BAD_STYLE.search(x))

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.open, self.skip = [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag in GONE:
            self.skip += 1
        if self.skip or tag not in self.keep:
            return
        have = []
        for k, v in attrs:
            v = (v or "").strip()
            if k == "style":
                v = self.style(v)
            elif k not in self.keep[tag].split():
                continue
            elif k == "src":
                v = v.split("#", 1)[1] if "googleusercontent.com" in v and "#http" in v else v      # Gmail shows a copy and keeps the real address behind the #
            if not v or (k == "href" and not re.match(r"(https?://|mailto:|tel:)", v, re.I)) or (k == "src" and not v.lower().startswith("https://")):
                continue
            have.append(f' {k}="{html.escape(v)}"')
        if tag == "img" and not any(x.startswith(" src=") for x in have):
            return
        self.out.append(f"<{tag}{''.join(have)}>")
        if tag not in EMPTY:
            self.open.append(tag)

    def handle_endtag(self, tag):
        if tag in GONE:
            self.skip = max(0, self.skip - 1)
        elif not self.skip and tag in self.open:
            while True:
                last = self.open.pop()
                self.out.append(f"</{last}>")
                if last == tag:
                    break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(data, quote=False))


def signature(page: str) -> str:
    c = _Clean()
    c.feed(page or "")
    c.close()
    out = "".join(c.out) + "".join(f"</{t}>" for t in reversed(c.open))
    return out.strip() if re.sub(r"<(?!img)[^>]*>|\s|&nbsp;", "", out) else ""


def pictures(page: str) -> list[str]:
    """The addresses of the pictures in Pat's own signature, for the rule of the website that says which pictures may load. Only addresses that cannot change that rule."""
    found = (html.unescape(x).split("?")[0].split("#")[0] for x in re.findall(r'<img[^>]* src="([^"]+)"', page or ""))
    return sorted({x for x in found if re.fullmatch(r"https://[\w.-]+(?::\d+)?/[\w./~%@+=:-]*", x, re.A)})


LOOKS = re.compile(r"(?:color|background|background-color|font(?:-\w+)*|text-(?:align|decoration|transform)|line-height|letter-spacing|(?:margin|padding|border)(?:-\w+)*|width|max-width|vertical-align|white-space)", re.I)
PLAIN = re.compile(r"(?:rgba?\([\d\s.,%/]+\)|[\w\s#.,%'\"!]|(?<=\w)-)+", re.I)                  # no url(), no other function, no negative number
BLOCKS = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}                 # a new line begins below them, as in talks.letter


class _Theirs(_Clean):
    """An email from somebody else. Stricter than Pat's own signature: only colours, fonts and distances, no pictures, and it ends where the older messages begin."""
    keep = {**{k: v for k, v in KEEP.items() if k != "img"}, "table": "width cellpadding cellspacing border bgcolor", "tr": "bgcolor", "td": "width valign align bgcolor colspan rowspan", "th": "width valign align bgcolor colspan rowspan", "thead": "", "p": "align", "div": "align",
            **dict.fromkeys("ul ol li h1 h2 h3 h4 h5 h6 hr sup sub small s center blockquote pre code".split(), "")}

    def __init__(self, office: str = ""):
        super().__init__()
        self.office, self.line, self.good, self.over = office, "", (0, []), False

    def style(self, v: str) -> str:
        have = [x.partition(":")[::2] for x in v.split(";")]
        return ";".join(f"{k.strip().lower()}:{x.strip()}" for k, x in have if LOOKS.fullmatch(k.strip()) and PLAIN.fullmatch(x.strip()))

    def here(self): return len(self.out), list(self.open)

    def new_line(self):
        """At the end of each line: does it begin an older message? Then everything from its start on is dropped."""
        if self.over:
            return
        if talks.QUOTED.match(re.sub(r"\s+", " ", self.line).strip()):
            self.over = True
            return
        if self.line.strip():
            self.good = self.here()
        self.line = ""

    def handle_starttag(self, tag, attrs):
        if tag == "br" or tag in BLOCKS:
            self.new_line()
        if self.over:
            return
        a = dict(attrs)
        if tag == "img" and not self.skip and len(alt := (a.get("alt") or "").strip()) > 1:           # our pages load no pictures from other sites
            self.out.append(f'<span style="color:#767676;font-size:11px">[{html.escape(alt[:40], quote=False)}]</span>')
        if tag in BLOCKS and "MsoNormal" in (a.get("class") or ""):                    # Outlook keeps the look of these lines in one place on top of the email
            attrs = [(k, v) for k, v in attrs if k != "style"] + [("style", f"{self.office};{a.get('style') or ''}")]
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if self.over:
            return
        super().handle_endtag(tag)
        if tag in BLOCKS:
            self.new_line()

    def handle_data(self, data):
        if not self.over:
            super().handle_data(data)
            self.line += "" if self.skip else data

    def result(self) -> str:
        self.new_line()
        n, tags = self.good                                                            # empty lines at the end go too
        return "".join(self.out[:n]) + "".join(f"</{t}>" for t in reversed(tags))


def theirs(page: str, most: int = 60000) -> str:
    """An email as lemlist keeps it -> only what this person wrote, with the fonts, sizes and colours of the email. '' when it came without a look: then the plain text is shown."""
    if not re.search(r"<\w+[^>]*>", page or ""):
        return ""
    cut = talks.OLD.search(page)
    page = page[:cut.start()] if cut and re.sub(r"<[^>]+>|&nbsp;|\s", "", page[:cut.start()]) else page
    office = re.search(r"\.MsoNormal\b[^{}]*\{([^}]*)\}", page)
    c = _Theirs("margin:0;font-size:11pt;font-family:Calibri,sans-serif;" + (re.sub(r"\s+", " ", office[1]) if office else ""))
    c.feed(page)
    c.close()
    out = c.result().strip()
    return out if len(out) <= most else ""


GOODBYE = re.compile(r"(?:best(?: regards| wishes)?|kind regards|regards|thanks|pozdrawiam|z poważaniem)\s*,", re.I)


def under(page: str) -> str:
    """The signature that stands in a campaign email below its goodbye. '' when there is none, or when it has a field that only lemlist can fill."""
    ends = [m.end() for m in GOODBYE.finditer(page or "")]
    tail = page[ends[-1]:] if ends else ""
    start = re.match(r"(?:\s|&nbsp;|<br[^>]*>|</?p[^>]*>)*", tail)
    sign = "" if "{{" in tail or "{%" in tail else signature(tail[start.end():])
    return sign if len(re.sub(r"<[^>]*>|\s", "", sign)) >= 20 else ""


def finished(text: str, signed: bool) -> str:
    """The words as they go out. Without a signature the name stands under 'Best,'."""
    t = re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip()
    last = t.rsplit("\n", 1)[-1]
    return f"{t}\n{NAME}" if not signed and last.endswith(",") and talks.goodbye(last) else t


def email(text: str, sign: str = "") -> str:
    return message.html(finished(text, bool(sign))) + (f"<br><br>{sign}" if sign else "")


def stops(text: str) -> list[str]:
    """What has to change before it may go out."""
    out = [say for p, say in message.NEVER if say not in CFG["only_look"] and p.search(text)]
    if open_ := re.findall(r"\[[^\]\n]{1,60}\]", text):
        out.append(f"Fill in {', '.join(dict.fromkeys(open_))}")
    return (["The reply is empty"] if len(text.strip()) < 2 else []) + out


def looks(text: str, known: str) -> list[str]:
    """What Pat should read twice in a draft by the AI."""
    out = stops(text) + [say for p, say in message.NEVER if say in CFG["only_look"] and p.search(text)] + [say for p, say in message.AVOID if p.search(text) and say != "“Re:” in a new subject"]
    if numbers := [n for n in message.unknown_names(text, known) if n[0].isdigit()]:
        out.append(f"Not in the conversation: {', '.join(numbers[:5])}")
    return list(dict.fromkeys(out))
