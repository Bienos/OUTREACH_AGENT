"""Brings the rows of the tab New finds into the signal engine. It runs where the sheet can be read: in the Claude session that does the hourly search.
python3 tools/send_finds.py rows.json     rows.json: the answer of the Google Sheets tool for the tab New finds, or a plain list of rows with the header first
FINDS_URL is the address of the website, FINDS_TOKEN or the file data/finds_token holds the token. All rows can be sent each time: what is known is not saved twice."""
import json
import os
import pathlib
import re
import sys

import requests

COLUMNS = {"company": "Company", "country": "Country", "signal": "Signal", "happened": "What happened", "words": "Exact words", "link": "Link", "published": "Published", "fits": "Fits"}
MORE = ["Why they may buy now", "Second signal and link", "Person", "Job title", "Deadline", "Note"]
BATCH = 50


def rows_of(text: str) -> list[list[str]]:
    """The answer can be the plain values, or the whole tab with its cells (get_spreadsheet with includeGridData), which is long enough to be kept as a file."""
    data = json.JSONDecoder().raw_decode(text, min(i for i in (text.find("{"), text.find("[")) if i >= 0))[0]
    data = data.get("content", data) if isinstance(data, dict) else data
    if isinstance(data, dict) and "sheets" in data:
        cells = data["sheets"][0]["data"][0].get("rowData", [])
        return [[c.get("formattedValue", "") for c in r.get("values", [])] for r in cells]
    return data["values"] if isinstance(data, dict) else data


def finds(rows: list[list[str]]) -> list[dict]:
    """By the names in the header, so a moved column does no harm."""
    head = [str(h).strip() for h in rows[0]]
    gone = [c for c in [*COLUMNS.values(), "Slot"] if c not in head]
    if gone:
        raise SystemExit("The tab New finds has no column " + ", ".join(gone))
    out = []
    for r in rows[1:]:
        cell = dict(zip(head, [str(x).strip() for x in r]))
        if cell.get("Company"):
            topic = re.search(r"signal (\d)", cell.get("Slot", ""))
            out.append({**{k: cell.get(c, "") for k, c in COLUMNS.items()}, "topic": topic[1] if topic else "", "more": " | ".join(f"{c}: {cell[c]}" for c in MORE if cell.get(c))})
    return out


if __name__ == "__main__":
    file = pathlib.Path(__file__).parent.parent / "data" / "finds_token"
    url, token = os.environ.get("FINDS_URL", "https://signal-engine-site-xcef.onrender.com"), os.environ.get("FINDS_TOKEN") or (file.read_text().strip() if file.exists() else "")
    if not token:
        raise SystemExit("No token: FINDS_TOKEN or data/finds_token")
    todo, total = finds(rows_of(pathlib.Path(sys.argv[1]).read_text())), {"new": 0, "known": 0, "refused": 0, "why": []}
    for i in range(0, len(todo), BATCH):
        r = requests.post(url.rstrip("/") + "/finds", json=todo[i:i + BATCH], headers={"x-finds-token": token}, timeout=120)      # the free website sleeps, the first answer takes a minute
        if r.status_code != 200:
            raise SystemExit(f"The website answered {r.status_code}: {r.text[:200]}")
        for k, v in r.json().items():
            total[k] += v
    print(json.dumps(total, ensure_ascii=False))
