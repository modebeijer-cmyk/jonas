#!/bin/bash
# Haalt nieuwe code op, herstart Jonas en controleert of hij gezond opstart.
# Lukt dat niet, dan gaat de vorige versie automatisch terug. Zo kan Jonas zichzelf
# live zetten zonder dat een fout hem onbereikbaar maakt.
set -u
cd /opt/jonas || exit 0
LOGBOEK=/var/lib/jonas/uitrol.log
STAAT=/var/lib/jonas/uitrol.json
log() { echo "$(date -Is) $*" >> "$LOGBOEK"; logger -t jonas-update "$*" 2>/dev/null || true; }
staat() { printf '{"tijd":"%s","status":"%s","versie":"%s","vorige":"%s"}\n' "$(date -Is)" "$1" "$2" "$3" > "$STAAT"; chown jonas:jonas "$STAAT" 2>/dev/null || true; }

gezond() {   # de server leeft als /api/leeft antwoordt; 403 betekent ook: hij draait
  for _ in $(seq 1 15); do
    sleep 2
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 4 http://127.0.0.1:8080/api/leeft 2>/dev/null || true)
    [ "$code" = "200" ] || [ "$code" = "403" ] && return 0
  done
  return 1
}

vorige=$(git rev-parse HEAD 2>/dev/null) || exit 0
sudo -u jonas git fetch --quiet origin main || exit 0
nieuw=$(git rev-parse origin/main 2>/dev/null) || exit 0
[ "$vorige" = "$nieuw" ] && exit 0

log "nieuwe versie $nieuw (was $vorige)"
if ! sudo -u jonas git merge --ff-only --quiet origin/main; then
  log "kon niet bijwerken (lokale wijzigingen?)"
  staat "mislukt-merge" "$nieuw" "$vorige"
  exit 1
fi
sudo -u jonas /opt/jonas/.venv/bin/pip install -q -r server/requirements.txt || log "pip gaf een fout"
systemctl restart jonas.service

if gezond; then
  log "live: $nieuw"
  staat "live" "$nieuw" "$vorige"
  exit 0
fi

log "versie $nieuw start niet gezond op; terug naar $vorige"
sudo -u jonas git reset --hard --quiet "$vorige"
sudo -u jonas /opt/jonas/.venv/bin/pip install -q -r server/requirements.txt || true
systemctl restart jonas.service
if gezond; then
  log "teruggedraaid naar $vorige"
  staat "teruggedraaid" "$vorige" "$nieuw"
else
  log "ook de vorige versie start niet; handwerk nodig"
  staat "stuk" "$vorige" "$nieuw"
fi
exit 1
