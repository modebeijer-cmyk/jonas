"""Controleert de live spraakherkenning tegen een nagebootste ElevenLabs-websocket (zie pagina_scenario.py)."""
import asyncio
import json

from playwright.async_api import async_playwright


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
        pg = await (await b.new_context()).new_page()
        fouten = []
        pg.on("pageerror", lambda e: fouten.append(str(e)))
        await pg.goto("http://localhost:8099/")
        await pg.wait_for_timeout(900)
        uit = {}
        uit["live"] = await pg.evaluate("""async () => {
          Oor.stop(); Live.aan = true; Live.uit = 0;
          await Live.begin([new Float32Array(8000)], 16000);
          Live.stuur(new Float32Array(8000), 16000);
          const t = await Live.eind();
          return t;
        }""")
        staat = await (await pg.context.request.get("http://localhost:8099/nep-elevenlabs/staat")).json()
        uit["stukken_ontvangen"] = staat["stukken"]
        uit["commit_ontvangen"] = staat["commit"]
        # Geen token (geen sleutel of geen recht): dan moet alles stil terugvallen op /api/stt
        await pg.context.request.post("http://localhost:8099/nep-elevenlabs/uit")
        uit["zonder_token"] = await pg.evaluate("""async () => {
          Live.uit = 0; Live.stop();
          await Live.begin([new Float32Array(8000)], 16000);
          const t = await Live.eind();
          return {tekst: t, uitgezet_voor_minuten: Math.round((Live.uit - Date.now()) / 60000)};
        }""")
        uit["fouten"] = fouten[:5]
        print(json.dumps(uit, ensure_ascii=False, indent=1))
        await b.close()

asyncio.run(main())
