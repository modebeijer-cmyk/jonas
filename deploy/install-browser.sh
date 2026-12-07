#!/bin/bash
# Eenmalig als root op de Jonas-server draaien (via Tailscale SSH): installeert de browser waarmee Jonas zelf
# op websites werkt. Daarna: in Jonas > Overzicht > "Inloggen voor Jonas" één keer inloggen.
set -euxo pipefail
/opt/jonas/.venv/bin/pip install -q playwright
mkdir -p /var/lib/jonas/pw /var/lib/jonas/browser-profile
PLAYWRIGHT_BROWSERS_PATH=/var/lib/jonas/pw /opt/jonas/.venv/bin/playwright install --with-deps chromium
chown -R jonas:jonas /var/lib/jonas/pw /var/lib/jonas/browser-profile
systemctl restart jonas.service
echo "Klaar. Open Jonas en log in via 'Inloggen voor Jonas'."
