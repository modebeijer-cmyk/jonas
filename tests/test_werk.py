"""De werkplaats van Jonas: code draaien, rapporten, achtergrondtaken."""
import asyncio
import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))


@pytest.fixture()
def w(tmp_path, monkeypatch):
    monkeypatch.setenv("JONAS_WERK", str(tmp_path / "werk"))
    monkeypatch.setenv("JONAS_DB", str(tmp_path / "j.db"))
    for m in ("werk", "store", "taken"):
        sys.modules.pop(m, None)
    import werk
    return importlib.reload(werk)


def test_python_rekent_en_shell_werkt(w):
    r = w.python_uit({"code": "print(sum(range(10)))"})
    assert r["code"] == 0 and r["uit"].strip() == "45"
    assert w.shell({"commando": "echo hallo"})["uit"].strip() == "hallo"


def test_systeemdingen_en_geheimen_worden_geweigerd(w):
    for cmd in ["sudo rm -rf /", "cat /var/lib/jonas/secrets.env", "systemctl restart jonas.service",
                "ssh root@server", "cat /etc/jonas/secrets.env"]:
        assert "fout" in w.shell({"commando": cmd}), cmd
    assert "fout" in w.python_uit({"code": "open('/var/lib/jonas/secrets.env').read()"})


def test_pad_blijft_in_de_werkmap(w):
    w.schrijf({"pad": "sub/a.txt", "inhoud": "hoi"})
    assert w.lees({"pad": "sub/a.txt"})["tekst"] == "hoi"
    with pytest.raises(ValueError):
        w.schrijf({"pad": "../../weg.txt", "inhoud": "x"})


def test_rapport_komt_op_de_lijst_en_is_te_lezen(w):
    r = w.rapport({"titel": "Analyse Solana-bot", "markdown": "Resultaat: matig."})
    assert r["link"].startswith("/werk/rapport/")
    lijst = w.rapporten()["rapporten"]
    assert lijst and lijst[0]["titel"] == "Analyse Solana-bot"
    assert "matig" in w.rapport_tekst(lijst[0]["naam"])
    with pytest.raises(Exception):
        w.rapport_tekst("../../../etc/passwd")


def test_achtergrondtaak_meldt_zich_als_hij_klaar_is(w, monkeypatch):
    import store
    import taken
    importlib.reload(taken)

    async def nep_beurt(client, hub, history, text, emit, creds, max_steps=26, **kw):
        assert "Achtergrondtaak" in text
        return "De analyse is klaar, Mo."

    import brain
    monkeypatch.setattr(brain, "beurt", nep_beurt)
    taken.configureer(lambda: object(), object(), lambda: ("", ""))

    async def loop():
        r = taken.start({"titel": "analyse", "opdracht": "doe iets"})
        assert r["taak_id"]
        await asyncio.gather(*[t["taak"] for t in taken.TAKEN.values()])
        return r["taak_id"]

    tid = asyncio.run(loop())
    assert taken.TAKEN[tid]["status"] == "klaar"
    assert any("De analyse is klaar" in m["tekst"] for m in store.open_meldingen())


def test_kosten_melden_bij_een_grens(w):
    import store
    store.add_usage("m", 20_000_000, 2_000_000)      # ruim boven de eerste grenzen
    eerste = store.kosten_controle()
    assert eerste and "euro" in eerste[0]
    assert store.kosten_controle() == []              # niet twee keer melden


def test_uitrol_terugdraaien_wordt_gemeld(tmp_path, monkeypatch):
    """Draait de uitrol een kapotte versie terug, dan hoort Mo dat van Jonas."""
    import importlib
    import json
    import sys
    monkeypatch.setenv("JONAS_DEV", "1")
    monkeypatch.setenv("JONAS_DB", str(tmp_path / "j.db"))
    monkeypatch.setenv("JONAS_SECRETS_FILE", str(tmp_path / "s.env"))
    monkeypatch.setenv("JONAS_TOKEN_FILE", str(tmp_path / "tok"))
    u = tmp_path / "uitrol.json"
    u.write_text(json.dumps({"tijd": "2026-12-07T22:00:00+01:00", "status": "teruggedraaid", "versie": "abc1234567", "vorige": "def"}))
    monkeypatch.setenv("JONAS_UITROL", str(u))
    for m in ["store", "hub", "brain", "app", "werk", "taken"]:
        sys.modules.pop(m, None)
    import app
    importlib.reload(app)
    from fastapi.testclient import TestClient
    import store
    with TestClient(app.app) as c:
        assert c.get("/api/leeft").json()["ok"] is True
        assert c.get("/api/health").json()["uitrol"]["status"] == "teruggedraaid"
    m = store.open_meldingen()
    assert any("startte niet goed op" in x["tekst"] for x in m)
