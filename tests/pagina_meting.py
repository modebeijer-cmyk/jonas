"""Meet in een echte browser hoe lang het duurt voordat Jonas' eerste woord klinkt (zie pagina_scenario.py)."""
import asyncio
import json
import sys

from playwright.async_api import async_playwright

URL = "http://localhost:8099/"


async def meet(pagina, via_ws: bool):
    # Audio en microfoon uit de weg; we meten alleen wanneer het afspelen begint.
    await pagina.evaluate("""(viaWs) => {
      window.__M = {start: 0, eersteGeluid: 0, klaar: 0, zinnen: []};
      Oor.stop(); Oor.kanSpelen = () => false;          // via het audio-element meten
      const echt = HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play = function () { if (!window.__M.eersteGeluid && this.src && this.src.indexOf('blob:') === 0) window.__M.eersteGeluid = Date.now(); return Promise.resolve(); };
      document.querySelector('#start').style.display = 'none';
      if (!viaWs) { window.sokOpen = () => Promise.resolve(null); }   // oude pad: hele antwoord ophalen via /api/ask
      const oudAdd = window.add;
      window.add = (cls, txt) => { if (cls === 'jonas') window.__M.zinnen.push([Date.now(), txt]); return oudAdd(cls, txt); };
    }""", via_ws)
    await pagina.evaluate("""() => { window.__M.start = Date.now(); window.__tUiting = Date.now(); stuur('Jonas, hoe staat de Solana-bot ervoor?'); }""")
    for _ in range(140):
        m = await pagina.evaluate("window.__M")
        if m["eersteGeluid"] and len(m["zinnen"]) >= (2 if via_ws else 1):
            break
        await asyncio.sleep(0.1)
    m = await pagina.evaluate("window.__M")
    return {"eerste_woord_s": round((m["eersteGeluid"] - m["start"]) / 1000, 2) if m["eersteGeluid"] else None,
            "eerste_tekst_s": round((m["zinnen"][0][0] - m["start"]) / 1000, 2) if m["zinnen"] else None,
            "zinnen": [z[1] for z in m["zinnen"]]}


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
        pg = await (await b.new_context()).new_page()
        fouten = []
        pg.on("pageerror", lambda e: fouten.append(str(e)))
        pg.on("console", lambda m: fouten.append("console: " + m.text) if m.type == "error" else None)
        await pg.goto(URL)
        await pg.wait_for_timeout(1200)
        nieuw = await meet(pg, True)
        await pg.goto(URL)
        await pg.wait_for_timeout(1200)
        oud = await meet(pg, False)
        print(json.dumps({"nieuw_per_zin": nieuw, "oud_heel_antwoord": oud, "fouten": fouten[:5]}, ensure_ascii=False, indent=1))
        await b.close()

asyncio.run(main())
