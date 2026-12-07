#!/bin/bash
# Eenmalig als root op de server: zet de nieuwe uitrol met automatisch terugdraaien op zijn plek.
#   sudo bash /opt/jonas/deploy/install-update.sh
set -e
install -m 755 /opt/jonas/deploy/update.sh /usr/local/bin/jonas-update
touch /var/lib/jonas/uitrol.log
chown jonas:jonas /var/lib/jonas/uitrol.log
systemctl restart jonas-update.timer || true
echo "Klaar. Jonas kan zichzelf nu live zetten; start de nieuwe versie niet gezond op, dan gaat de vorige automatisch terug."
echo "Log: /var/lib/jonas/uitrol.log"
