"""Jonas-server. Draait achter `tailscale serve`, dus alleen bereikbaar op het besloten netwerk."""
import time
import hmac
import json
import os
import secrets as pysecrets
import subprocess
from pathlib import Path

import anthropic
import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

import asyncio
import brain
import jarvis
import google
import taken
import werk
import memory
import store
from hub import BridgeOffline, Hub

# Schrijfbaar pad (de service mag /etc niet beschrijven); het oude /etc-pad wordt alleen nog gelezen.
SECRETS_FILE = Path(os.environ.get("JONAS_SECRETS_FILE", "/var/lib/jonas/secrets.env"))
LEGACY_SECRETS = Path(os.environ.get("JONAS_SECRETS", "/etc/jonas/secrets.env"))
TOKEN_FILE = Path(os.environ.get("JONAS_TOKEN_FILE", "/var/lib/jonas/bridge_token"))
ALLOWED = os.environ.get("JONAS_ALLOWED_LOGIN", "")
DEV = os.environ.get("JONAS_DEV") == "1"
KEYS = ["ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GITHUB_TOKEN", "HA_URL", "HA_TOKEN", "THUIS_PLAATS"]
STATIC = Path(__file__).parent / "static"

app = FastAPI(title="Jonas")
class GeenCacheStatic(StaticFiles):
    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        r.headers["Cache-Control"] = "no-store, max-age=0"
        return r


app.mount("/static", GeenCacheStatic(directory=str(Path(__file__).parent / "static")), name="static")
hub = Hub()
SPRAAK_HINT = ("\n\n(Dit wordt hardop uitgesproken. Antwoord in gesproken Nederlands: één of twee korte zinnen, geen opsommingen, "
               "geen kopjes, geen opmaak, geen webadressen. Noem eerst het belangrijkste. Is er meer te vertellen, zet het dan in een "
               "rapport en spreek de kern uit. Duurt het werk even, zeg dan eerst één korte zin en ga daarna aan de slag.)")
histories: dict[str, list] = {}


# ---------- geheimen en toegang ----------
def read_secrets() -> dict:
    out = {}
    for f in (LEGACY_SECRETS, SECRETS_FILE):
        if f.exists():
            for line in f.read_text().splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
    return out


def write_secrets(new: dict) -> None:
    cur = {}
    if SECRETS_FILE.exists():
        for line in SECRETS_FILE.read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                cur[k.strip()] = v.strip()
    cur.update({k: v for k, v in new.items() if k in KEYS and v})
    SECRETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SECRETS_FILE.write_text("".join(f"{k}={v}\n" for k, v in cur.items()))
    os.chmod(SECRETS_FILE, 0o600)


def bridge_token() -> str:
    if not TOKEN_FILE.exists():
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(pysecrets.token_urlsafe(32))
        os.chmod(TOKEN_FILE, 0o600)
    return TOKEN_FILE.read_text().strip()


def user_ok(headers) -> bool:
    if DEV:
        return True
    login = headers.get("tailscale-user-login", "")
    return bool(ALLOWED) and hmac.compare_digest(login.lower(), ALLOWED.lower())


def need_user(request: Request):
    if not user_ok(request.headers):
        raise HTTPException(403, "Geen toegang")


_CLIENTS: dict = {}


def _anthropic_voor(key: str):
    """Eén gedeelde verbinding per sleutel; een nieuwe per aanroep liet sockets open staan."""
    if key not in _CLIENTS:
        _CLIENTS.clear()
        _CLIENTS[key] = anthropic.AsyncAnthropic(api_key=key)
    return _CLIENTS[key]


def client():
    key = read_secrets().get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise HTTPException(409, "Er is nog geen Anthropic-sleutel ingesteld (zie Instellingen).")
    return _anthropic_voor(key)


@app.on_event("startup")
async def _opstarten():
    asyncio.create_task(jarvis.lus())               # herinneringen en timers
    asyncio.create_task(jarvis.wensen_bewaken())    # gebouwd door Claude? dan meldt Jonas het
    try:                                            # wensen die nu opgelost zijn sluiten zichzelf
        store.wens_sluit(("weer",), "Weergereedschap bestaat nu (Open-Meteo).")
        store.wens_sluit(("inloggen voor jonas",), "Mo heeft de knop gevonden.")
        store.wens_sluit(("microfoon uitzetten", "stop met luisteren", "stopluister"), "Gebouwd: zeg 'stop met luisteren' of tik op de microfoon.")
        store.wens_sluit(("automatisch doorsturen", "niet kan automatisch"), "Gebouwd: met jouw ja gaat de wens als issue naar Claude.")
        import browser
        if browser.geinstalleerd():
            store.wens_sluit(("browser installeren", "google/chrome"), "De browser is geïnstalleerd en Mo is ingelogd.")
    except Exception as e:  # noqa: BLE001
        store.log("wens_sluit_fout", str(e)[:200])
    taken.configureer(client, hub, google_creds)   # taken krijgen dezelfde toegang als een gewoon gesprek
    u = uitrol_staat()                             # heeft de uitrol een kapotte versie teruggedraaid? dan meldt Jonas dat
    if u.get("status") in ("teruggedraaid", "stuk", "mislukt-merge"):
        gemeld = [r for r in store.recent(200) if r["soort"] == "uitrol" and u.get("tijd", "") in (r["detail"] or "")]
        if not gemeld:
            store.log("uitrol", json.dumps(u))
            tekst = {"teruggedraaid": f"Mijn nieuwe versie startte niet goed op, dus de vorige staat weer live ({u.get('versie', '')[:8]}).",
                     "stuk": "Mijn uitrol is misgegaan en ook de vorige versie start niet goed op; hier is handwerk nodig.",
                     "mislukt-merge": "Ik kon mijn nieuwe versie niet ophalen op de server; er staan nog losse wijzigingen."}[u["status"]]
            store.meld(tekst, "uitrol")
    try:
        werk.opruimen()
    except Exception:  # noqa: BLE001
        pass


# ---------- pagina's en API ----------
@app.get("/")
async def index(request: Request):
    need_user(request)
    # Altijd de nieuwste pagina: Safari bewaart anders oude versies, en dan zie je nieuwe functies niet.
    html = (STATIC / "index.html").read_text(encoding="utf-8").replace("__VERSIE__", versie())
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-store, max-age=0"})


def versie() -> str:
    try:
        return subprocess.run(["git", "-C", str(Path(__file__).parent), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=3).stdout.strip() or "onbekend"
    except Exception:
        return "onbekend"


@app.get("/api/leeft")
async def leeft():
    """Levenscheck voor de uitrol: antwoordt deze, dan is de nieuwe versie goed opgestart."""
    return {"ok": True, "versie": versie()}


_bezig = {"beurten": 0, "laatst": 0.0}


@app.get("/api/bezig")
async def bezig():
    """Loopt er nu een gesprek? De uitrol wacht hierop, anders valt een antwoord halverwege weg."""
    kort_geleden = time.time() - _bezig["laatst"] < 20
    return {"bezig": _bezig["beurten"] > 0 or kort_geleden, "beurten": _bezig["beurten"]}


# ElevenLabs staat maar een paar verzoeken tegelijk toe (bij Mo drie), en dat geldt voor de stem én
# voor de spraakherkenning samen. Vroegen we er meer tegelijk, dan kwam er 429 terug en viel er
# midden in een antwoord een zin weg, of kwam een uiting leeg terug. Daarom één gedeelde wachtrij.
_STEM_SLOT = asyncio.Semaphore(2)

UITROL = Path(os.environ.get("JONAS_UITROL", "/var/lib/jonas/uitrol.json"))
WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "jonas-wens.yml"


def uitrol_staat() -> dict:
    try:
        return json.loads(UITROL.read_text())
    except Exception:  # noqa: BLE001
        return {}


@app.get("/api/health")
async def health(request: Request):
    need_user(request)
    sec = read_secrets()
    info = {"bridge_online": hub.online, "anthropic_sleutel": bool(sec.get("ANTHROPIC_API_KEY")),
            "elevenlabs_sleutel": bool(sec.get("ELEVENLABS_API_KEY")), "model": brain.MODEL,
            "verbruik_maand": store.month_usage(), "google_gekoppeld": google.verbonden(),
            "geheugen_gesprekken": memory.aantal(), "versie": versie(),
            "stem": (sec.get("ELEVENLABS_VOICE_ID") or "") + (sec.get("ELEVENLABS_MODEL") or ""),
            "uitrol": uitrol_staat(), "kosten": store.kosten()}
    if info["anthropic_sleutel"]:
        try:
            await _anthropic_voor(sec["ANTHROPIC_API_KEY"]).models.retrieve(brain.MODEL)
            info["model_bestaat"] = True
        except Exception as e:  # noqa: BLE001
            info["model_bestaat"] = False
            info["model_fout"] = str(e)[:200]
    return info


@app.get("/api/status")
async def status(request: Request):
    need_user(request)
    if not hub.online:
        return JSONResponse({"bridge_online": False, "fout": "De Mac is niet bereikbaar."})
    try:
        return {"bridge_online": True, "overzicht": await hub.call("overview")}
    except BridgeOffline as e:
        return JSONResponse({"bridge_online": False, "fout": str(e)})


@app.get("/api/log")
async def log(request: Request):
    need_user(request)
    return store.recent(80)


@app.get("/api/browser/beeld")
async def browser_beeld(request: Request):
    need_user(request)
    import browser
    try:
        return Response(await browser.beeld_jpeg(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except Exception as e:  # noqa: BLE001
        store.log("browser_fout", f"beeld: {type(e).__name__}: {str(e)[:300]}")
        raise HTTPException(503, f"{type(e).__name__}: {str(e)[:200]}")


@app.post("/api/browser/mo")
async def browser_mo(request: Request):
    """Mo bedient de browser van Jonas (inloggen): klik, typen, toets, adres."""
    need_user(request)
    import browser
    b = await request.json()
    info = ""
    try:
        if b.get("soort") == "klik":
            info = await browser.mo_klik(b["x"], b["y"])
        elif b.get("soort") == "typ":
            info = await browser.mo_typ(str(b.get("tekst", ""))[:300], bool(b.get("enter")))
        elif b.get("soort") == "vul":
            info = await browser.mo_vul(str(b.get("gebruiker", ""))[:200], str(b.get("wachtwoord", ""))[:200], bool(b.get("enter", True)))
        elif b.get("soort") == "toets":
            await browser.mo_toets(str(b.get("toets", ""))[:30])
        elif b.get("soort") == "ga":
            await browser.mo_ga_naar(str(b.get("url", ""))[:500])
        else:
            raise HTTPException(400, "onbekend")
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        store.log("browser_fout", f"{b.get('soort')}: {type(e).__name__}: {str(e)[:300]}")
        raise HTTPException(503, f"{type(e).__name__}: {str(e)[:200]}")
    return {"ok": True, "info": info}


async def _todo_items() -> list:
    import browser
    import stemkeuze
    import zelf
    sec = read_secrets()

    async def eleven():
        if not sec.get("ELEVENLABS_API_KEY"):
            return "open", "er is nog geen ElevenLabs-sleutel ingevuld"
        try:
            await asyncio.wait_for(stemkeuze.eigen(), 10)
            return "klaar", "de sleutel mag stemmen lezen"
        except Exception as e:  # noqa: BLE001
            return "open", str(e)[:150]

    async def github():
        try:
            t = await asyncio.wait_for(asyncio.to_thread(zelf.token_diagnose), 10)
            if t == "token is geldig" and not await asyncio.wait_for(asyncio.to_thread(zelf.issues_recht), 10):
                t = "code mag hij wel, issues niet: zet Issues ook op Read and write"
        except Exception as e:  # noqa: BLE001
            t = f"controle mislukte ({type(e).__name__})"
        return ("klaar" if t == "token is geldig" else "open"), t

    (el_s, el_d), (gh_s, gh_d), (ha_s, ha_d) = await asyncio.gather(eleven(), github(), jarvis.ha_check())
    geinstalleerd = Path("/usr/local/bin/jonas-update")
    bron = Path(__file__).resolve().parent.parent / "deploy" / "update.sh"
    try:
        gelijk = geinstalleerd.read_bytes() == bron.read_bytes()
    except Exception:  # noqa: BLE001
        gelijk = False
    uitrol_klaar = gelijk
    hu = jarvis.ha_url()
    return [
        {"nr": 1, "titel": "Woonplaats voor het weer",
         "wat": "Vul je woonplaats in, anders gebruikt Jonas Hoofddorp.",
         "staat": "klaar" if sec.get("THUIS_PLAATS") else "open",
         "detail": sec.get("THUIS_PLAATS") or "nog leeg", "doel": "#k7", "knop": "Ga naar het veld"},
        {"nr": 2, "titel": "ElevenLabs: recht Voices",
         "wat": "Open de sleutel, zet Voices op 'Read and write' en Text to Speech aan, en sla op.",
         "staat": el_s, "detail": el_d,
         "url": "https://elevenlabs.io/app/settings/api-keys", "knop": "Open ElevenLabs-sleutels"},
        {"nr": 3, "titel": "GitHub-token",
         "wat": "Open het token, kies deze repository en zet Contents én Issues op 'Read and write'.",
         "staat": gh_s, "detail": gh_d,
         "url": "https://github.com/settings/personal-access-tokens", "knop": "Open GitHub-tokens"},
        {"nr": 4, "titel": "Home Assistant voor de lampen",
         "wat": ("Maak in je profiel onderaan een long-lived token en vul dat hier in."
                 if hu else "Nog niet nodig als je geen Home Assistant hebt. Anders: installeer het thuis, zet Tailscale erop, en vul adres en token in."),
         "staat": ha_s, "detail": ha_d,
         "url": (hu + "/profile/security") if hu else "https://www.home-assistant.io/installation/",
         "knop": "Open Home Assistant" if hu else "Lees hoe je het installeert", "ook_doel": "#k8"},
        {"nr": 5, "titel": "Uitrol met terugdraaien",
         "wat": "Draai dit als root op de server. Daarna houdt de uitrol zichzelf bij.",
         "staat": "klaar" if uitrol_klaar else "open",
         "detail": "staat geïnstalleerd en is bij" if uitrol_klaar else
                   ("er staat een oudere versie van het uitrolscript geïnstalleerd" if geinstalleerd.exists() else "nog niet gedraaid"),
         "commando": "sudo bash /opt/jonas/deploy/install-update.sh", "knop": "Kopieer het commando"},
        {"nr": 6, "titel": "Jonas' eigen browser",
         "wat": "Log eenmalig in bij GitHub, ElevenLabs, Anthropic en OpenAI in Jonas' browser.",
         "staat": "klaar" if browser.geinstalleerd() else "open",
         "detail": "browser staat klaar" if browser.geinstalleerd() else "browser nog niet geïnstalleerd",
         "doel": "#bpaneel", "knop": "Open het inlogpaneel"},
        {"nr": 7, "titel": "Claude pakt wensen zelf op",
         "wat": ("Installeer eenmalig de Claude GitHub-app en zet het geheim ANTHROPIC_API_KEY in de repository "
                 "(in Claude Code: /install-github-app). Daarna wordt elke wens een issue die Claude als "
                 "pull request klaarzet."),
         "staat": "klaar" if (WORKFLOW.exists() and await asyncio.wait_for(asyncio.to_thread(zelf.issues_recht), 10)) else "open",
         "detail": ("de workflow staat klaar en het token mag bij de issues; of de Claude-app geïnstalleerd is kan ik niet zien"
                    if WORKFLOW.exists() else "de workflow staat nog niet op de server"),
         "url": "https://github.com/settings/installations", "knop": "Open GitHub-apps"},
    ]


@app.get("/api/todo")
async def todo(request: Request):
    need_user(request)
    lijst = await _todo_items()
    return {"punten": lijst, "open": sum(1 for x in lijst if x["staat"] != "klaar")}


@app.get("/api/wensenlijst")
async def wensenlijst(request: Request):
    need_user(request)
    w = store.wensen()
    return {"markdown": store.wensen_markdown(), "aantal": sum(1 for x in w if x["status"] == "open"), "wensen": w}


@app.post("/api/wensen/{nr}/naar-claude")
async def wens_naar_claude(nr: int, request: Request):
    """Mo zegt ja: de wens gaat als issue naar Claude, die er een voorstel van maakt."""
    need_user(request)
    uit = await brain._wens_naar_claude(nr)
    if uit.get("fout"):
        raise HTTPException(409, uit["fout"])
    return uit


@app.post("/api/wensen/{nr}/afwijzen")
async def wens_afwijzen(nr: int, request: Request):
    need_user(request)
    return store.wens_status(nr, "afgewezen")


@app.get("/api/settings")
async def get_settings(request: Request):
    need_user(request)
    sec = read_secrets()
    masked = {k: ("…" + sec[k][-4:] if sec.get(k) else None) for k in KEYS}
    return {"sleutels": masked, "bridge_token": bridge_token()}


@app.post("/api/settings")
async def set_settings(request: Request):
    need_user(request)
    body = await request.json()
    try:
        write_secrets({k: str(body.get(k, "")).strip() for k in KEYS})
    except Exception as e:  # alleen de eigenaar bereikt dit (Tailscale), dus de fout mag zichtbaar zijn
        store.log("opslaan_fout", {"fout": repr(e)[:300]})
        raise HTTPException(500, f"Opslaan mislukt: {e!r}")
    return {"ok": True}


@app.post("/api/tts")
async def tts(request: Request):
    """Spreek een antwoord uit met de ElevenLabs-stem. Zonder sleutel: 404, dan valt de browser terug."""
    need_user(request)
    sec = read_secrets()
    key, voice = sec.get("ELEVENLABS_API_KEY"), sec.get("ELEVENLABS_VOICE_ID")
    model = sec.get("ELEVENLABS_MODEL") or "eleven_multilingual_v2"
    if not key or not voice:
        raise HTTPException(404, "Stem is nog niet ingesteld")
    text = str((await request.json()).get("text", ""))[:700]
    t_tts = time.time()
    async with _STEM_SLOT:                      # zie _STEM_SLOT: het abonnement staat maar een paar tegelijk toe
        async with httpx.AsyncClient(timeout=30) as http:
            for poging in (1, 2, 3):
                r = await http.post(
                    f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
                    headers={"xi-api-key": key, "accept": "audio/mpeg"},
                    json={"text": text, "model_id": model,
                          "voice_settings": {"stability": 0.6, "similarity_boost": 0.8},
                          **({"language_code": "nl"} if model in ("eleven_turbo_v2_5", "eleven_flash_v2_5") else {})},
                )
                if r.status_code != 429 or poging == 3:
                    break
                await asyncio.sleep(0.4 * poging)   # te veel tegelijk: heel even wachten en opnieuw
    if r.status_code != 200:
        store.log("tts_fout", {"status": r.status_code, "tekst": r.text[:200]})
        raise HTTPException(502, "De stemdienst gaf een fout")
    store.meet("stem", (time.time() - t_tts) * 1000, {"tekens": len(text)})
    return Response(r.content, media_type="audio/mpeg")


STT_MODELLEN = ["scribe_v2", "scribe_v3"]
STT_TERMEN = ["Jonas", "Janus", "Solana", "DeGiro", "Bitvavo", "Tradovate", "trench bot", "Phantom", "Autozoeker",
              "factuurbot", "Mission Control", "BotDesk", "Vandriel Automotive", "Exact Online", "HubSpot", "Hetzner",
              "Tailscale", "ElevenLabs", "Anthropic", "GitHub", "API-sleutel", "noodstop", "wensenlijst", "Mo"]
# Wat de spraakherkenning vaak van onze vakwoorden maakt. Links de misser, rechts wat het moet zijn.
STT_VERBETER = [
    (r"\b(?:sola\s*na|solan[ao]|so\s*lana|zo\s*lana)\b", "Solana"),
    (r"\b(?:de\s*giro|degir[oa]|the\s*giro)\b", "DeGiro"),
    (r"\b(?:trens|trends|trench)\s*(?:bot|bod)\b", "trench bot"),
    (r"\b(?:bit\s*vavo|bitfavo|bitvaro)\b", "Bitvavo"),
    (r"\b(?:trade\s*of\s*it|trado\s*vate|tradofate)\b", "Tradovate"),
    (r"\b(?:auto\s*zoeker)\b", "Autozoeker"),
    (r"\b(?:bot\s*desk|bodesk)\b", "BotDesk"),
    (r"\b(?:eleven\s*labs|11\s*labs|elf\s*labs)\b", "ElevenLabs"),
    (r"\b(?:git\s*hub|github)\b", "GitHub"),
    (r"\b(?:tail\s*scale)\b", "Tailscale"),
    (r"\b(?:nood\s*stop)\b", "noodstop"),
]


def verbeter_tekst(tekst: str) -> str:
    """Vakwoorden rechtzetten. Spraakherkenning maakt er 'sola na' of 'de giro' van; dat kost anders een hele beurt."""
    import re as _re
    for patroon, goed in STT_VERBETER:
        tekst = _re.sub(patroon, goed, tekst, flags=_re.I)
    return tekst
stt_teller = {"dag": "", "seconden": 0.0}
STT_MAX_SECONDEN_PER_DAG = 3 * 3600  # plafond tegen een open microfoon die de hele dag uploadt


STT_LIVE_MODEL = os.environ.get("JONAS_STT_LIVE", "scribe_v2_realtime")


@app.post("/api/stt/token")
async def stt_token(request: Request):
    """Kort geldig token zodat de telefoon zelf live kan meeluisteren bij ElevenLabs; de sleutel blijft hier."""
    need_user(request)
    key = read_secrets().get("ELEVENLABS_API_KEY")
    if not key:
        raise HTTPException(404, "ElevenLabs-sleutel ontbreekt")
    async with httpx.AsyncClient(timeout=10) as http:
        r = await http.post("https://api.elevenlabs.io/v1/single-use-token/realtime_scribe",
                            params={"max_session_duration_seconds": 900}, headers={"xi-api-key": key})
    if r.status_code != 200:
        store.log("stt_token_fout", {"status": r.status_code, "tekst": r.text[:200]})
        raise HTTPException(502, "Live spraakherkenning is niet beschikbaar voor deze sleutel")
    return {"token": r.json().get("token", ""), "ws": "wss://api.elevenlabs.io/v1/speech-to-text/realtime",
            "model": STT_LIVE_MODEL, "taal": "nld", "seconden": 900, "termen": STT_TERMEN[:20]}


@app.post("/api/stt")
async def stt(request: Request):
    """Spraak naar tekst voor de luistermodus: de browser stuurt één afgesloten uiting (WAV, 16 kHz mono)."""
    need_user(request)
    sec = read_secrets()
    key = sec.get("ELEVENLABS_API_KEY")
    if not key:
        raise HTTPException(404, "ElevenLabs-sleutel ontbreekt")
    t_stt = time.time()
    audio = await request.body()
    if len(audio) < 2000 or len(audio) > 3_000_000:
        raise HTTPException(400, "Audio te kort of te lang")
    seconden = max(0.0, (len(audio) - 44) / 32000.0)
    vandaag = time.strftime("%Y-%m-%d")
    if stt_teller["dag"] != vandaag:
        stt_teller.update(dag=vandaag, seconden=0.0)
    if stt_teller["seconden"] + seconden > STT_MAX_SECONDEN_PER_DAG:
        raise HTTPException(429, "Daglimiet voor spraakherkenning bereikt")
    stt_teller["seconden"] += seconden
    pcm = audio[44:] if audio[:4] == b"RIFF" else audio
    r = None
    # Eerst de snelste variant (ruwe PCM + namenlijst); lukt dat niet, dan steeds eenvoudiger.
    varianten = []
    for model in STT_MODELLEN:
        varianten += [(model, True, True), (model, False, True), (model, False, False)]
    async with _STEM_SLOT, httpx.AsyncClient(timeout=30) as http:
        for model, termen, ruw in varianten:
            data = {"model_id": model, "language_code": "nld", "tag_audio_events": "false", "no_verbatim": "true"}
            if termen:
                data["keyterms"] = STT_TERMEN
            if ruw:
                data["file_format"] = "pcm_s16le_16"
                files = {"file": ("uiting.pcm", pcm, "application/octet-stream")}
            else:
                files = {"file": ("uiting.wav", audio, "audio/wav")}
            r = await http.post("https://api.elevenlabs.io/v1/speech-to-text", headers={"xi-api-key": key}, data=data, files=files)
            if r.status_code == 429:                       # te veel tegelijk: heel even wachten en nog eens
                await asyncio.sleep(0.5)
                r = await http.post("https://api.elevenlabs.io/v1/speech-to-text", headers={"xi-api-key": key}, data=data, files=files)
            if r.status_code == 200 or r.status_code in (401, 403):
                break
            store.log("stt_poging_mislukt", {"model": model, "termen": termen, "ruw": ruw, "status": r.status_code, "tekst": r.text[:200]})
    if r.status_code != 200:
        store.log("stt_fout", {"status": r.status_code, "tekst": r.text[:300]})
        reden = "geen toegang (zet 'Speech to Text' aan voor de ElevenLabs-sleutel)" if r.status_code in (401, 403) else f"fout {r.status_code}"
        raise HTTPException(502, "Spraakherkenning: " + reden)
    tekst = verbeter_tekst(str(r.json().get("text", "")).strip())
    store.meet("herkennen", (time.time() - t_stt) * 1000, {"audio_s": round(seconden, 1), "tekens": len(tekst)})
    if not tekst:
        store.log("stt_leeg", {"audio_s": round(seconden, 1)})   # meestal kamergeluid, maar zo is het terug te zien
    return {"tekst": tekst, "seconden": round(seconden, 1)}


def google_creds() -> tuple:
    sec = read_secrets()
    return sec.get("GOOGLE_CLIENT_ID", ""), sec.get("GOOGLE_CLIENT_SECRET", "")


def redirect_uri(request: Request) -> str:
    return f"https://{request.headers.get('host', '')}/oauth/google/callback"


@app.get("/oauth/google/start")
async def google_start(request: Request):
    need_user(request)
    cid, _ = google_creds()
    if not cid:
        raise HTTPException(409, "Vul eerst het Google client-ID en -geheim in bij Instellingen.")
    state = pysecrets.token_urlsafe(16)
    resp = Response(status_code=302, headers={"location": google.auth_url(cid, redirect_uri(request), state)})
    resp.set_cookie("jonas_oauth", state, max_age=600, httponly=True, secure=True, samesite="lax")
    return resp


@app.get("/oauth/google/callback")
async def google_callback(request: Request, code: str = "", state: str = ""):
    need_user(request)
    if not code or not hmac.compare_digest(state, request.cookies.get("jonas_oauth", "x")):
        raise HTTPException(400, "Ongeldige terugkeer van Google")
    cid, secret = google_creds()
    await google.exchange(cid, secret, redirect_uri(request), code)
    store.log("google", "gekoppeld")
    return Response(status_code=302, headers={"location": "/"})


@app.post("/api/import")
async def import_export(request: Request):
    """Upload van de claude.ai-export (zip of conversations.json)."""
    need_user(request)
    data = await request.body()
    if not data:
        raise HTTPException(400, "Geen bestand ontvangen")
    try:
        res = memory.importeer_export(data)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Kon de export niet lezen: {str(e)[:200]}")
    store.log("import", res)
    return res


@app.post("/api/noodstop")
async def noodstop(request: Request):
    """Grote rode knop: stopt alle bots, zonder het model."""
    need_user(request)
    store.log("noodstop", {"door": "Mo via knop"})
    try:
        return {"resultaat": await hub.call("kill_all")}
    except BridgeOffline as e:
        raise HTTPException(503, str(e))


@app.post("/api/noodstop/opheffen")
async def noodstop_opheffen(request: Request):
    """Alleen Mo, met een uitdrukkelijke zin. Het model heeft hier geen toegang toe."""
    need_user(request)
    body = await request.json()
    bot = str(body.get("bot", ""))
    if str(body.get("zin", "")).strip().lower() != f"ik hef de noodstop op voor {bot}".lower():
        raise HTTPException(400, f'Typ precies: "ik hef de noodstop op voor {bot}"')
    store.log("noodstop_opheffen", {"bot": bot, "door": "Mo"})
    try:
        return {"resultaat": await hub.call("reset_noodstop", bot=bot, bevestigd="MO")}
    except BridgeOffline as e:
        raise HTTPException(503, str(e))


@app.get("/api/meldingen")
async def meldingen(request: Request):
    """Wat Jonas te melden heeft (taak klaar, kosten). De pagina haalt dit op en spreekt het uit als het stil is."""
    need_user(request)
    return {"meldingen": store.open_meldingen(), "taken": taken.status({})["taken"]}


@app.get("/api/rapporten")
async def rapporten(request: Request):
    need_user(request)
    return werk.rapporten()


@app.get("/werk/rapport/{naam}")
async def rapport_pagina(request: Request, naam: str):
    need_user(request)
    try:
        md = werk.rapport_tekst(naam)
    except Exception:
        raise HTTPException(404, "Rapport niet gevonden")
    veilig = md.replace("&", "&amp;").replace("<", "&lt;")
    html = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>" + naam + "</title><style>body{background:#0d1117;color:#e6edf3;font:16px/1.6 -apple-system,system-ui,sans-serif;"
            "margin:0;padding:24px 18px 60px;max-width:760px}h1{font-size:22px}pre{white-space:pre-wrap;font:inherit}"
            "a{color:#7fd4ff}</style><a href='/'>&larr; Jonas</a><pre>" + veilig + "</pre>")
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-store"})


@app.get("/api/tijden")
async def api_tijden(request: Request):
    need_user(request)
    return {**store.tijden(float(request.query_params.get("uren", 24))), "laatste": store.laatste_beurten(8), "kosten": store.kosten()}


@app.post("/api/meting")
async def api_meting(request: Request):
    """De pagina meet wat de server niet ziet: wachten op stilte, en hoe lang tot Jonas' eerste woord klinkt."""
    need_user(request)
    b = await request.json()
    if b.get("fout"):
        store.log("pagina_fout", str(b["fout"])[:300])
    for soort in ("opname", "tot_eerste_woord", "hele_beurt", "herkennen_live"):
        if isinstance(b.get(soort), (int, float)) and 0 <= b[soort] < 600000:
            store.meet(soort, b[soort], {"bron": "pagina"})
    return {"ok": True}


# ---------- websockets ----------
@app.post("/api/ask")
async def ask(request: Request):
    """Eén vraag in, één antwoord uit. Voor de Siri-Shortcut. `onderwerp` houdt een eigen gesprek per onderwerp (bijv. een bot)."""
    need_user(request)
    body = await request.json()
    text = str(body.get("text", "")).strip()
    if not text:
        raise HTTPException(400, "Geen tekst")
    onderwerp = str(body.get("onderwerp") or "siri")[:40]
    history = histories.setdefault("ask:" + onderwerp, [])

    async def stil(ev):
        return None

    prompt = text if onderwerp == "siri" else f"[Onderwerp: {onderwerp}] {text}"
    prompt += SPRAAK_HINT
    beelden = [{"type": str(b.get("type", "image/jpeg")), "data": str(b.get("data", ""))[:8_000_000]}
               for b in (body.get("beelden") or [])][:4]
    _bezig["beurten"] += 1
    try:
        answer = await brain.beurt(client(), hub, history, prompt, stil, google_creds, beelden=beelden)
    except HTTPException as e:
        answer = str(e.detail)
    except Exception as e:  # noqa: BLE001
        answer = f"Er ging iets mis: {type(e).__name__}: {str(e)[:300]}"
        store.log("beurt_fout", answer[:500])
    finally:
        _bezig["beurten"] = max(0, _bezig["beurten"] - 1)
        _bezig["laatst"] = time.time()
    store.log("gesprek", {"mo": text[:300], "jonas": answer[:300], "via": "ask:" + onderwerp})
    return {"antwoord": answer}


@app.websocket("/bridge")
async def bridge_ws(ws: WebSocket):
    auth = ws.headers.get("authorization", "")
    if not hmac.compare_digest(auth, f"Bearer {bridge_token()}"):
        await ws.close(code=4403)
        return
    await ws.accept()
    store.log("bridge", "verbonden")
    try:
        await hub.serve(ws)
    except WebSocketDisconnect:
        pass
    finally:
        store.log("bridge", "verbroken")


@app.websocket("/ws/praat")
async def praat_ws(ws: WebSocket):
    """Een beurt waarbij Jonas per zin antwoordt, zodat hij kan beginnen te praten voordat hij klaar is."""
    if not user_ok(ws.headers):
        await ws.close(code=4403)
        return
    await ws.accept()
    sid = ws.query_params.get("sid", "stem")
    history = histories.setdefault(sid, [])
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            text = str(msg.get("text", "")).strip()
            if not text:
                continue
            beelden = [{"type": str(b.get("type", "image/jpeg")), "data": str(b.get("data", ""))[:8_000_000]}
                       for b in (msg.get("beelden") or [])][:4]
            t0 = time.time()

            async def emit(ev):
                await ws.send_text(json.dumps(ev))

            async def zin(tekst, nr):
                await ws.send_text(json.dumps({"soort": "zin", "nr": nr, "tekst": tekst}))

            prompt = text + (SPRAAK_HINT if msg.get("spraak") else "")
            _bezig["beurten"] += 1
            try:
                antwoord = await brain.beurt(client(), hub, history, prompt, emit, google_creds, on_zin=zin, beelden=beelden)
            except HTTPException as e:
                antwoord = str(e.detail)
                await zin(antwoord, 1)
            except Exception as e:  # noqa: BLE001
                antwoord = f"Er ging iets mis: {type(e).__name__}: {str(e)[:400]}"
                store.log("beurt_fout", antwoord[:500])
                await zin("Er ging iets mis aan mijn kant.", 1)
                await emit({"soort": "fout", "tekst": antwoord[:400]})
            finally:
                _bezig["beurten"] = max(0, _bezig["beurten"] - 1)
                _bezig["laatst"] = time.time()
            store.log("gesprek", {"mo": text[:300], "jonas": antwoord[:300], "via": "praat"})
            store.meet("beurt_server", (time.time() - t0) * 1000, {"tekens": len(antwoord)})
            await emit({"soort": "klaar", "tekst": antwoord})
    except WebSocketDisconnect:
        pass
    except Exception as e:  # noqa: BLE001
        store.log("praat_fout", str(e)[:300])


@app.websocket("/ws/chat")
async def chat_ws(ws: WebSocket):
    if not user_ok(ws.headers):
        await ws.close(code=4403)
        return
    await ws.accept()
    sid = ws.query_params.get("sid", "standaard")
    history = histories.setdefault(sid, [])

    async def emit(ev):
        await ws.send_text(json.dumps(ev))

    try:
        while True:
            msg = json.loads(await ws.receive_text())
            text = str(msg.get("text", "")).strip()
            if not text:
                continue
            prompt = text
            if msg.get("spraak"):
                prompt += SPRAAK_HINT
            try:
                answer = await brain.beurt(client(), hub, history, prompt, emit, google_creds)
            except HTTPException as e:
                answer = e.detail
            except Exception as e:  # noqa: BLE001
                answer = f"Er ging iets mis: {str(e)[:300]}"
            store.log("gesprek", {"mo": text[:300], "jonas": answer[:300]})
            await emit({"soort": "antwoord", "tekst": answer})
    except WebSocketDisconnect:
        pass
