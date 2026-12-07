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


def test_volledige_keten_en_goedkeuring(zelf):
    zelf.start("titel aanpassen")
    zelf.zet_beurt("verander de titel")
    zelf.wijzig("server/static/index.html", "<title>Jonas</title>", "<title>Jonas assistent</title>")
    r = zelf.leg_voor("titel aangepast")
    assert r["getest"]["alles_goed"], r["getest"]
    sha = r["sha"]
    # in dezelfde beurt kan het niet live
    with pytest.raises(RuntimeError, match="dezelfde beurt"):
        zelf.zet_live(sha)
    # volgende beurt, geen goedkeuring
    zelf.zet_beurt("hm, ik weet het niet")
    with pytest.raises(RuntimeError, match="goedkeuring"):
        zelf.zet_live(sha)
    zelf.zet_beurt("nee wacht even")
    with pytest.raises(RuntimeError, match="goedkeuring"):
        zelf.zet_live(sha)
    # goedkeuring maar geen GitHub-sleutel
    zelf.zet_beurt("ja, zet maar live")
    with pytest.raises(RuntimeError, match="GitHub"):
        zelf.zet_live(sha)
    os.environ["GITHUB_TOKEN"] = "testtoken"
    try:
        out = zelf.zet_live(sha)
    finally:
        os.environ["GITHUB_TOKEN"] = ""
    assert out["live"]
    log = subprocess.run(["git", "log", "--format=%s", "-n", "1", "main"], cwd=zelf.kaal, capture_output=True, text=True).stdout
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


def test_kapotte_wijziging_wordt_niet_goedgekeurd(zelf):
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
