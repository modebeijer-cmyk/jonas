#!/bin/bash
# Installeert de Jonas-bridge op de Mac en laat hem automatisch starten.
# Gebruik: bash install_bridge_mac.sh <SERVER_URL> <BRIDGE_TOKEN>
#   SERVER_URL   bijv. wss://jonas.<jouw-tailnet>.ts.net/bridge
#   BRIDGE_TOKEN staat op de Instellingen-pagina van Jonas
set -euo pipefail
SERVER_URL="${1:?geef de server-URL}"
TOKEN="${2:?geef de bridge-token}"
HERE="$(cd "$(dirname "$0")" && pwd)"
STATE="$HOME/.jonas"
mkdir -p "$STATE"

python3 -m venv "$STATE/venv"
"$STATE/venv/bin/pip" install -q websockets certifi
cp "$HERE/jonas_bridge.py" "$HERE/guard.py" "$STATE/"

# Config: voorbeeld met de grenzen, plus de server en token
python3 - "$HERE/bridge.example.json" "$STATE/bridge.json" "$SERVER_URL" "$TOKEN" <<'PY'
import json, sys
src, dst, url, tok = sys.argv[1:5]
import os
cfg = json.load(open(src)); cfg["server_url"] = url; cfg["token"] = tok
rules = os.path.join(os.path.dirname(src), "rules.json")
if os.path.exists(rules):
    cfg["rules"] = json.load(open(rules))["rules"]
else:
    print("LET OP: geen rules.json gevonden, er zijn dus geen grenzen ingesteld!", file=sys.stderr)
json.dump(cfg, open(dst, "w"), indent=2, ensure_ascii=False)
PY
chmod 600 "$STATE/bridge.json"

PLIST="$HOME/Library/LaunchAgents/nl.jonas.bridge.plist"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>nl.jonas.bridge</string>
  <key>ProgramArguments</key><array>
    <string>$STATE/venv/bin/python</string><string>$STATE/jonas_bridge.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$STATE/bridge.log</string>
  <key>StandardErrorPath</key><string>$STATE/bridge.log</string>
</dict></plist>
EOF
launchctl bootout "gui/$(id -u)/nl.jonas.bridge" 2>/dev/null || true
sleep 3
ok=0
for i in 1 2 3 4 5; do
  if launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null; then ok=1; break; fi
  sleep 2
done
if [ "$ok" = 0 ]; then
  # al geladen: gewoon herstarten met de nieuwe code
  launchctl kickstart -k "gui/$(id -u)/nl.jonas.bridge"
fi
echo "Jonas-bridge draait. Log: $STATE/bridge.log"

# Voorkom dat de Mac slaapt zolang hij aan het stroom hangt
sudo pmset -c sleep 0 2>/dev/null && echo "Slaapstand aan stroom uitgezet." || echo "Let op: zet slaapstand uit via Systeeminstellingen > Batterij."
