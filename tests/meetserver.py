"""Meetopstelling: de echte pagina van Jonas, met nagebootste server-tijden.

Zo is te meten hoe lang de pagina erover doet voordat Jonas' eerste woord klinkt,
met het oude pad (/api/ask: wachten op het hele antwoord) en het nieuwe (/ws/praat: per zin).
Tijden hieronder zijn typisch voor Claude + ElevenLabs: eerste zin na ~1,2 s, hele antwoord na ~3,6 s.
"""
import asyncio
import json
import math
import struct
import time
from pathlib import Path

from fastapi import FastAPI, Request, Response, WebSocket
from fastapi.staticfiles import StaticFiles

STATIC = Path(__file__).resolve().parents[1] / "server" / "static"
app = FastAPI()
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

EERSTE_ZIN_NA = 1.2
TWEEDE_ZIN_NA = 2.4
HELE_ANTWOORD_NA = 3.6
STT_NA = 0.9
TTS_NA = 0.45
ZIN1 = "De Solana-bot staat stil, Mo."
ZIN2 = "Hij heeft vannacht drie keer een fout gegeven."


def wav(seconden=0.6, hz=330):
    n = int(16000 * seconden)
    data = b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * hz * i / 16000))) for i in range(n))
    kop = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16) + b"data" + struct.pack("<I", len(data))
    return kop + data


AUDIO = wav()


@app.get("/")
async def index():
    html = (STATIC / "index.html").read_text().replace("__VERSIE__", "meting")
    return Response(html, media_type="text/html")


@app.get("/api/health")
async def health():
    return {"bridge_online": True, "anthropic_sleutel": True, "elevenlabs_sleutel": True, "model": "test",
            "verbruik_maand": {"tokens_in": 0, "tokens_uit": 0}, "versie": "meting", "stem": "x", "google_gekoppeld": False,
            "geheugen_gesprekken": 0}


@app.get("/api/status")
async def status():
    return {"bridge_online": True, "overzicht": {"botdesk": {"bots": []}}}


@app.get("/api/log")
async def log():
    return []


@app.get("/api/settings")
async def settings():
    return {"sleutels": {}, "bridge_token": "x"}


@app.get("/api/wensenlijst")
async def wensen():
    return {"markdown": "", "aantal": 0}


@app.get("/api/meldingen")
async def meldingen():
    return {"meldingen": [], "taken": []}


@app.get("/api/rapporten")
async def rapporten():
    return {"rapporten": []}


@app.get("/api/tijden")
async def tijden():
    return {"stappen": [], "laatste": [], "kosten": {"maand_euro": 0, "vandaag_euro": 0}}


METINGEN = []
TOKEN_WERKT = True        # zet op False om de terugval naar /api/stt te testen
LIVE_TEKST = "Jonas, hoe staat de Solana-bot ervoor?"
LIVE_ONTVANGEN = {"stukken": 0, "commit": False}


@app.post("/api/stt/token")
async def stt_token():
    if not TOKEN_WERKT:
        return Response('{"detail":"geen sleutel"}', status_code=404, media_type="application/json")
    return {"token": "sutkn_test", "ws": "ws://localhost:8099/nep-elevenlabs", "model": "scribe_v2_realtime",
            "taal": "nld", "seconden": 900, "termen": ["Solana"]}


@app.websocket("/nep-elevenlabs")
async def nep_elevenlabs(ws: WebSocket):
    """Bootst het protocol van ElevenLabs Scribe realtime na: audio erin, tekst eruit."""
    await ws.accept()
    await ws.send_text(json.dumps({"message_type": "session_started", "session_id": "s1",
                                   "config": {"sample_rate": 16000, "commit_strategy": "manual"}}))
    while True:
        try:
            m = json.loads(await ws.receive_text())
        except Exception:
            return
        if m.get("message_type") != "input_audio_chunk":
            continue
        LIVE_ONTVANGEN["stukken"] += 1
        if not m.get("audio_base_64") and m.get("audio_base_64") != "":
            await ws.send_text(json.dumps({"message_type": "error", "error": "geen audio"}))
            continue
        if m.get("commit"):
            LIVE_ONTVANGEN["commit"] = True
            await ws.send_text(json.dumps({"message_type": "committed_transcript", "text": LIVE_TEKST}))
        else:
            await ws.send_text(json.dumps({"message_type": "partial_transcript", "text": "Jonas, hoe staat"}))


@app.get("/nep-elevenlabs/staat")
async def nep_staat():
    return LIVE_ONTVANGEN


@app.post("/nep-elevenlabs/uit")
async def nep_uit():
    global TOKEN_WERKT
    TOKEN_WERKT = False
    return {"ok": True}


@app.post("/api/meting")
async def meting(request: Request):
    METINGEN.append(await request.json())
    return {"ok": True}


@app.get("/api/metingen")
async def alle():
    return METINGEN


@app.post("/api/stt")
async def stt():
    await asyncio.sleep(STT_NA)
    return {"tekst": "Jonas, hoe staat de Solana-bot ervoor?", "seconden": 1.0}


@app.post("/api/tts")
async def tts():
    await asyncio.sleep(TTS_NA)
    return Response(AUDIO, media_type="audio/mpeg")


@app.post("/api/ask")
async def ask():
    await asyncio.sleep(HELE_ANTWOORD_NA)          # oude pad: niets te horen tot het hele antwoord klaar is
    return {"antwoord": ZIN1 + " " + ZIN2}


@app.websocket("/ws/praat")
async def praat(ws: WebSocket):
    await ws.accept()
    while True:
        try:
            await ws.receive_text()
        except Exception:
            return
        t0 = time.time()
        await asyncio.sleep(EERSTE_ZIN_NA)
        await ws.send_text(json.dumps({"soort": "zin", "nr": 1, "tekst": ZIN1}))
        await asyncio.sleep(max(0, TWEEDE_ZIN_NA - (time.time() - t0)))
        await ws.send_text(json.dumps({"soort": "zin", "nr": 2, "tekst": ZIN2}))
        await asyncio.sleep(max(0, HELE_ANTWOORD_NA - (time.time() - t0)))
        await ws.send_text(json.dumps({"soort": "klaar", "tekst": ZIN1 + " " + ZIN2}))
