"""De microfoon moet uit blijven als Mo hem uitzet, ook nadat de pagina zichzelf herlaadt.

Mo zette de microfoon uit en zag hem even later vanzelf weer aan staan: de pagina herlaadt
bij een nieuwe versie en begon daarna standaard te luisteren. Zijn keuze staat nu in localStorage.
"""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright  # noqa: E402

WORTEL = Path(__file__).resolve().parents[1]


def _vrije_poort() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def pagina_url():
    poort = _vrije_poort()
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "--app-dir", str(WORTEL / "tests"), "meetserver:app",
                          "--port", str(poort), "--log-level", "warning"], cwd=str(WORTEL))
    url = f"http://127.0.0.1:{poort}/"
    for _ in range(60):
        try:
            with socket.create_connection(("127.0.0.1", poort), 0.3):
                break
        except OSError:
            time.sleep(0.25)
    else:
        p.kill()
        pytest.skip("meetserver startte niet")
    yield url
    p.terminate()
    p.wait(timeout=10)


@pytest.fixture()
def bladzijde(pagina_url):
    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--mute-audio"])
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"chromium start niet: {type(e).__name__}")   # liever overslaan dan willekeurig rood
        ctx = b.new_context(permissions=["microphone"])
        pg = ctx.new_page()
        fouten = []
        pg.on("pageerror", lambda e: fouten.append(str(e)))
        pg.goto(pagina_url)
        pg.wait_for_function("window.Oor !== undefined && typeof zetLuisteren === 'function'", timeout=15000)
        yield pg, fouten, pagina_url
        b.close()


def test_microfoon_blijft_uit_na_herladen(bladzijde):
    pg, fouten, url = bladzijde
    pg.wait_for_function("listening === true", timeout=10000)

    pg.evaluate("document.querySelector('#mic').click()")          # Mo zet hem zelf uit
    assert pg.evaluate("listening") is False
    assert pg.evaluate("localStorage.getItem('jonas_luisteren')") == "0"
    assert pg.evaluate("document.querySelector('#start').style.display") == "none", "het tik-scherm mag de pagina niet blokkeren"
    assert pg.evaluate("document.querySelector('#t').disabled") is False          # typen moet gewoon kunnen

    pg.goto(url)                                                    # de pagina herlaadt bij een nieuwe versie
    pg.wait_for_function("typeof zetLuisteren === 'function'", timeout=15000)
    pg.wait_for_timeout(1200)
    assert pg.evaluate("listening") is False, "de microfoon ging na het herladen weer uit zichzelf aan"
    assert "Luisteren staat uit" in pg.evaluate("document.querySelector('#orbtxt').textContent + document.querySelector('#antwoord').textContent")
    assert pg.evaluate("document.querySelector('#start').style.display") == "none"

    pg.evaluate("document.querySelector('#mic').click()")           # en weer aan als Mo dat wil
    pg.wait_for_function("listening === true", timeout=10000)
    assert pg.evaluate("localStorage.getItem('jonas_luisteren')") == "1"

    pg.goto(url)
    pg.wait_for_function("typeof zetLuisteren === 'function'", timeout=15000)
    pg.wait_for_function("listening === true", timeout=10000)
    assert fouten == []


def test_foutmelding_van_de_server_komt_in_beeld(bladzijde):
    pg, fouten, url = bladzijde
    pg.wait_for_function("listening === true", timeout=10000)
    pg.wait_for_timeout(300)
    pg.evaluate("beurt = {resolve: () => {}}; opZin({soort: 'fout', tekst: 'Er ging iets mis: BadRequestError: kapot'})")
    assert "BadRequestError" in pg.evaluate("document.querySelector('#gehoord').textContent")
    assert fouten == []
