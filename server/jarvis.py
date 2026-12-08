"""Jarvis-gereedschap: weer, huisbediening (Home Assistant), herinneringen en timers.

Alles wat vanaf de server kan zonder dat Mo er iets voor hoeft te tikken. Ontbreekt een koppeling
(bijv. Home Assistant), dan geeft het gereedschap een duidelijke fout terug en zet Jonas het op de wensenlijst.
"""
import asyncio
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx

import store

SECRETS_FILE = Path(os.environ.get("JONAS_SECRETS_FILE", "/var/lib/jonas/secrets.env"))
STANDAARD_PLAATS = "Hoofddorp"   # waar Mo werkt; vervangen door THUIS_PLAATS in Instellingen of via 'leer'


def _geheim(naam: str) -> str:
    if os.environ.get(naam):
        return os.environ[naam].strip()
    try:
        for regel in SECRETS_FILE.read_text().splitlines():
            if regel.startswith(naam + "="):
                return regel.split("=", 1)[1].strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


# ---------- weer (Open-Meteo, geen sleutel nodig) ----------
WEERCODES = {0: "helder", 1: "overwegend helder", 2: "half bewolkt", 3: "bewolkt", 45: "mist", 48: "rijpmist",
             51: "lichte motregen", 53: "motregen", 55: "zware motregen", 61: "lichte regen", 63: "regen", 65: "zware regen",
             66: "ijzel", 67: "zware ijzel", 71: "lichte sneeuw", 73: "sneeuw", 75: "zware sneeuw", 77: "sneeuwkorrels",
             80: "lichte buien", 81: "buien", 82: "zware buien", 85: "sneeuwbuien", 86: "zware sneeuwbuien",
             95: "onweer", 96: "onweer met hagel", 99: "zwaar onweer met hagel"}


async def weer(plaats: str = "", dagen: int = 2) -> dict:
    plaats = (plaats or _geheim("THUIS_PLAATS") or STANDAARD_PLAATS).strip()
    dagen = max(1, min(int(dagen or 2), 7))
    async with httpx.AsyncClient(timeout=15) as h:
        g = await h.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": plaats, "count": 1, "language": "nl", "countryCode": "NL"})
        res = (g.json().get("results") or [])
        if not res:
            g = await h.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": plaats, "count": 1, "language": "nl"})
            res = g.json().get("results") or []
        if not res:
            return {"fout": f"Plaats '{plaats}' niet gevonden"}
        p = res[0]
        f = await h.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": p["latitude"], "longitude": p["longitude"], "timezone": "Europe/Amsterdam", "forecast_days": dagen,
            "current": "temperature_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,wind_speed_10m_max",
            "wind_speed_unit": "kmh"})
        f.raise_for_status()
        d = f.json()
    nu = d["current"]
    dag = d["daily"]
    uit = {"plaats": p["name"], "nu": {"temperatuur": nu["temperature_2m"], "voelt_als": nu["apparent_temperature"],
                                      "weer": WEERCODES.get(nu["weather_code"], "onbekend"), "neerslag_mm": nu["precipitation"], "wind_kmh": nu["wind_speed_10m"]},
           "dagen": []}
    for i, datum in enumerate(dag["time"]):
        uit["dagen"].append({"datum": datum, "weer": WEERCODES.get(dag["weather_code"][i], "onbekend"), "max": dag["temperature_2m_max"][i],
                             "min": dag["temperature_2m_min"][i], "regen_mm": dag["precipitation_sum"][i],
                             "regenkans_pct": dag["precipitation_probability_max"][i], "wind_max_kmh": dag["wind_speed_10m_max"][i]})
    return uit


# ---------- huisbediening via Home Assistant ----------
DOMEINEN = ("light", "switch", "climate", "cover", "scene", "script", "media_player", "fan", "input_boolean", "vacuum", "lock", "alarm_control_panel")
BEVESTIGEN = {"lock", "alarm_control_panel"}   # onomkeerbaar of risicovol: alleen na uitdrukkelijk ja van Mo


def _ha():
    url, token = _geheim("HA_URL").rstrip("/"), _geheim("HA_TOKEN")
    if not url or not token:
        return None
    return url, {"Authorization": f"Bearer {token}", "content-type": "application/json"}


GEEN_HA = {"fout": "Home Assistant is nog niet gekoppeld. Mo moet HA_URL en HA_TOKEN invullen (zie de lijst van wat hij zelf moet doen).",
           "tip": "Zet het op de wensenlijst met kan_nog_niet."}


async def huis_apparaten(zoek: str = "", domein: str = "") -> dict:
    ha = _ha()
    if not ha:
        return GEEN_HA
    async with httpx.AsyncClient(timeout=15) as h:
        r = await h.get(ha[0] + "/api/states", headers=ha[1])
        r.raise_for_status()
        staten = r.json()
    uit = []
    for s in staten:
        dom = s["entity_id"].split(".")[0]
        naam = s.get("attributes", {}).get("friendly_name", s["entity_id"])
        if dom not in DOMEINEN or (domein and dom != domein):
            continue
        if zoek and zoek.lower() not in (naam + " " + s["entity_id"]).lower():
            continue
        a = s.get("attributes", {})
        item = {"id": s["entity_id"], "naam": naam, "staat": s["state"]}
        if "brightness" in a and a["brightness"] is not None:
            item["helderheid_pct"] = round(a["brightness"] / 2.55)
        if dom == "climate":
            item.update(doel=a.get("temperature"), nu=a.get("current_temperature"))
        uit.append(item)
    return {"apparaten": uit[:60], "totaal": len(uit)}


async def huis_doe(actie: str, apparaat: str = "", helderheid_pct: int | None = None, kleurtemp_kelvin: int | None = None,
                   temperatuur: float | None = None, bevestigd: bool = False) -> dict:
    """actie: aan, uit, wissel, dimmen (helderheid_pct), temperatuur, openen, sluiten, start (scene/script), pauze."""
    ha = _ha()
    if not ha:
        return GEEN_HA
    apparaat = (apparaat or "").strip()
    async with httpx.AsyncClient(timeout=15) as h:
        eid = apparaat if re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", apparaat) else ""
        if not eid:
            r = await h.get(ha[0] + "/api/states", headers=ha[1])
            r.raise_for_status()
            kand = [s for s in r.json() if s["entity_id"].split(".")[0] in DOMEINEN and
                    apparaat.lower() in (s.get("attributes", {}).get("friendly_name", "") + " " + s["entity_id"]).lower()]
            if not kand:
                return {"fout": f"Geen apparaat gevonden met '{apparaat}'. Gebruik huis_apparaten om te zoeken."}
            if len(kand) > 1:
                # liever een exacte naam; anders vragen welke
                exact = [s for s in kand if s.get("attributes", {}).get("friendly_name", "").lower() == apparaat.lower()]
                if len(exact) == 1:
                    kand = exact
                else:
                    return {"fout": "Meerdere apparaten passen", "opties": [{"id": s["entity_id"], "naam": s.get("attributes", {}).get("friendly_name", "")} for s in kand[:8]]}
            eid = kand[0]["entity_id"]
        dom = eid.split(".")[0]
        if dom in BEVESTIGEN and not bevestigd:
            return {"fout": f"{eid} is slot of alarm: lees aan Mo voor wat je gaat doen en vraag om een duidelijk ja, en roep dit daarna opnieuw aan met bevestigd=true."}
        data: dict = {"entity_id": eid}
        a = actie.lower()
        if dom == "climate" and a in ("temperatuur", "instellen") and temperatuur is not None:
            dienst = ("climate", "set_temperature"); data["temperature"] = float(temperatuur)
        elif a in ("dimmen", "helderheid") or (dom == "light" and helderheid_pct is not None):
            dienst = ("light", "turn_on"); data["brightness_pct"] = max(1, min(100, int(helderheid_pct or 50)))
        elif a == "aan":
            dienst = (dom if dom != "scene" else "scene", "turn_on")
            if dom == "light" and kleurtemp_kelvin:
                data["color_temp_kelvin"] = int(kleurtemp_kelvin)
        elif a == "uit":
            dienst = (dom, "turn_off")
        elif a == "wissel":
            dienst = (dom, "toggle")
        elif a == "openen":
            dienst = ("cover" if dom == "cover" else dom, "open_cover" if dom == "cover" else "unlock")
        elif a == "sluiten":
            dienst = ("cover" if dom == "cover" else dom, "close_cover" if dom == "cover" else "lock")
        elif a == "start":
            dienst = (dom, "turn_on")
        elif a == "pauze":
            dienst = (dom, "media_pause")
        else:
            return {"fout": f"Onbekende actie '{actie}'"}
        if dom == "light" and a == "aan" and helderheid_pct is not None:
            data["brightness_pct"] = max(1, min(100, int(helderheid_pct)))
        r = await h.post(f"{ha[0]}/api/services/{dienst[0]}/{dienst[1]}", headers=ha[1], json=data)
        if r.status_code >= 400:
            return {"fout": f"Home Assistant weigerde het ({r.status_code}): {r.text[:150]}"}
    store.log("huis", {"apparaat": eid, "dienst": "/".join(dienst), "data": {k: v for k, v in data.items() if k != "entity_id"}})
    return {"ok": True, "apparaat": eid, "gedaan": "/".join(dienst)}


async def ha_check() -> tuple[str, str]:
    """Staat Home Assistant goed ingesteld? Voor de lijst 'nog te doen'."""
    ha = _ha()
    if not ha:
        return "open", "adres en token zijn nog niet ingevuld"
    try:
        async with httpx.AsyncClient(timeout=8) as h:
            r = await h.get(ha[0] + "/api/", headers=ha[1])
        if r.status_code == 401:
            return "open", "het token wordt geweigerd; maak een nieuw token aan"
        if r.status_code >= 400:
            return "open", f"Home Assistant antwoordde {r.status_code}"
        n = await huis_apparaten()
        return "klaar", f"verbonden, {n.get('totaal', 0)} apparaten gevonden"
    except Exception as e:  # noqa: BLE001
        return "open", f"niet bereikbaar ({type(e).__name__}); staat Tailscale op die machine?"


def ha_url() -> str:
    return _geheim("HA_URL").rstrip("/")


# ---------- herinneringen en timers ----------
def _tabel() -> None:
    with store._conn() as c:  # noqa: SLF001
        c.execute("CREATE TABLE IF NOT EXISTS herinneringen (id INTEGER PRIMARY KEY AUTOINCREMENT, wanneer REAL, tekst TEXT, klaar INT DEFAULT 0)")


def _wanneer(over_minuten, om: str) -> float:
    nu = datetime.now()
    if over_minuten not in (None, ""):
        return time.time() + float(over_minuten) * 60
    om = (om or "").strip()
    if not om:
        raise ValueError("geef over_minuten of een tijdstip (om)")
    m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", om)
    if m:
        t = nu.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        if t <= nu:
            t += timedelta(days=1)
        return t.timestamp()
    return datetime.fromisoformat(om).timestamp()   # bijv. 2026-12-09T08:30


def herinner(tekst: str, over_minuten=None, om: str = "") -> dict:
    _tabel()
    t = _wanneer(over_minuten, om)
    if t < time.time() - 5:
        return {"fout": "Dat tijdstip is al voorbij"}
    with store._conn() as c:  # noqa: SLF001
        cur = c.execute("INSERT INTO herinneringen (wanneer, tekst) VALUES (?,?)", (t, " ".join(tekst.split())[:300]))
    return {"ok": True, "nr": cur.lastrowid, "om": time.strftime("%d-%m %H:%M", time.localtime(t))}


def herinneringen() -> dict:
    _tabel()
    with store._conn() as c:  # noqa: SLF001
        rows = c.execute("SELECT id, wanneer, tekst FROM herinneringen WHERE klaar=0 ORDER BY wanneer").fetchall()
    return {"open": [{"nr": r[0], "om": time.strftime("%d-%m %H:%M", time.localtime(r[1])), "tekst": r[2]} for r in rows]}


def herinnering_weg(nr: int) -> dict:
    _tabel()
    with store._conn() as c:  # noqa: SLF001
        n = c.execute("UPDATE herinneringen SET klaar=1 WHERE id=?", (int(nr),)).rowcount
    return {"ok": bool(n)}


def verwerk_vervallen() -> int:
    """Zet herinneringen die aan de beurt zijn als melding klaar; de pagina spreekt ze uit zodra het stil is."""
    _tabel()
    with store._conn() as c:  # noqa: SLF001
        rows = c.execute("SELECT id, tekst FROM herinneringen WHERE klaar=0 AND wanneer<=?", (time.time(),)).fetchall()
        for rid, tekst in rows:
            c.execute("UPDATE herinneringen SET klaar=1 WHERE id=?", (rid,))
    for _, tekst in rows:
        store.meld("Herinnering: " + tekst, "herinnering")
    return len(rows)


async def wensen_bewaken() -> None:
    """Kijkt of een verstuurde wens af is. Is de issue gesloten, dan is het gebouwd en zegt Jonas dat."""
    import zelf
    while True:
        try:
            for w in store.wensen():
                if w["status"] != "verstuurd" or not w.get("issue"):
                    continue
                d = await asyncio.to_thread(zelf.issue_staat, w["issue"])
                if d.get("staat") == "closed":
                    store.wens_status(w["id"], "opgelost")
                    store.meld(f"Wat je vroeg kan ik nu: {w['wens']}.", "wens")
                elif "mo-moet-iets" in (d.get("labels") or []):
                    store.wens_status(w["id"], "wacht-op-mo")
                    store.meld(f"Voor '{w['wens']}' moet jij eerst iets doen; het staat bij de wensenlijst.", "wens")
        except Exception as e:  # noqa: BLE001
            store.log("wens_bewaken_fout", str(e)[:200])
        await asyncio.sleep(300)


async def lus() -> None:
    while True:
        try:
            verwerk_vervallen()
        except Exception as e:  # noqa: BLE001
            store.log("herinnering_fout", str(e)[:200])
        await asyncio.sleep(15)


# ---------- definities ----------
TOOLS = [
    {"name": "weer", "description": "Weer nu en de komende dagen (Open-Meteo, geen browser nodig). Zonder plaats gebruik je Mo's plaats. Voor 'regenjas ja of nee' kijk je naar regenkans en neerslag van de dag.",
     "input_schema": {"type": "object", "properties": {"plaats": {"type": "string"}, "dagen": {"type": "integer", "description": "1 tot 7, standaard 2"}}, "required": []}},
    {"name": "huis_apparaten", "description": "Zoek lampen, schakelaars, thermostaten, rolluiken en scènes in huis (Home Assistant) en zie hun stand.",
     "input_schema": {"type": "object", "properties": {"zoek": {"type": "string"}, "domein": {"type": "string", "enum": list(DOMEINEN)}}, "required": []}},
    {"name": "huis_doe", "description": "Bedien het huis: licht aan/uit/dimmen, thermostaat, scène starten, rolluik open/dicht. Voor sloten en alarm eerst een duidelijk ja van Mo en bevestigd=true.",
     "input_schema": {"type": "object", "properties": {
         "actie": {"type": "string", "enum": ["aan", "uit", "wissel", "dimmen", "temperatuur", "openen", "sluiten", "start", "pauze"]},
         "apparaat": {"type": "string", "description": "naam (bijv. woonkamer) of entity_id"},
         "helderheid_pct": {"type": "integer"}, "kleurtemp_kelvin": {"type": "integer", "description": "2200 warm tot 6500 koel"},
         "temperatuur": {"type": "number"}, "bevestigd": {"type": "boolean"}}, "required": ["actie", "apparaat"]}},
    {"name": "herinner", "description": "Zet een herinnering of timer. Gebruik over_minuten voor 'over 20 minuten' of om voor een tijdstip ('15:30' of '2026-12-09T08:30'). Jonas zegt het hardop als het zover is.",
     "input_schema": {"type": "object", "properties": {"tekst": {"type": "string"}, "over_minuten": {"type": "number"}, "om": {"type": "string"}}, "required": ["tekst"]}},
    {"name": "herinneringen", "description": "Toon de herinneringen en timers die nog open staan.", "input_schema": {"type": "object", "properties": {}}},
    {"name": "herinnering_weg", "description": "Annuleer een herinnering.", "input_schema": {"type": "object", "properties": {"nr": {"type": "integer"}}, "required": ["nr"]}},
]

FUNCS = {"weer", "huis_apparaten", "huis_doe", "herinner", "herinneringen", "herinnering_weg"}


async def draai(naam: str, args: dict):
    if naam == "weer":
        return await weer(args.get("plaats", ""), args.get("dagen", 2))
    if naam == "huis_apparaten":
        return await huis_apparaten(args.get("zoek", ""), args.get("domein", ""))
    if naam == "huis_doe":
        return await huis_doe(args["actie"], args.get("apparaat", ""), args.get("helderheid_pct"), args.get("kleurtemp_kelvin"),
                              args.get("temperatuur"), bool(args.get("bevestigd")))
    if naam == "herinner":
        return herinner(args["tekst"], args.get("over_minuten"), args.get("om", ""))
    if naam == "herinneringen":
        return herinneringen()
    return herinnering_weg(args["nr"])
