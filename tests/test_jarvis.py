"""Jarvis-gereedschap: weer, huis, herinneringen, wensen sluiten."""
import asyncio
import importlib
import sys
import time
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))


@pytest.fixture()
def j(tmp_path, monkeypatch):
    monkeypatch.setenv("JONAS_DB", str(tmp_path / "j.db"))
    monkeypatch.setenv("JONAS_SECRETS_FILE", str(tmp_path / "s.env"))
    for m in ("store", "jarvis"):
        sys.modules.pop(m, None)
    import jarvis
    return importlib.reload(jarvis)


def test_herinnering_komt_als_melding(j):
    import store
    r = j.herinner("pasta eruit", over_minuten=0.01)
    assert r["ok"]
    assert j.herinneringen()["open"][0]["tekst"] == "pasta eruit"
    assert j.verwerk_vervallen() == 0
    time.sleep(0.8)
    assert j.verwerk_vervallen() == 1
    assert store.open_meldingen()[0]["tekst"] == "Herinnering: pasta eruit"
    assert j.herinneringen()["open"] == []


def test_herinnering_tijdstip_en_verleden(j):
    assert j.herinner("x", om="23:59")["ok"]
    assert "fout" in j.herinner("x", om="2020-01-01T10:00")
    nr = j.herinner("weg", over_minuten=60)["nr"]
    assert j.herinnering_weg(nr)["ok"]


def test_huis_zonder_koppeling_zegt_het_duidelijk(j):
    r = asyncio.run(j.huis_doe("aan", "woonkamer"))
    assert "Home Assistant is nog niet gekoppeld" in r["fout"]
    assert "fout" in asyncio.run(j.huis_apparaten())


def test_huis_aan_dimmen_en_slot_vraagt_bevestiging(j, monkeypatch, tmp_path):
    (tmp_path / "s.env").write_text("HA_URL=http://ha.test:8123\nHA_TOKEN=abc\n")
    staten = [{"entity_id": "light.woonkamer", "state": "off", "attributes": {"friendly_name": "Woonkamer"}},
              {"entity_id": "light.keuken", "state": "on", "attributes": {"friendly_name": "Keuken", "brightness": 255}},
              {"entity_id": "lock.voordeur", "state": "locked", "attributes": {"friendly_name": "Voordeur"}}]
    gebeurd = []

    def handler(req: httpx.Request):
        if req.method == "GET":
            assert req.headers["authorization"] == "Bearer abc"
            return httpx.Response(200, json=staten)
        gebeurd.append((req.url.path, req.content))
        return httpx.Response(200, json=[])

    echt = httpx.AsyncClient
    monkeypatch.setattr(j.httpx, "AsyncClient", lambda **kw: echt(transport=httpx.MockTransport(handler), **kw))
    r = asyncio.run(j.huis_doe("dimmen", "woonkamer", helderheid_pct=30))
    assert r["ok"] and gebeurd[-1][0] == "/api/services/light/turn_on" and b'"brightness_pct":30' in gebeurd[-1][1]
    assert asyncio.run(j.huis_doe("uit", "keuken"))["gedaan"] == "light/turn_off"
    r = asyncio.run(j.huis_doe("openen", "voordeur"))
    assert "bevestigd=true" in r["fout"] and len(gebeurd) == 2
    assert asyncio.run(j.huis_doe("openen", "voordeur", bevestigd=True))["ok"]
    lijst = asyncio.run(j.huis_apparaten(zoek="keuken"))
    assert lijst["apparaten"][0]["helderheid_pct"] == 100


def test_weer_leest_open_meteo(j, monkeypatch):
    def handler(req: httpx.Request):
        if "geocoding" in req.url.host:
            return httpx.Response(200, json={"results": [{"name": "Hoofddorp", "latitude": 52.3, "longitude": 4.7}]})
        return httpx.Response(200, json={
            "current": {"temperature_2m": 6.1, "apparent_temperature": 3.0, "precipitation": 0.0, "weather_code": 3, "wind_speed_10m": 20},
            "daily": {"time": ["2026-12-09"], "weather_code": [61], "temperature_2m_max": [8], "temperature_2m_min": [3],
                      "precipitation_sum": [4.2], "precipitation_probability_max": [80], "wind_speed_10m_max": [30]}})
    echt = httpx.AsyncClient
    monkeypatch.setattr(j.httpx, "AsyncClient", lambda **kw: echt(transport=httpx.MockTransport(handler), **kw))
    r = asyncio.run(j.weer())
    assert r["plaats"] == "Hoofddorp" and r["dagen"][0]["weer"] == "lichte regen" and r["dagen"][0]["regenkans_pct"] == 80


def test_wensen_sluiten_op_trefwoord(j):
    import store
    store.wens_toevoegen("Weersverwachting voor morgen opvragen", "geen tool", "weertool")
    store.wens_toevoegen("Stemmen bekijken en wisselen", "recht", "recht aanzetten")
    assert store.wens_sluit(("weer",), "gebouwd") == 1
    assert [w["wens"] for w in store.wensen()] == ["Stemmen bekijken en wisselen"]


def test_slaapzin_zet_de_microfoon_uit_maar_stop_alleen_niet():
    """De pagina herkent 'stop met luisteren' zelf, zonder dat het model eraan te pas komt."""
    import re
    html = (Path(__file__).resolve().parents[1] / "server/static/index.html").read_text()
    bron = re.search(r"const SLAAP = /(.+?)/i;", html).group(1)
    slaap = re.compile(bron.replace("\\\\", "\\"), re.I)
    for zin in ("stop met luisteren", "ga slapen", "zet je microfoon uit", "oren dicht", "hou op met luisteren"):
        assert slaap.search(zin), zin
    for zin in ("stop", "hou op", "wacht even", "hoe staat de bot ervoor"):
        assert not slaap.search(zin), zin
    assert "ev.soort === 'stop_luisteren'" in html and "stopNaSpreken = true" in html


def test_stop_luisteren_stuurt_een_signaal_naar_de_pagina():
    import asyncio
    sys.modules.pop("brain", None)
    import brain
    events = []
    r = asyncio.run(brain.run_tool(None, "stop_luisteren", {}, emit=lambda e: _voeg_toe(events, e)))
    assert r["ok"] and events == [{"soort": "stop_luisteren"}]
    assert "fout" in asyncio.run(brain.run_tool(None, "stop_luisteren", {}))


async def _voeg_toe(lijst, ev):
    lijst.append(ev)


def test_wens_bewaken_meldt_gebouwd_en_wachten_op_mo(j, monkeypatch):
    import asyncio
    import store
    import zelf
    nr1 = store.wens_toevoegen("Lampen dimmen", "x", "y")["wens_nr"]
    nr2 = store.wens_toevoegen("Muziek starten", "x", "y")["wens_nr"]
    store.wens_issue(nr1, 11, "https://x/11")
    store.wens_issue(nr2, 12, "https://x/12")
    monkeypatch.setattr(zelf, "issue_staat", lambda n: {"staat": "closed", "labels": []} if n == 11
                        else {"staat": "open", "labels": ["jonas-wens", "mo-moet-iets"]})
    monkeypatch.setattr(j.asyncio, "sleep", _stop_na_een_ronde)
    with pytest.raises(_Klaar):
        asyncio.run(j.wensen_bewaken())
    assert store.wens(nr1)["status"] == "opgelost" and store.wens(nr2)["status"] == "wacht-op-mo"
    teksten = [m["tekst"] for m in store.open_meldingen()]
    assert "Wat je vroeg kan ik nu: Lampen dimmen." in teksten
    assert any("Muziek starten" in t and "jij eerst iets" in t for t in teksten)


class _Klaar(Exception):
    pass


async def _stop_na_een_ronde(_s):
    raise _Klaar
