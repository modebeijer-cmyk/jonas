"""Controleert dat onderbreken de rest van het antwoord echt stil legt (zie pagina_scenario.py)."""
import asyncio, json
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required","--mute-audio"])
        pg = await (await b.new_context()).new_page()
        f=[]; pg.on("pageerror", lambda e: f.append(str(e)))
        await pg.goto("http://localhost:8099/"); await pg.wait_for_timeout(1200)
        await pg.evaluate("""() => {
          window.__A = []; Oor.stop(); Oor.kanSpelen = () => false;
          const echt = HTMLMediaElement.prototype.play;
          HTMLMediaElement.prototype.play = function(){ if(this.src && this.src.indexOf('blob:')===0) window.__A.push(Date.now()); return Promise.resolve(); };
          document.querySelector('#start').style.display='none';
          window.__tUiting = Date.now(); stuur('Jonas, hoe staat de Solana-bot ervoor?');
        }""")
        await pg.wait_for_function("window.__A.length >= 1", timeout=8000)
        await pg.evaluate("Oor.onBarge()")   # Mo praat erdoorheen, net na de eerste zin
        await pg.wait_for_timeout(4000)
        n = await pg.evaluate("window.__A.length")
        spreekt = await pg.evaluate("window.spreekt === true")
        print(json.dumps({"stukken_audio_na_onderbreken": n, "spreekt_nog": spreekt, "fouten": f[:3]}))
        await b.close()
asyncio.run(main())
