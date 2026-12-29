"""Agent helper: writes one lead with one note into Pipedrive for a meeting where Pat pressed 'Log in Pipedrive'. Off until "on" is true in config/pipedrive.json.
It never changes or deletes what is there. Two companies with the same name: it stops and Pat chooses by hand."""
import json
import os

import requests

from engine import talks

from . import store

CFG = json.loads((store.ROOT / "config" / "pipedrive.json").read_text())
BASE = "https://api.pipedrive.com/"


class Pipedrive:
    def __init__(self, token: str):
        self.s = requests.Session()
        self.s.headers["x-api-token"] = token

    def _ask(self, how: str, path: str, **k):
        r = self.s.request(how, BASE + path, timeout=60, allow_redirects=False, **k)
        if r.status_code not in (200, 201):
            raise ValueError(f"Pipedrive answered {r.status_code}")
        return r.json()["data"]

    def find(self, what: str, term: str, field: str) -> list[dict]:
        return [x["item"] for x in self._ask("GET", f"api/v2/{what}/search", params={"term": term, "fields": field, "exact_match": "true"})["items"]]

    def new(self, path: str, body: dict) -> dict:
        return self._ask("POST", path, json=body)


def note(db, m) -> str:
    """Plain text with the link to the signal. Also what Pat copies by hand while this is off."""
    line = db.execute("select line from outreach where account_id = ?", (m["account_id"],)).fetchone()
    line = json.loads(line[0]) if line else {}
    said = [f"{r['at'][:10]}: {talks.own_words(r['text'] or r['preview'])[:500]}" for r in db.execute("select at, text, preview from replies where account_id = ? order by at", (m["account_id"],))]
    return "\n".join(x for x in [f"Meeting on {m['day']} {m['clock']}".strip() + f", {m['state']}", f"With: {m['name']}" if m["name"] else "", f"Signal: {line.get('happened', '')} ({line.get('date') or 'no date'}) {line.get('link', '')}" if line else "",
                                 "What they wrote:\n" + "\n".join(said) if said else "", f"Notes: {m['notes']}" if m["notes"] else ""] if x)


def run(db, api=None, env=os.environ) -> dict:
    token = env.get("PIPEDRIVE_API_TOKEN", "").strip()
    if not CFG["on"] or not (api or token):
        return {"pipedrive log": "off"}
    api, n = api or Pipedrive(token), {"logged": 0, "failed": 0}
    for m in db.execute("select m.*, a.name as company from meetings m join accounts a on a.id = m.account_id where m.crm = 'asked' order by m.id").fetchall():
        with db:                                                                       # a run that dies leaves 'writing', and that is never tried again by itself
            db.execute("update meetings set crm = 'writing' where id = ?", (m["id"],))
        try:
            orgs = api.find("organizations", m["company"], "name")
            if len(orgs) > 1:
                raise ValueError(f"{len(orgs)} companies have this name in Pipedrive")
            mail = db.execute("select email from people where id = ?", (m["person"],)).fetchone()
            mail = mail[0] if mail else ""
            found = api.find("persons", mail, "email") if mail else []
            if len(found) > 1:
                raise ValueError(f"{len(found)} people have this email in Pipedrive")
            org = orgs[0]["id"] if orgs else api.new("api/v2/organizations", {"name": m["company"]})["id"]
            person = found[0]["id"] if found else api.new("api/v2/persons", {"name": m["name"], "org_id": org, **({"emails": [{"value": mail, "primary": True, "label": "work"}]} if mail else {})})["id"] if m["name"] else None
            lead = api.new("api/v1/leads", {"title": f"{m['company']}: meeting {m['day']}", "organization_id": org, **({"person_id": person} if person else {})})["id"]
            api.new("api/v1/notes", {"content": note(db, m).replace("&", "&amp;").replace("<", "&lt;").replace("\n", "<br>"), "lead_id": lead})
            state, why = "logged", ""
        except (ValueError, KeyError, TypeError, requests.RequestException) as e:
            state, why = "failed", str(e)[:200] if isinstance(e, ValueError) else type(e).__name__
        n["logged" if state == "logged" else "failed"] += 1
        with db:
            db.execute("update meetings set crm = ? where id = ?", (state if not why else f"failed: {why}. Look in Pipedrive what is there", m["id"]))
    return n
