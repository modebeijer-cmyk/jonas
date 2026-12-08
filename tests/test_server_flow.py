"""Server end-to-end met een nepbridge en een neppe Claude."""
import asyncio
import importlib
import json
import pathlib
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))


@pytest.fixture
def srv(tmp_path, monkeypatch):
    monkeypatch.setenv("JONAS_DEV", "1")
    monkeypatch.setenv("JONAS_DB", str(tmp_path / "j.db"))
    monkeypatch.setenv("JONAS_SECRETS_FILE", str(tmp_path / "secrets.env"))
    monkeypatch.setenv("JONAS_SECRETS", str(tmp_path / "legacy.env"))
    monkeypatch.setenv("JONAS_TOKEN_FILE", str(tmp_path / "tok"))
    for m in ["store", "hub", "brain", "app"]:
        sys.modules.pop(m, None)
    import app
    importlib.reload(app)
    return app


def test_tokens_and_auth(srv, monkeypatch):
    c = TestClient(srv.app)
    assert c.get("/api/settings").json()["bridge_token"]
    monkeypatch.setattr(srv, "DEV", False)
    monkeypatch.setattr(srv, "ALLOWED", "mo@example.com")
    assert c.get("/api/health").status_code == 403
    assert c.get("/api/health", headers={"tailscale-user-login": "mo@example.com"}).status_code == 200
    assert c.get("/api/health", headers={"tailscale-user-login": "iemand@else.com"}).status_code == 403


def test_bridge_needs_token(srv):
    c = TestClient(srv.app)
    with pytest.raises(Exception):
        with c.websocket_connect("/bridge", headers={"authorization": "Bearer fout"}):
            pass


def test_secrets_are_masked(srv):
    c = TestClient(srv.app)
    c.post("/api/settings", json={"ANTHROPIC_API_KEY": "sk-ant-geheim1234"})
    s = c.get("/api/settings").json()["sleutels"]
    assert s["ANTHROPIC_API_KEY"] == "…1234" and "geheim" not in json.dumps(s)


def test_noodstop_phrase_required(srv):
    c = TestClient(srv.app)
    assert c.post("/api/noodstop/opheffen", json={"bot": "x", "zin": "ja hoor"}).status_code == 400


def test_brain_tool_loop(srv):
    import brain

    calls = []

    class FakeHub:
        async def call(self, op, **a):
            calls.append((op, a))
            return {"bots": "ok"}

    def msg(blocks, stop):
        return SimpleNamespace(content=blocks, stop_reason=stop, usage=SimpleNamespace(input_tokens=10, output_tokens=5))

    replies = iter([
        msg([SimpleNamespace(type="tool_use", id="t1", name="overzicht", input={})], "tool_use"),
        msg([SimpleNamespace(type="text", text="Alles draait, Mo.")], "end_turn"),
    ])

    class FakeClient:
        class messages:
            @staticmethod
            async def create(**kw):
                return next(replies)

    events = []

    async def emit(e):
        events.append(e)

    hist = []
    out = asyncio.run(brain.beurt(FakeClient, FakeHub(), hist, "status?", emit))
    assert out == "Alles draait, Mo." and calls == [("overview", {})]
    assert events == [{"soort": "tool", "naam": "overzicht"}]


def test_beurt_herstelt_kapotte_geschiedenis(srv):
    import brain
    seen = {}

    class FakeClient:
        class messages:
            @staticmethod
            async def create(**kw):
                seen["messages"] = list(kw["messages"])
                return SimpleNamespace(content=[SimpleNamespace(type="text", text="Hallo Mo.")], stop_reason="end_turn",
                                       usage=SimpleNamespace(input_tokens=1, output_tokens=1))

    async def emit(e):
        pass

    kapot = [{"role": "assistant", "content": [SimpleNamespace(type="thinking", thinking="x", signature="s")]},
             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "weg", "content": "x"}]},
             {"role": "user", "content": "eerste vraag"}, {"role": "assistant", "content": "eerste antwoord"}]
    out = asyncio.run(brain.beurt(FakeClient, None, kapot, "hoi", emit))
    assert out == "Hallo Mo."
    assert [m["role"] for m in seen["messages"]] == ["user", "assistant", "user"]
    assert all(isinstance(m["content"], str) for m in seen["messages"])
    assert kapot[-2:] == [{"role": "user", "content": "hoi"}, {"role": "assistant", "content": "Hallo Mo."}]


def test_model_cannot_reset_noodstop(srv):
    import brain
    assert "reset_noodstop" not in brain.ROUTES.values()
    assert all("noodstop" not in t["name"] or t["name"] == "noodstop_alles" for t in brain.TOOLS)


def test_tts_needs_voice_setup(srv):
    c = TestClient(srv.app)
    assert c.post("/api/tts", json={"text": "hallo"}).status_code == 404


def test_tts_calls_elevenlabs(srv, monkeypatch):
    c = TestClient(srv.app)
    c.post("/api/settings", json={"ELEVENLABS_API_KEY": "k1234567", "ELEVENLABS_VOICE_ID": "voice1"})
    seen = {}

    class R:
        status_code = 200
        content = b"MP3"
        text = ""

    class FakeHTTP:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, url, headers, json):
            seen.update(url=url, key=headers["xi-api-key"], tekst=json["text"])
            return R()

    monkeypatch.setattr(srv.httpx, "AsyncClient", FakeHTTP)
    r = c.post("/api/tts", json={"text": "Goedemiddag"})
    assert r.status_code == 200 and r.content == b"MP3"
    assert seen["url"].endswith("/voice1") and seen["tekst"] == "Goedemiddag"


def test_geheugen_import_en_zoeken(tmp_path, monkeypatch):
    import json
    import sys
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent / "server"))
    import memory
    monkeypatch.setattr(memory, "DB", str(tmp_path / "g.db"))
    export = [{"name": "Trench bot limieten", "created_at": "2026-11-29",
               "chat_messages": [{"sender": "human", "text": "Zet de stop loss op 15 procent"},
                                 {"sender": "assistant", "text": "Gedaan, stop loss staat nu op 15 procent"}]}]
    assert memory.importeer_export(json.dumps(export).encode())["gesprekken"] == 1
    hits = memory.zoek("stop loss trench")
    assert hits and hits[0]["bron"] == "claude.ai"
    memory.onthoud("Hetzner verifieren vanavond", "todo")
    assert any(h["bron"] == "notitie" for h in memory.zoek("hetzner"))
    assert memory.aantal() == 1


def test_ask_endpoint_en_pwa(srv, monkeypatch):
    c = TestClient(srv.app)

    async def nep(client, hub, history, text, emit, creds=None, **kw):
        history.append({"role": "user", "content": text})
        return "Het staat goed."

    monkeypatch.setattr(srv.brain, "beurt", nep)
    monkeypatch.setattr(srv, "client", lambda: object())
    r = c.post("/api/ask", json={"text": "Hoe staat de trench bot ervoor?", "onderwerp": "trench"})
    assert r.status_code == 200 and r.json()["antwoord"] == "Het staat goed."
    assert c.post("/api/ask", json={"text": " "}).status_code == 400
    assert c.get("/static/manifest.webmanifest").status_code == 200
    assert c.get("/static/icon-180.png").status_code == 200


def _msg(blocks, stop):
    return SimpleNamespace(content=blocks, stop_reason=stop, usage=SimpleNamespace(input_tokens=10, output_tokens=5))


def test_webzoeken_meegegeven_en_pause_turn(srv):
    import brain
    brain._zoek_uit_tot = 0.0
    seen = []
    replies = iter([
        _msg([SimpleNamespace(type="server_tool_use", id="s1", name="web_search", input={"query": "x"})], "pause_turn"),
        _msg([SimpleNamespace(type="text", text="Het is 12 graden, Mo.")], "end_turn"),
    ])

    class FakeClient:
        class messages:
            @staticmethod
            async def create(**kw):
                seen.append(kw["tools"])
                return next(replies)

    events = []

    async def emit(e):
        events.append(e)

    out = asyncio.run(brain.beurt(FakeClient, object(), [], "wat voor weer is het?", emit))
    assert out == "Het is 12 graden, Mo."
    assert all(any(t.get("name") == "web_search" for t in tools) for tools in seen) and len(seen) == 2
    assert {"soort": "tool", "naam": "web_search"} in events


def test_webzoeken_geweigerd_valt_terug_en_komt_op_wensenlijst(srv):
    import brain
    import store
    brain._zoek_uit_tot = 0.0
    seen = []

    class FakeClient:
        class messages:
            @staticmethod
            async def create(**kw):
                seen.append(kw["tools"])
                if any(t.get("name") == "web_search" for t in kw["tools"]):
                    raise RuntimeError("web_search_20250305 is not enabled for this organization")
                return _msg([SimpleNamespace(type="text", text="Dat weet ik niet, Mo.")], "end_turn")

    async def emit(e):
        pass

    out = asyncio.run(brain.beurt(FakeClient, object(), [], "nieuws?", emit))
    assert out == "Dat weet ik niet, Mo."
    assert len(seen) == 2 and not any(t.get("name") == "web_search" for t in seen[1])
    assert any("web doorzoeken" in w["wens"] for w in store.wensen())
    asyncio.run(brain.beurt(FakeClient, object(), [], "nog eens?", emit))   # binnen het uur: niet opnieuw proberen
    assert len(seen) == 3 and not any(t.get("name") == "web_search" for t in seen[2])
    brain._zoek_uit_tot = 0.0


def test_zinnen_knipt_stromende_tekst():
    import asyncio as aio
    import brain
    uit = []

    async def pak(zin, nr):
        uit.append((nr, zin))

    async def loop():
        z = brain.Zinnen(pak)
        for stuk in ["Ik kijk ", "even, Mo. De bot ", "staat stil!", " Wil je dat ik hem start?"]:
            await z.voed(stuk)
        await z.rest()

    aio.run(loop())
    assert [x[1] for x in uit] == ["Ik kijk even, Mo.", "De bot staat stil!", "Wil je dat ik hem start?"]
    assert [x[0] for x in uit] == [1, 2, 3]


def test_streamende_beurt_geeft_zinnen_door(srv):
    import brain
    gezegd = []

    class FakeStroom:
        def __init__(self, tekst):
            self.tekst = tekst

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def __aiter__(self):
            async def gen():
                for stuk in self.tekst.split(" "):
                    yield SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="text_delta", text=stuk + " "))
            return gen()

        async def get_final_message(self):
            return _msg([SimpleNamespace(type="text", text=self.tekst)], "end_turn")

    class FakeClient:
        class messages:
            @staticmethod
            def stream(**kw):
                return FakeStroom("Alles draait, Mo. Verder niets te melden.")

            @staticmethod
            async def create(**kw):
                raise AssertionError("moet streamen")

    async def emit(e):
        pass

    async def zin(t, nr):
        gezegd.append(t)

    out = asyncio.run(brain.beurt(FakeClient, object(), [], "status?", emit, on_zin=zin))
    assert gezegd == ["Alles draait, Mo.", "Verder niets te melden."]
    assert out == "Alles draait, Mo. Verder niets te melden."


def test_beelden_gaan_als_plaatje_mee(srv):
    import brain
    gezien = {}

    class FakeClient:
        class messages:
            @staticmethod
            async def create(**kw):
                gezien["inhoud"] = kw["messages"][-1]["content"]
                return _msg([SimpleNamespace(type="text", text="Ik zie een grafiek.")], "end_turn")

    async def emit(e):
        pass

    asyncio.run(brain.beurt(FakeClient, object(), [], "wat zie je?", emit, beelden=[{"type": "image/jpeg", "data": "QUJD"}]))
    soorten = [b["type"] for b in gezien["inhoud"]]
    assert soorten == ["image", "text"]


def test_todo_lijst_noemt_elk_punt_met_staat(srv, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "")
    c = TestClient(srv.app)
    r = c.get("/api/todo")
    assert r.status_code == 200
    d = r.json()
    assert [p["nr"] for p in d["punten"]] == [1, 2, 3, 4, 5, 6, 7]
    assert all(p["staat"] in ("klaar", "open") and p["knop"] and p["detail"] for p in d["punten"])
    assert d["open"] == sum(1 for p in d["punten"] if p["staat"] != "klaar")
    woonplaats = d["punten"][0]
    assert woonplaats["staat"] == "open" and woonplaats["doel"] == "#k7"
    srv.write_secrets({"THUIS_PLAATS": "Hoofddorp"})
    assert c.get("/api/todo").json()["punten"][0]["staat"] == "klaar"


def test_wens_knop_stuurt_naar_claude_en_toont_de_link(srv, monkeypatch):
    import brain
    import store
    c = TestClient(srv.app)
    nr = store.wens_toevoegen("Lampen dimmen", "geen koppeling", "Home Assistant")["wens_nr"]
    assert c.get("/api/wensenlijst").json()["wensen"][0]["status"] == "open"

    async def nep(n):
        store.wens_issue(n, 12, "https://github.com/x/jonas/issues/12")
        return {"verstuurd": True, "link": "https://github.com/x/jonas/issues/12"}
    monkeypatch.setattr(brain, "_wens_naar_claude", nep)
    assert c.post(f"/api/wensen/{nr}/naar-claude").json()["verstuurd"]
    w = c.get("/api/wensenlijst").json()
    assert w["wensen"][0]["status"] == "verstuurd" and w["aantal"] == 0

    async def stuk(n):
        return {"fout": "het GitHub-token mag geen issues aanmaken"}
    monkeypatch.setattr(brain, "_wens_naar_claude", stuk)
    nr2 = store.wens_toevoegen("Iets anders", "x", "y")["wens_nr"]
    r = c.post(f"/api/wensen/{nr2}/naar-claude")
    assert r.status_code == 409 and "issues aanmaken" in r.json()["detail"]
    c.post(f"/api/wensen/{nr2}/afwijzen")
    assert [x["wens"] for x in c.get("/api/wensenlijst").json()["wensen"]] == ["Lampen dimmen"]


def test_systeemtekst_en_gereedschap_staan_vast_tijdens_een_beurt(srv, monkeypatch):
    """De tijd in de systeemtekst en een nieuwe les mogen een lopende beurt niet breken:
    anders klopt de handtekening van een denkblok niet meer en weigert het model alles."""
    import asyncio
    import brain
    import store

    class Blok:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    class Usage:
        input_tokens = output_tokens = 1

    gezien = []

    class Nep:
        class messages:
            @staticmethod
            async def create(**kw):
                gezien.append((kw["system"], len(kw["tools"])))
                store.les_toevoegen("tussendoor geleerd")        # verandert de systeemtekst
                brain.nu_tekst = lambda: "\n\nVandaag is het een andere minuut."
                if len(gezien) == 1:
                    return Blok(content=[Blok(type="tool_use", id="t1", name="lessen", input={}),
                                         Blok(type="thinking", thinking="x")],
                                stop_reason="tool_use", usage=Usage())
                return Blok(content=[Blok(type="text", text="klaar")], stop_reason="end_turn", usage=Usage())

    echt = brain.nu_tekst
    try:
        uit = asyncio.run(brain.beurt(Nep(), None, [], "doe iets", lambda e: _niets()))
    finally:
        brain.nu_tekst = echt
    assert uit == "klaar"
    assert len(gezien) == 2 and gezien[0] == gezien[1]           # zelfde systeemtekst, zelfde gereedschap


async def _niets(*a, **kw):
    return None


def test_denkblok_met_oude_handtekening_wordt_weggehaald_en_opnieuw_geprobeerd(srv):
    import asyncio
    import brain

    class Usage:
        input_tokens = output_tokens = 1

    class Blok:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    pogingen = []

    class Nep:
        class messages:
            @staticmethod
            async def create(**kw):
                pogingen.append(kw["messages"])
                if len(pogingen) == 1:
                    raise RuntimeError("Error code: 400 - Invalid `signature` in `thinking` block. "
                                       "The block is bound to a different conversation.")
                return Blok(content=[Blok(type="text", text="gelukt")], stop_reason="end_turn", usage=Usage())

    local = [{"role": "user", "content": "hoi"},
             {"role": "assistant", "content": [{"type": "thinking", "thinking": "x"}, {"type": "text", "text": "ja"}]},
             {"role": "user", "content": "ga door"}]
    resp = asyncio.run(brain._vraag_model(Nep(), local))
    assert resp.content[0].text == "gelukt"
    assert any(b.get("type") == "thinking" for b in pogingen[0][1]["content"])
    assert all(b.get("type") != "thinking" for b in pogingen[1][1]["content"])


def test_bezig_meldt_een_lopend_gesprek(srv):
    """De uitrol vraagt dit: herstarten tijdens een beurt liet Jonas midden in zijn antwoord afbreken."""
    import app
    c = TestClient(srv.app)
    assert c.get("/api/bezig").json()["bezig"] is False
    app._bezig["beurten"] = 1
    assert c.get("/api/bezig").json() == {"bezig": True, "beurten": 1}
    app._bezig["beurten"] = 0
    app._bezig["laatst"] = __import__("time").time()
    assert c.get("/api/bezig").json()["bezig"] is True          # net klaar telt ook nog even
    app._bezig["laatst"] = 0.0
    assert c.get("/api/bezig").json()["bezig"] is False
