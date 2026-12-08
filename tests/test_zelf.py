"""Zelf-aanpassing: alleen via een voorstel, getest, met goedkeuring van Mo in een latere beurt."""
import importlib
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.environ.get("JONAS_ZELF_BINNEN") == "1", reason="niet binnen een zelf-test")


def sh(*a, cwd=None):
    subprocess.run(a, cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))


@pytest.fixture
def zelf(tmp_path, monkeypatch):
    bron = tmp_path / "bron"
    shutil.copytree(ROOT, bron, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", "*.db"))
    sh("git", "init", "-q", "-b", "main", cwd=bron)
    sh("git", "add", "-A", cwd=bron)
    sh("git", "commit", "-q", "-m", "start", cwd=bron)
    kaal = tmp_path / "origin.git"
    sh("git", "clone", "-q", "--bare", str(bron), str(kaal))
    monkeypatch.setenv("JONAS_REPO", str(kaal))
    monkeypatch.setenv("JONAS_WERK", str(tmp_path / "werk"))
    monkeypatch.setenv("JONAS_ZELF_LOG", str(tmp_path / "log"))
    monkeypatch.setenv("JONAS_ZELF_STAAT", str(tmp_path / "staat.json"))
    monkeypatch.setenv("JONAS_SECRETS_FILE", str(tmp_path / "s.env"))
    monkeypatch.setenv("JONAS_LIVE_REPO", str(bron))
    monkeypatch.setenv("GITHUB_TOKEN", "")
    sys.path.insert(0, str(ROOT / "server"))
    sys.modules.pop("zelf", None)
    import zelf as z
    importlib.reload(z)
    z.kaal = kaal
    return z


def test_beschermde_en_geheime_bestanden(zelf):
    zelf.start("test")
    for pad in ("bridge/guard.py", "deploy/update.sh", "server/zelf.py", "tests/test_zelf.py"):
        with pytest.raises(RuntimeError, match="beschermd"):
            zelf.wijzig(pad, "a", "b")
    with pytest.raises(RuntimeError):
        zelf.lees("../etc/passwd")
    with pytest.raises(RuntimeError, match="afgeschermd"):
        zelf.lees("bridge/bridge.json")


def test_wijzig_eist_precies_een_treffer(zelf):
    zelf.start("test")
    with pytest.raises(RuntimeError, match="keer"):
        zelf.wijzig("server/static/index.html", "let", "lat")
    with pytest.raises(RuntimeError, match="gelijk"):
        zelf.wijzig("server/static/index.html", "<title>Jonas</title>", "<title>Jonas</title>")


def test_volledige_keten_zelf_live(zelf):
    """Mo wil niet meer bij elke aanpassing gevraagd worden: groene tests zijn genoeg, de uitrol draait zelf terug."""
    zelf.start("titel aanpassen")
    zelf.zet_beurt("verander de titel")
    zelf.wijzig("server/static/index.html", "<title>Jonas</title>", "<title>Jonas assistent</title>")
    r = zelf.leg_voor("titel aangepast")
    assert r["getest"]["alles_goed"], r["getest"]
    sha = r["sha"]
    # geen GitHub-sleutel: dan lukt live zetten niet
    with pytest.raises(RuntimeError, match="GitHub"):
        zelf.zet_live(sha)
    os.environ["GITHUB_TOKEN"] = "testtoken"
    try:
        out = zelf.zet_live(sha)
    finally:
        os.environ["GITHUB_TOKEN"] = ""
    assert out["live"]
    # --git-dir in plaats van cwd: met safe.bareRepository=explicit (zoals op de CI-runner) weigert git anders de kale repo
    log = subprocess.run(["git", "--git-dir", str(zelf.kaal), "log", "--format=%s", "-n", "1", "main"],
                         capture_output=True, text=True).stdout
    assert log.startswith("Jonas: titel aangepast")
    # terugdraaien kan alleen op verzoek
    zelf.zet_beurt("wat is de tijd")
    with pytest.raises(RuntimeError, match="uitdrukkelijk"):
        zelf.terugdraaien()
    os.environ["GITHUB_TOKEN"] = "testtoken"
    try:
        zelf.zet_beurt("draai dat maar terug")
        t = zelf.terugdraaien()
    finally:
        os.environ["GITHUB_TOKEN"] = ""
    assert "titel aangepast" in t["teruggedraaid"]


def test_kapotte_wijziging_gaat_niet_live(zelf):
    zelf.start("kapot")
    zelf.zet_beurt("maak iets kapot")
    zelf.wijzig("server/brain.py", "import asyncio\n", "import asyncio\nthis is not python\n")
    r = zelf.leg_voor("kapot")
    assert not r["getest"]["alles_goed"]
    zelf.zet_beurt("ja zet live")
    os.environ["GITHUB_TOKEN"] = "testtoken"
    try:
        with pytest.raises(RuntimeError, match="tests"):
            zelf.zet_live(r["sha"])
    finally:
        os.environ["GITHUB_TOKEN"] = ""


def test_gereedschappen_bereikbaar_via_brein(zelf, tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setenv("JONAS_DB", str(tmp_path / "j.db"))
    sys.modules.pop("store", None); sys.modules.pop("brain", None)
    import brain
    assert {"jonas_start", "jonas_leg_voor", "jonas_zet_live", "jonas_terugdraaien"} <= {t["name"] for t in brain.TOOLS}
    out = asyncio.run(brain.run_tool(None, "jonas_status", {}))
    assert "github_token" in out
    out = asyncio.run(brain.run_tool(None, "jonas_wijzig", {"pad": "bridge/guard.py", "oud": "a", "nieuw": "b"}))
    assert "fout" in out


def test_stemkeuze_alleen_stem_instellingen(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setenv("JONAS_SECRETS_FILE", str(tmp_path / "s.env"))
    monkeypatch.setenv("JONAS_SECRETS", str(tmp_path / "l.env"))
    (tmp_path / "s.env").write_text("ELEVENLABS_API_KEY=geheim\nELEVENLABS_VOICE_ID=oud123\n")
    sys.path.insert(0, str(ROOT / "server"))
    sys.modules.pop("stemkeuze", None)
    import stemkeuze
    importlib.reload(stemkeuze)
    aanroepen = []

    async def nep(methode, pad, **kw):
        aanroepen.append((methode, pad))
        if pad == "/v1/shared-voices":
            return {"voices": [{"name": "Daan", "voice_id": "nl1", "public_owner_id": "o1", "language": "nl", "gender": "male"}]}
        return {"voice_id": "nl1"}
    monkeypatch.setattr(stemkeuze, "_api", nep)
    z = asyncio.run(stemkeuze.zoeken("rustig"))
    assert z["stemmen"][0]["voice_id"] == "nl1"
    out = asyncio.run(stemkeuze.kiezen("nl1", "eleven_flash_v2_5"))
    assert out["vorige_stem_id"] == "oud123"
    tekst = (tmp_path / "s.env").read_text()
    assert "ELEVENLABS_VOICE_ID=nl1" in tekst and "ELEVENLABS_API_KEY=geheim" in tekst and "ELEVENLABS_MODEL=eleven_flash_v2_5" in tekst
    with pytest.raises(RuntimeError):
        asyncio.run(stemkeuze.kiezen("../../x"))
    with pytest.raises(RuntimeError):
        asyncio.run(stemkeuze.kiezen("nl1", "onbekend_model"))
    with pytest.raises(RuntimeError):
        stemkeuze._zet("ELEVENLABS_API_KEY", "x")


def test_wensenlijst_en_lessen(tmp_path, monkeypatch):
    monkeypatch.setenv("JONAS_DB", str(tmp_path / "j.db"))
    sys.path.insert(0, str(ROOT / "server"))
    sys.modules.pop("store", None)
    import store
    importlib.reload(store)
    a = store.wens_toevoegen("Stem aanpassen naar Nederlands", "geen gereedschap", "ElevenLabs-rechten")
    b = store.wens_toevoegen("stem aanpassen naar nederlands", "x", "y")
    assert b["al_op_de_lijst"] and store.wensen()[0]["aantal"] == 2
    assert "Stem aanpassen" in store.wensen_markdown()
    store.wens_status(a["wens_nr"], "opgelost")
    assert not store.wensen()
    l = store.les_toevoegen("Mo wil korte antwoorden")
    assert "korte antwoorden" in store.lessen_tekst()
    assert store.les_toevoegen("mo wil korte antwoorden")["les"] == "stond er al"
    store.les_vergeten(l["les_nr"])
    assert store.lessen_tekst() == ""


def test_wens_gaat_pas_na_toestemming_naar_claude(tmp_path, monkeypatch):
    """kan_nog_niet zet hem op de lijst; pas wens_naar_claude maakt er een issue van."""
    import asyncio
    monkeypatch.setenv("JONAS_DB", str(tmp_path / "j.db"))
    for m in ("store", "zelf", "brain"):
        sys.modules.pop(m, None)
    import brain
    import store
    import zelf
    gemaakt = []
    monkeypatch.setattr(zelf, "maak_issue", lambda t, b, labels=None: (gemaakt.append((t, b)) or {"nummer": 7, "link": "https://x/7"}))
    r = asyncio.run(brain.run_local("kan_nog_niet", {"wens": "Lampen dimmen", "reden": "geen koppeling", "nodig": "Home Assistant"}, lambda: ("", "")))
    nr = r["wens_nr"]
    assert gemaakt == [] and store.wens(nr)["status"] == "open"       # nog niets verstuurd zonder Mo's ja

    uit = asyncio.run(brain.run_local("wens_naar_claude", {"nr": nr}, lambda: ("", "")))
    assert uit["verstuurd"] and uit["link"] == "https://x/7"
    assert gemaakt[0][0] == "Jonas kan nog niet: Lampen dimmen" and "@claude" in gemaakt[0][1]
    assert store.wens(nr)["status"] == "verstuurd" and store.wens(nr)["issue"] == 7
    assert asyncio.run(brain.run_local("wens_naar_claude", {"nr": nr}, lambda: ("", "")))["al_verstuurd"]
    assert len(gemaakt) == 1                                          # geen tweede issue voor dezelfde wens

    monkeypatch.setattr(zelf, "maak_issue", lambda t, b, labels=None: {"fout": "het GitHub-token mag geen issues aanmaken"})
    nr2 = asyncio.run(brain.run_local("kan_nog_niet", {"wens": "Iets anders", "reden": "x", "nodig": "y"}, lambda: ("", "")))["wens_nr"]
    assert "issues aanmaken" in asyncio.run(brain.run_local("wens_naar_claude", {"nr": nr2}, lambda: ("", "")))["fout"]
    assert "bestaat niet" in asyncio.run(brain.run_local("wens_naar_claude", {"nr": 999}, lambda: ("", "")))["fout"]
