# Jonas

Persoonlijke assistent van Mo de Beijer die al zijn bots overziet en bedient.

```
iPhone / Mac  ->  Tailscale (besloten netwerk, HTTPS)  ->  Jonas-server (VPS)  <-  bridge op de Mac
```

## Onderdelen
- `server/`  FastAPI-server met het gesprek (Claude), het chatscherm en het overzicht
- `bridge/`  draait op de Mac, voert opdrachten uit en dwingt de vangrails af
- `deploy/`  opstartscript voor de server (Hetzner cloud-init) en automatische updates
- `tests/`   `python3 -m pytest`

## Vangrails (staan in de bridge, niet in het model)
- Grenzen uit `bridge/rules.json` (staat niet in de repo, wordt apart op de Mac gezet) kunnen niet verhoogd worden, ook niet via de shell:
  na elke opdracht worden de bestanden gecontroleerd en zo nodig teruggezet.
- Een bot op live zetten kan alleen Mo zelf.
- Een noodstop opheffen kan alleen Mo zelf, via een vaste zin op de Instellingen-kant van het scherm.
  Het model heeft hier geen gereedschap voor.
- `.env`, tokens en sleutelbestanden zijn afgeschermd, en alle waarden uit `.env`-bestanden worden uit de uitvoer gehaald.
- Elke bestandswijziging krijgt een backup in `~/.jonas/backups` en kan met `herstel` teruggezet worden.
- Toegang: alleen het Tailscale-account van Mo (header van `tailscale serve`), de bridge heeft daarnaast een eigen token.

## Server opzetten
Zie `deploy/cloud-init.yaml`. Na het opstarten: open `https://jonas.<tailnet>.ts.net`, zet onder Instellingen de
Anthropic-sleutel, en installeer de bridge op de Mac met `bridge/install_bridge_mac.sh`.

## Nog niet gebouwd
Stem (laptop en iPhone), tweede brein (mail, agenda, geschiedenis, bedrijfsdata), proactief handelen en de Windows-bridge.

Wens-lus getest en werkend.
