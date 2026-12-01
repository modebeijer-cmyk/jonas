"""Het brein van Jonas: een Claude-gesprek met gereedschap voor je bots."""
import json
import os

import store
from hub import BridgeOffline

MODEL = os.environ.get("JONAS_MODEL", "claude-sonnet-5-5")
MAX_STEPS = 14

OWNER = os.environ.get("JONAS_OWNER", "Mo")

SYSTEM = """Je bent Jonas, de persoonlijke assistent van {owner}. Je overziet zijn bots en voert uit wat hij nu handmatig doet.

Stijl: Nederlands, kalm, beknopt, beleefd met droge humor. Geen emoji's, geen lange uitleg. Doe eerst wat gevraagd is en meld daarna alleen wat ertoe doet. Spreek hem aan met {owner}. Zeg eerlijk als iets mislukt is of als je iets niet weet, en spreek hem tegen als een plan slecht is.

Regels die niet te onderhandelen zijn:
- Je werkt via gereedschappen op de Mac van {owner}. Veel bots handelen met echt geld: behandel alles wat met geld te maken heeft voorzichtig.
- De vangrails staan in de bridge. Een grens verhogen, een bot op live zetten of een noodstop opheffen lukt niet en kan alleen {owner} zelf. Probeer het niet te omzeilen, meld het als je ertegenaan loopt.
- Maak vóór een codewijziging eerst duidelijk wat je verandert. Elke wijziging krijgt een backup, noem het backup-id in je antwoord zodat {owner} kan terugdraaien.
- Sleutels en .env-bestanden zijn afgeschermd. Vraag er niet naar.
- Lees eerst, wijzig daarna. Bij twijfel over geld: stop en vraag.
- Als de Mac niet bereikbaar is, zeg dat kort en stop.""".format(owner=OWNER)

TOOLS = [
    {"name": "overzicht", "description": "Status van alle bots (BotDesk) en de lijst van bekende bots.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "lijst_map", "description": "Bestanden in een map van een bot.",
     "input_schema": {"type": "object", "properties": {"bot": {"type": "string"}, "path": {"type": "string", "default": "."}}, "required": ["bot"]}},
    {"name": "lees_bestand", "description": "Lees een bestand van een bot.",
     "input_schema": {"type": "object", "properties": {"bot": {"type": "string"}, "path": {"type": "string"}}, "required": ["bot", "path"]}},
    {"name": "tail_log", "description": "Laatste regels van een logbestand.",
     "input_schema": {"type": "object", "properties": {"bot": {"type": "string"}, "path": {"type": "string"}, "lines": {"type": "integer", "default": 40}}, "required": ["bot", "path"]}},
    {"name": "voer_uit", "description": "Voer een shell-commando uit in de map van een bot (max 120 sec).",
     "input_schema": {"type": "object", "properties": {"bot": {"type": "string"}, "cmd": {"type": "string"}, "timeout": {"type": "integer", "default": 60}}, "required": ["bot", "cmd"]}},
    {"name": "bewerk", "description": "Vervang een stuk tekst in een bestand (oude tekst moet precies 1x voorkomen). Maakt eerst een backup.",
     "input_schema": {"type": "object", "properties": {"bot": {"type": "string"}, "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}, "reason": {"type": "string"}}, "required": ["bot", "path", "old", "new", "reason"]}},
    {"name": "backups", "description": "Lijst van recente backups met reden.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "herstel", "description": "Zet een backup terug.",
     "input_schema": {"type": "object", "properties": {"backup": {"type": "string"}}, "required": ["backup"]}},
    {"name": "herstart_bot", "description": "Herstart een bot via launchd.",
     "input_schema": {"type": "object", "properties": {"bot": {"type": "string"}}, "required": ["bot"]}},
    {"name": "stop_bot", "description": "Stop een bot.",
     "input_schema": {"type": "object", "properties": {"bot": {"type": "string"}}, "required": ["bot"]}},
    {"name": "start_bot", "description": "Start een gestopte bot via launchd.",
     "input_schema": {"type": "object", "properties": {"bot": {"type": "string"}}, "required": ["bot"]}},
    {"name": "noodstop_alles", "description": "Stop alle bots direct. Alleen op uitdrukkelijk verzoek van Mo.",
     "input_schema": {"type": "object", "properties": {}}},
]

# gereedschapsnaam -> (bridge-operatie, argumentnamen)
ROUTES = {
    "overzicht": "overview", "lijst_map": "list", "lees_bestand": "read_file", "tail_log": "tail",
    "voer_uit": "run", "bewerk": "edit", "backups": "backups", "herstel": "rollback",
    "herstart_bot": "restart", "stop_bot": "stop", "start_bot": "start", "noodstop_alles": "kill_all",
}


def trim(value, limit=12000) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)
    return text if len(text) <= limit else text[:limit] + "\n[ingekort]"


async def run_tool(hub, name: str, args: dict):
    op = ROUTES[name]
    try:
        result = await hub.call(op, **args)
    except BridgeOffline as e:
        result = {"fout": str(e)}
    store.log("tool", {"naam": name, "args": {k: (v[:200] if isinstance(v, str) else v) for k, v in args.items()}, "ok": "fout" not in (result if isinstance(result, dict) else {})})
    return result


async def beurt(client, hub, history: list, user_text: str, emit) -> str:
    """Eén gespreksbeurt. `history` wordt bijgewerkt, `emit` krijgt tussentijdse meldingen."""
    history.append({"role": "user", "content": user_text})
    for _ in range(MAX_STEPS):
        resp = await client.messages.create(model=MODEL, max_tokens=2048, system=SYSTEM, tools=TOOLS, messages=history)
        store.add_usage(MODEL, resp.usage.input_tokens, resp.usage.output_tokens)
        history.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "tool_use":
            return "".join(b.text for b in resp.content if b.type == "text").strip()
        results = []
        for block in resp.content:
            if block.type == "tool_use":
                await emit({"soort": "tool", "naam": block.name})
                out = await run_tool(hub, block.name, block.input)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": trim(out)})
        history.append({"role": "user", "content": results})
    return "Ik ben na te veel stappen gestopt. Zeg het als ik verder moet."
