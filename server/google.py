"""Gmail en Agenda, alleen-lezen, via Google OAuth (zonder extra bibliotheken)."""
import base64
import json
import os
import time
import urllib.parse
from pathlib import Path

import httpx

TOKEN_FILE = Path(os.environ.get("JONAS_GOOGLE_TOKEN", "/var/lib/jonas/google_token.json"))
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/calendar.readonly"]
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"


def auth_url(client_id: str, redirect: str, state: str) -> str:
    q = {"client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": " ".join(SCOPES),
         "access_type": "offline", "prompt": "consent", "state": state}
    return AUTH + "?" + urllib.parse.urlencode(q)


async def exchange(client_id: str, client_secret: str, redirect: str, code: str) -> None:
    async with httpx.AsyncClient(timeout=20) as h:
        r = await h.post(TOKEN, data={"code": code, "client_id": client_id, "client_secret": client_secret,
                                      "redirect_uri": redirect, "grant_type": "authorization_code"})
    r.raise_for_status()
    tok = r.json()
    tok["verloopt"] = time.time() + tok.get("expires_in", 3600) - 60
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps(tok))
    os.chmod(TOKEN_FILE, 0o600)


def verbonden() -> bool:
    return TOKEN_FILE.exists() and "refresh_token" in json.loads(TOKEN_FILE.read_text())


async def _access(client_id: str, client_secret: str) -> str:
    tok = json.loads(TOKEN_FILE.read_text())
    if time.time() < tok.get("verloopt", 0):
        return tok["access_token"]
    async with httpx.AsyncClient(timeout=20) as h:
        r = await h.post(TOKEN, data={"client_id": client_id, "client_secret": client_secret,
                                      "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"})
    r.raise_for_status()
    new = r.json()
    tok["access_token"] = new["access_token"]
    tok["verloopt"] = time.time() + new.get("expires_in", 3600) - 60
    TOKEN_FILE.write_text(json.dumps(tok))
    return tok["access_token"]


async def _get(creds: tuple, url: str, params: dict | None = None) -> dict:
    if not verbonden():
        return {"fout": "Google is nog niet gekoppeld. Mo moet dat eenmalig doen via Instellingen."}
    token = await _access(*creds)
    async with httpx.AsyncClient(timeout=25) as h:
        r = await h.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
    if r.status_code != 200:
        return {"fout": f"Google gaf {r.status_code}: {r.text[:200]}"}
    return r.json()


def _body(payload: dict) -> str:
    if payload.get("mimeType", "").startswith("text/plain") and payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"] + "==").decode("utf-8", "replace")
    for part in payload.get("parts", []) or []:
        t = _body(part)
        if t:
            return t
    return ""


async def gmail_zoek(creds: tuple, query: str, n: int = 8) -> dict:
    lst = await _get(creds, "https://gmail.googleapis.com/gmail/v1/users/me/messages", {"q": query, "maxResults": n})
    if "fout" in lst:
        return lst
    out = []
    for m in lst.get("messages", []):
        d = await _get(creds, f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{m['id']}",
                       {"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
        h = {x["name"]: x["value"] for x in d.get("payload", {}).get("headers", [])}
        out.append({"id": m["id"], "van": h.get("From"), "onderwerp": h.get("Subject"), "datum": h.get("Date"), "fragment": d.get("snippet")})
    return {"berichten": out}


async def gmail_lees(creds: tuple, id: str) -> dict:
    d = await _get(creds, f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{id}", {"format": "full"})
    if "fout" in d:
        return d
    h = {x["name"]: x["value"] for x in d.get("payload", {}).get("headers", [])}
    return {"van": h.get("From"), "aan": h.get("To"), "onderwerp": h.get("Subject"), "datum": h.get("Date"),
            "tekst": _body(d.get("payload", {}))[:8000] or d.get("snippet")}


async def agenda(creds: tuple, van: str, tot: str) -> dict:
    d = await _get(creds, "https://www.googleapis.com/calendar/v3/calendars/primary/events",
                   {"timeMin": van, "timeMax": tot, "singleEvents": "true", "orderBy": "startTime", "maxResults": 40})
    if "fout" in d:
        return d
    return {"afspraken": [{"titel": e.get("summary"), "start": e.get("start"), "einde": e.get("end"), "plaats": e.get("location")}
                          for e in d.get("items", [])]}
