"""The pictures in Pat's own signature, for the last look before a reply goes out. Our pages load nothing from other sites, so the server gets the picture and shows it from here.
Only a picture that stands in the saved signature can be asked for, by its number. The browser never sends an address."""
import html
import io
import ipaddress
import re
import socket
import time
import urllib.parse as up

import requests
from PIL import Image

from engine import letter

from .readers import AGENT, Web

KINDS = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))      # the first bytes decide, not what the site says. No SVG: it can carry a script
KEEP = 86400                                                                             # seconds a picture is kept
kept = {}


def links(sign: str) -> list[str]:
    return [html.unescape(x) for x in re.findall(r'<img[^>]*? src="([^"]+)"', sign)]


def kind(data: bytes) -> str:
    return next((k for start, k in KINDS if data.startswith(start)), "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else "")


def small(data: bytes, side: int, quality: int) -> bytes:
    """The same picture with as few bytes as possible: at most side points, as WebP. What was clear stays clear. One that can't be read, such as a drawing (SVG), stays as it is."""
    try:
        with Image.open(io.BytesIO(data)) as i:
            out = io.BytesIO()
            i = i.convert("RGBA" if i.mode in ("RGBA", "LA", "PA") or "transparency" in i.info else "RGB")
            i.thumbnail((side, side))
            i.save(out, "WEBP", quality=quality, method=6)
        return out.getvalue()
    except Exception:
        return data


def outside(link: str) -> bool:
    """An address on the open internet, not one inside our own network."""
    try:
        u = up.urlsplit(link)
        if u.scheme != "https" or not u.hostname or u.port not in (None, 443):
            return False
        return all(ipaddress.ip_address(x[4][0]).is_global for x in socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM))
    except (OSError, ValueError):
        return False


def fetch(link: str, web=None) -> bytes:
    """b'' when there is no picture to show"""
    web, most = web or Web(), letter.CFG["picture_kb"] * 1000
    for _ in range(4):                                                                   # each step of a redirect is checked like the first address
        if not outside(link) or not web.allowed(link):
            return b""
        with requests.get(link, headers={"User-Agent": AGENT}, timeout=10, stream=True, allow_redirects=False) as r:
            if r.is_redirect:
                link = up.urljoin(link, r.headers["Location"])
                continue
            data = b""
            for part in r.iter_content(65536) if r.status_code == 200 else ():
                data += part
                if len(data) > most:
                    return b""
            return data
    return b""


def show(sign: str, number: str, get=fetch) -> tuple[bytes, str] | None:
    """-> (the picture, its kind), or None"""
    have = links(sign)
    if not re.fullmatch(r"\d{1,2}", number) or int(number) >= len(have):
        return None
    link = have[int(number)]
    data, at = kept.get(link, (b"", 0))
    if not data or time.time() - at > KEEP:
        try:
            data = get(link)
        except requests.RequestException:
            data = b""
        if not kind(data):
            return None
        for old in [k for k in kept if k not in have]:                                   # a signature that was changed
            kept.pop(old, None)
        kept[link] = data, time.time()
    return data, kind(data)
