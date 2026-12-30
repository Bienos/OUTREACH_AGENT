"""A reply as an email. It gets the same shape as the campaign emails in lemlist: no font of its own, line breaks, and the same signature. lemlist adds the older messages below it."""
import html
import html.parser
import json
import pathlib
import re

from . import message, talks

CFG = json.loads((pathlib.Path(__file__).parent.parent / "config" / "replies.json").read_text())
NAME = message.CFG["sender"].split()[0]
KEEP = {"div": "", "span": "", "p": "", "br": "", "b": "", "strong": "", "i": "", "em": "", "u": "", "font": "color size face", "a": "href", "img": "src width height alt", "table": "width cellpadding cellspacing border", "tbody": "", "tr": "", "td": "width valign align"}
EMPTY, GONE = {"br", "img"}, {"script", "style", "head", "title", "iframe", "object", "svg"}
BAD_STYLE = re.compile(r"url\s*\(|expression|javascript|position|behavior|@import|[{}<>]", re.I)


class _Clean(html.parser.HTMLParser):
    """Keeps the look of a pasted signature and nothing that could run."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.open, self.skip = [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag in GONE:
            self.skip += 1
        if self.skip or tag not in KEEP:
            return
        have = []
        for k, v in attrs:
            v = (v or "").strip()
            if k == "style":
                v = ";".join(x.strip() for x in v.split(";") if x.strip() and not BAD_STYLE.search(x))
            elif k not in KEEP[tag].split():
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
