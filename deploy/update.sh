#!/bin/bash
# Haalt nieuwe code op en herstart Jonas alleen als er iets veranderd is.
set -e
cd /opt/jonas
before=$(git rev-parse HEAD)
sudo -u jonas git pull --ff-only --quiet || exit 0
after=$(git rev-parse HEAD)
if [ "$before" != "$after" ]; then
  sudo -u jonas /opt/jonas/.venv/bin/pip install -q -r server/requirements.txt
  systemctl restart jonas.service
fi
