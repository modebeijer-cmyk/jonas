"""Vangrails die op de Mac worden afgedwongen, niet in het model.

Alles hier werkt op tekst en paden, zodat het zonder bots getest kan worden.
"""
import fnmatch
import json
import re

NUM = re.compile(
    r"^[ \t]*([A-Z][A-Z0-9_]*)[ \t]*=[ \t]*(-?\d[\d_]*\.?\d*(?:e-?\d+)?)[ \t]*(?:#.*)?$", re.M
)
BOOL = re.compile(r"^[ \t]*([A-Z][A-Z0-9_]*)[ \t]*=[ \t]*(True|False)\b", re.M)

# Bestanden die Jonas nooit mag lezen of schrijven.
DENY_GLOBS = [
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*keypair*", "token.json", "*token*.txt",
    "client_secret*.json", "fd_session.json", "*session*.json", "*.p12", "id_rsa*",
]


def is_denied(rel_path: str) -> bool:
    name = rel_path.replace("\\", "/").split("/")[-1].lower()
    return any(fnmatch.fnmatch(name, g.lower()) for g in DENY_GLOBS)


def numeric_values(text: str) -> dict:
    out: dict = {}
    for name, raw in NUM.findall(text):
        try:
            out.setdefault(name, []).append(float(raw.replace("_", "")))
        except ValueError:
            pass
    return out


def bool_values(text: str) -> dict:
    out: dict = {}
    for name, raw in BOOL.findall(text):
        out.setdefault(name, []).append(raw == "True")
    return out


def _nood_reset(old_text: str, new_text: str) -> list:
    """Een noodstop mag alleen door Mo worden opgeheven, nooit door Jonas."""
    try:
        old, new = json.loads(old_text), json.loads(new_text)
    except Exception:
        return []
    bad = []
    if isinstance(old, dict) and isinstance(new, dict):
        for key, was in old.items():
            if "nood" in key.lower() and was is True and new.get(key) is not True:
                bad.append(f"noodstop '{key}' opheffen mag alleen Mo zelf")
    return bad


def check_change(rel_path: str, old_text: str, new_text: str, rules: dict) -> list:
    """Geef een lijst overtredingen terug. Leeg betekent: toegestaan."""
    problems = []
    rule = rules.get("files", {}).get(rel_path.replace("\\", "/"))
    if rule:
        new_nums = numeric_values(new_text)
        for name, ceiling in rule.get("max", {}).items():
            for v in new_nums.get(name, []):
                if v > ceiling:
                    problems.append(f"{name}={v:g} is hoger dan de grens {ceiling:g}")
        for name, floor in rule.get("min", {}).items():
            for v in new_nums.get(name, []):
                if v < floor:
                    problems.append(f"{name}={v:g} is lager dan de ondergrens {floor:g}")
        old_b, new_b = bool_values(old_text), bool_values(new_text)
        for name, live in rule.get("live_flags", {}).items():
            was_live = all(x == live for x in old_b.get(name, [not live]))
            becomes_live = bool(new_b.get(name)) and all(x == live for x in new_b[name])
            if becomes_live and not was_live:
                problems.append(f"{name} op live zetten mag alleen Mo zelf")
    if rel_path.endswith(".json"):
        problems += _nood_reset(old_text, new_text)
    return problems
