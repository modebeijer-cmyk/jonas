"""Achtergrondtaken: lang werk draait door terwijl Mo verder praat.

Jonas zegt "ik ga ermee aan de slag", de taak loopt in een eigen beurt met eigen geheugen,
en als hij klaar is komt er een melding die de pagina oppakt en Jonas uitspreekt zodra het stil is.
"""
import asyncio
import time
import uuid

import store

MAX_PARALLEL = 3
TAKEN: dict[str, dict] = {}
_omgeving: dict = {}


def configureer(maak_client, hub, creds) -> None:
    """Wordt één keer door app.py gezet; taken hebben dezelfde toegang als een gewoon gesprek."""
    _omgeving.update(maak_client=maak_client, hub=hub, creds=creds)


def _lopend() -> int:
    return sum(1 for t in TAKEN.values() if t["status"] == "bezig")


async def _draai(tid: str) -> None:
    import brain  # laat importeren: brain gebruikt dit bestand ook
    taak = TAKEN[tid]
    t0 = time.time()
    try:
        opdracht = (
            f"[Achtergrondtaak: {taak['titel']}]\n{taak['opdracht']}\n\n"
            "Je werkt nu op de achtergrond, Mo kijkt niet mee en kan niets bevestigen. Werk de opdracht helemaal af met je "
            "gereedschap. Is iets onomkeerbaar of gaat het over geld, doe dat dan niet: doe de rest en zeg aan het eind wat "
            "er nog aan Mo is. Zet een lang resultaat in een rapport. Eindig met maximaal twee korte zinnen voor Mo: wat "
            "eruit kwam, en wat er eventueel nog moet gebeuren."
        )
        antwoord = await brain.beurt(_omgeving["maak_client"](), _omgeving["hub"], [], opdracht,
                                     _stil, _omgeving["creds"], max_steps=40)
        taak.update(status="klaar", antwoord=antwoord, seconden=round(time.time() - t0, 1))
        store.meld(f"{taak['titel']}: {antwoord}", "taak")
    except asyncio.CancelledError:
        taak.update(status="gestopt", seconden=round(time.time() - t0, 1))
        raise
    except Exception as e:  # noqa: BLE001
        taak.update(status="mislukt", antwoord=f"{type(e).__name__}: {str(e)[:300]}", seconden=round(time.time() - t0, 1))
        store.meld(f"{taak['titel']} is mislukt: {str(e)[:200]}", "taak")
    finally:
        store.meet("achtergrondtaak", (time.time() - t0) * 1000, {"titel": taak["titel"], "status": taak["status"]})
        store.log("taak", {k: v for k, v in taak.items() if k != "taak"})


async def _stil(_ev) -> None:
    return None


def start(args: dict) -> dict:
    if not _omgeving:
        return {"fout": "Achtergrondtaken zijn niet beschikbaar."}
    if _lopend() >= MAX_PARALLEL:
        return {"fout": f"Er lopen al {MAX_PARALLEL} taken. Wacht tot er één klaar is."}
    tid = uuid.uuid4().hex[:8]
    TAKEN[tid] = {"id": tid, "titel": " ".join(str(args["titel"]).split())[:80], "opdracht": str(args["opdracht"])[:4000],
                  "status": "bezig", "begin": time.strftime("%H:%M"), "antwoord": ""}
    TAKEN[tid]["taak"] = asyncio.create_task(_draai(tid))
    return {"taak_id": tid, "gestart": TAKEN[tid]["titel"],
            "zeg_tegen_mo": "Zeg in één zin dat je eraan begint en dat je je meldt als het klaar is. Wacht er niet op."}


def status(args: dict) -> dict:
    tid = str(args.get("taak_id", "")).strip()
    if tid:
        t = TAKEN.get(tid)
        return {"fout": "onbekende taak"} if not t else {k: v for k, v in t.items() if k != "taak"}
    return {"taken": [{k: v for k, v in t.items() if k != "taak"} for t in list(TAKEN.values())[-10:]]}


def stop(args: dict) -> dict:
    t = TAKEN.get(str(args.get("taak_id", "")))
    if not t:
        return {"fout": "onbekende taak"}
    if t["status"] == "bezig":
        t["taak"].cancel()
    return {"gestopt": t["titel"]}


FUNCS = {"start_taak": start, "taak_status": status, "taak_stop": stop}

TOOLS = [
    {"name": "start_taak", "description": "Start werk dat meer dan ongeveer twintig seconden duurt op de achtergrond: een analyse, onderzoek, een bot bouwen of verbouwen, een grote verbouwing aan jezelf. Je kunt daarna meteen verder praten met Mo; als de taak klaar is krijgt hij een melding en zeg je de uitkomst. Zet in de opdracht alles wat nodig is, want de taak begint met een leeg geheugen.",
     "input_schema": {"type": "object", "properties": {"titel": {"type": "string", "description": "korte naam, bijv. 'analyse Solana-bot'"},
                                                       "opdracht": {"type": "string", "description": "de volledige opdracht, met alle context"}},
                      "required": ["titel", "opdracht"]}},
    {"name": "taak_status", "description": "Hoe staat een achtergrondtaak ervoor (of alle taken, zonder id).",
     "input_schema": {"type": "object", "properties": {"taak_id": {"type": "string"}}}},
    {"name": "taak_stop", "description": "Stop een achtergrondtaak.",
     "input_schema": {"type": "object", "properties": {"taak_id": {"type": "string"}}, "required": ["taak_id"]}},
]
