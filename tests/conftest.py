"""Tests schrijven nooit naar /var/lib/jonas (die map bestaat alleen op de VPS).

Alle opslagpaden gaan naar een tijdelijke map, nog voordat de server wordt geïmporteerd.
Een test of omgeving die zelf een pad zet, wint (setdefault).
"""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="jonas-test-")
for naam, rest in {
    "JONAS_SECRETS_FILE": "secrets.env",
    "JONAS_SECRETS": "legacy-secrets.env",
    "JONAS_TOKEN_FILE": "bridge_token",
    "JONAS_UITROL": "uitrol.json",
    "JONAS_GOOGLE_TOKEN": "google_token.json",
    "JONAS_BROWSER_PROFIEL": "browser-profile",
    "JONAS_PW_PAD": "pw",
    "JONAS_MEMORY_DB": "geheugen.db",
    "JONAS_DB": "jonas.db",
    "JONAS_WERK": "werk",
}.items():
    os.environ.setdefault(naam, os.path.join(_TMP, rest))
