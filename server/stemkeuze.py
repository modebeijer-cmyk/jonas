"""Stemkeuze: Jonas zoekt zelf een Nederlandse ElevenLabs-stem, voegt hem toe en zet hem aan.

Alleen de stem-instellingen (ELEVENLABS_VOICE_ID en het stemmodel) kunnen hiermee veranderen, geen sleutels."""
import os
from pathlib import Path

import httpx

SECRETS_FILE = Path(os.environ.get("JONAS_SECRETS_FILE", "/var/lib/jonas/secrets.env"))
LEGACY = Path(os.environ.get("JONAS_SECRETS", "/etc/jonas/secrets.env"))
MODELLEN = {"eleven_multilingual_v2", "eleven_turbo_v2_5", "eleven_flash_v2_5", "eleven_v3"}
TOEGESTAAN = {"ELEVENLABS_VOICE_ID", "ELEVENLABS_MODEL"}


def _lees() -> dict:
    out = {}
    for f in (LEGACY, SECRETS_FILE):
        if f.exists():
            for line in f.read_text().splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
    return out


def _zet(k: str, v: str) -> None:
    if k not in TOEGESTAAN:
        raise RuntimeError("deze instelling mag ik niet wijzigen")
    cur = {}
    if SECRETS_FILE.exists():
        for line in SECRETS_FILE.read_text().splitlines():
            if "=" in line:
                a, b = line.split("=", 1)
                cur[a.strip()] = b.strip()
    cur[k] = v
    SECRETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SECRETS_FILE.write_text("".join(f"{a}={b}\n" for a, b in cur.items()))
    os.chmod(SECRETS_FILE, 0o600)


async def _api(methode: str, pad: str, **kw):
    key = _lees().get("ELEVENLABS_API_KEY")
    if not key:
        raise RuntimeError("er is geen ElevenLabs-sleutel ingesteld")
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.request(methode, "https://api.elevenlabs.io" + pad, headers={"xi-api-key": key}, **kw)
    if r.status_code in (401, 403):
        raise RuntimeError("de ElevenLabs-sleutel mag dit niet: zet bij de sleutel de rechten 'Voices' (lezen en schrijven) aan op elevenlabs.io. " + r.text[:160])
    if r.status_code >= 400:
        raise RuntimeError(f"ElevenLabs gaf fout {r.status_code}: {r.text[:200]}")
    return r.json()


async def huidig() -> dict:
    s = _lees()
    return {"stem_id": s.get("ELEVENLABS_VOICE_ID"), "model": s.get("ELEVENLABS_MODEL", "eleven_multilingual_v2")}


async def zoeken(zoek: str = "", geslacht: str = "male", n: int = 8) -> dict:
    """Zoekt in de stemmenbibliotheek naar stemmen die ontworpen zijn voor Nederlands."""
    params = {"language": "nl", "page_size": min(int(n), 20), "sort": "usage_character_count_1y"}
    if geslacht in ("male", "female"):
        params["gender"] = geslacht
    if zoek:
        params["search"] = zoek
    d = await _api("GET", "/v1/shared-voices", params=params)
    stemmen = []
    for v in d.get("voices", []):
        stemmen.append({"naam": v.get("name"), "voice_id": v.get("voice_id"), "public_owner_id": v.get("public_owner_id"),
                        "taal": v.get("language"), "accent": v.get("accent"), "leeftijd": v.get("age"), "geslacht": v.get("gender"),
                        "gebruik": v.get("use_case"), "beschrijving": (v.get("description") or "")[:140], "voorbeeld": v.get("preview_url")})
    return {"stemmen": stemmen or "niets gevonden"}


async def eigen() -> dict:
    d = await _api("GET", "/v1/voices")
    return {"stemmen": [{"naam": v.get("name"), "voice_id": v.get("voice_id"), "categorie": v.get("category"),
                         "labels": v.get("labels")} for v in d.get("voices", [])][:40]}


async def toevoegen(public_owner_id: str, voice_id: str, naam: str) -> dict:
    d = await _api("POST", f"/v1/voices/add/{public_owner_id}/{voice_id}", json={"new_name": naam or "Jonas NL"})
    return {"toegevoegd": d.get("voice_id", voice_id)}


async def kiezen(voice_id: str, model: str = "") -> dict:
    """Zet de stem aan. De volgende zin klinkt al met de nieuwe stem."""
    if not voice_id or not voice_id.isalnum():
        raise RuntimeError("ongeldig stem-id")
    if model and model not in MODELLEN:
        raise RuntimeError("onbekend stemmodel; kies uit " + ", ".join(sorted(MODELLEN)))
    await _api("GET", f"/v1/voices/{voice_id}")   # moet in de eigen bibliotheek staan, anders voeg hem eerst toe
    vorige = _lees().get("ELEVENLABS_VOICE_ID")
    _zet("ELEVENLABS_VOICE_ID", voice_id)
    if model:
        _zet("ELEVENLABS_MODEL", model)
    return {"stem_id": voice_id, "vorige_stem_id": vorige, "model": model or "ongewijzigd",
            "terug": "zeg het als je de vorige stem terug wilt; dan kies ik het vorige id"}
