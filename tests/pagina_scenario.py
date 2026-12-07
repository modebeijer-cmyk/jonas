"""Doorloopt de echte pagina met nagebootste spraak: wekwoord, half afgemaakte zinnen, afsluiten, tik.

Handmatig draaien (niet in pytest: hiervoor is Chromium nodig):
    python3 -m uvicorn --app-dir tests meetserver:app --port 8099 &
    python3 tests/pagina_scenario.py        # gesprekstappen
    python3 tests/pagina_meting.py          # tijd tot het eerste woord
"""
import asyncio
import json

from playwright.async_api import async_playwright


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
        ctx = await b.new_context(permissions=["microphone"])
        pg = await ctx.new_page()
        fouten = []
        pg.on("pageerror", lambda e: fouten.append(str(e)))
        await pg.goto("http://localhost:8099/")
        await pg.wait_for_timeout(1000)
        await pg.evaluate("""() => {
          window.__uit = []; window.__sttRij = [];
          Oor.stop(); Oor.kanSpelen = () => false; Oor.ding = () => {};
          document.querySelector('#start').style.display = 'none';
          const echteFetch = window.fetch;
          window.fetch = (url, opt) => {
            if (String(url).includes('/api/stt')) return Promise.resolve(new Response(JSON.stringify({tekst: window.__sttRij.shift() || '', seconden: 1}), {headers: {'content-type': 'application/json'}}));
            return echteFetch(url, opt);
          };
          window.__gestuurd = [];
          const echt = window.vraag;
          window.vraag = (cmd, getypt) => { window.__gestuurd.push(cmd); return Promise.resolve(); };
        }""")

        await pg.evaluate("async () => { await zetLuisteren(true); Oor.stop(); Oor.kanSpelen = () => false; }")
        await pg.wait_for_timeout(500)

        async def zeg(tekst, wacht=300):
            await pg.evaluate("""async (t) => { window.__sttRij.push(t); await Oor.onUiting(new Blob([new Uint8Array(4000)]), 1.0); }""", tekst)
            await pg.wait_for_timeout(wacht)

        uit = {}
        # 1. zonder wekwoord: niets
        await zeg("hoe staat de bot ervoor")
        uit["zonder_wekwoord"] = await pg.evaluate("window.__gestuurd.slice()")
        # 2. met wekwoord
        await zeg("Jonas, hoe staat de Solana-bot ervoor")
        uit["met_wekwoord"] = await pg.evaluate("window.__gestuurd.slice()")
        # 3. half afgemaakte zin wordt samengevoegd
        await pg.evaluate("window.__gestuurd = []; gesprekTot = Date.now() + 90000;")
        await zeg("kijk eens naar de limiet van de trench bot en", 200)
        tussen = await pg.evaluate("window.__gestuurd.slice()")
        await zeg("zet die op vijf procent", 1800)
        uit["half_afgemaakt"] = {"direct_verstuurd": tussen, "na_vervolg": await pg.evaluate("window.__gestuurd.slice()")}
        # 4. afsluiten
        await pg.evaluate("window.__gestuurd = []; gesprekTot = Date.now() + 90000;")
        await zeg("bedankt", 400)
        uit["afsluiten"] = {"gestuurd": await pg.evaluate("window.__gestuurd.slice()"), "gesprek_open": await pg.evaluate("Date.now() < gesprekTot")}
        # 5. "bedankt, en hoe staat de bot" is een nieuwe vraag
        await pg.evaluate("window.__gestuurd = []; gesprekTot = Date.now() + 90000;")
        await zeg("bedankt, en hoe staat de Autozoeker ervoor", 1800)
        uit["afsluiter_met_vraag"] = await pg.evaluate("window.__gestuurd.slice()")
        # 6. tik op de bol opent het gesprek
        await pg.evaluate("gesprekTot = 0; window.__gestuurd = [];")
        await pg.evaluate("document.querySelector('#orbwrap').click()")
        await pg.wait_for_timeout(200)
        uit["tik_opent_gesprek"] = await pg.evaluate("Date.now() < gesprekTot")
        # 7. stil zijn
        await pg.evaluate("window.__gestuurd = []; gesprekTot = Date.now() + 90000;")
        await zeg("stop even", 300)
        uit["stop_even"] = await pg.evaluate("window.__gestuurd.slice()")
        uit["fouten"] = fouten[:5]
        print(json.dumps(uit, ensure_ascii=False, indent=1))
        await b.close()

asyncio.run(main())
