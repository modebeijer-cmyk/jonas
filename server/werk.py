"""Jonas' eigen werkplaats op de server: code schrijven en draaien, analyses, rapporten.

Dit is wat Mo nu in Claude doet (een script draaien, een analyse uitvoeren, een rapport opleveren).
Alles gebeurt in één map, zodat een misser niets buiten die map raakt. Systeemdingen (sudo,
systemctl, de geheimen, de eigen code van Jonas) zijn geblokkeerd; daarvoor is zelf.py.
"""
import asyncio
import json
import os
import re
import shutil
import sys
import time
import uuid
from pathlib import Path

WERK = Path(os.environ.get("JONAS_WERK", "/var/lib/jonas/werk"))
MAX_UIT = 12000          # tekens stdout/stderr die terugkomen
MAX_SECONDEN = 300
VERBODEN = [
    "sudo", "systemctl", "service ", "shutdown", "reboot", "mkfs", "fdisk",
    "secrets.env", "bridge_token", "/etc/jonas", "/var/lib/jonas/secrets",
    "jonas.service", "jonas-update", "/usr/local/bin", "crontab", "visudo",
    "ssh ", "scp ", "/root", "chown root", "rm -rf /",
]


def _map() -> Path:
    WERK.mkdir(parents=True, exist_ok=True)
    return WERK


def _veilig(pad: str) -> Path:
    """Elk pad blijft binnen de werkmap; '..' en absolute paden worden geweigerd."""
    p = (_map() / str(pad).lstrip("/")).resolve()
    if not str(p).startswith(str(_map().resolve())):
        raise ValueError("Dat pad valt buiten de werkmap.")
    return p


def _blokkade(cmd: str) -> str | None:
    laag = cmd.lower()
    for v in VERBODEN:
        if v in laag:
            return f"Dit mag ik niet uitvoeren ({v.strip()}). Systeemdingen doet Mo zelf; mijn eigen code verander ik met de jonas_-gereedschappen."
    return None


def schrijf(args: dict) -> dict:
    p = _veilig(args["pad"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tekst = str(args.get("inhoud", ""))
    p.write_text(tekst, encoding="utf-8")
    return {"pad": str(p.relative_to(_map())), "bytes": len(tekst.encode())}


def lees(args: dict) -> dict:
    p = _veilig(args["pad"])
    if p.is_dir():
        return {"map": str(p.relative_to(_map())), "inhoud": sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir())[:200]}
    if not p.exists():
        return {"fout": "bestaat niet"}
    tekst = p.read_text(encoding="utf-8", errors="replace")
    return {"pad": str(p.relative_to(_map())), "tekst": tekst[:MAX_UIT], "ingekort": len(tekst) > MAX_UIT}


def lijst(args: dict) -> dict:
    p = _veilig(args.get("map", ""))
    if not p.exists():
        return {"inhoud": []}
    uit = []
    for x in sorted(p.rglob("*"))[:300]:
        if x.is_file():
            uit.append({"pad": str(x.relative_to(_map())), "kb": round(x.stat().st_size / 1024, 1)})
    return {"inhoud": uit}


def _uitvoeren(cmd: list, timeout: int, cwd: Path) -> dict:
    t0 = time.time()
    try:
        r = __import__("subprocess").run(cmd, capture_output=True, text=True, timeout=timeout, cwd=str(cwd),
                                         env={**os.environ, "HOME": str(cwd), "JONAS_WERKPLAATS": "1",
                                              "PYTHONPATH": str(cwd), "PATH": os.environ.get("PATH", "/usr/bin:/bin") + ":" + str(Path(sys.executable).parent)})
    except Exception as e:  # noqa: BLE001 (ook TimeoutExpired)
        return {"fout": f"{type(e).__name__}: {str(e)[:300]}", "seconden": round(time.time() - t0, 1)}
    return {"code": r.returncode, "uit": (r.stdout or "")[-MAX_UIT:], "fouten": (r.stderr or "")[-3000:],
            "seconden": round(time.time() - t0, 1)}


def shell(args: dict) -> dict:
    """Een shell-commando in de werkmap (geen systeembeheer)."""
    cmd = str(args["commando"])
    blok = _blokkade(cmd)
    if blok:
        return {"fout": blok}
    return _uitvoeren(["bash", "-lc", cmd], min(int(args.get("seconden", 120)), MAX_SECONDEN), _map())


def python_uit(args: dict) -> dict:
    """Python-code draaien in de werkmap. Voor analyses, berekeningen, data omzetten."""
    code = str(args["code"])
    blok = _blokkade(code)
    if blok:
        return {"fout": blok}
    naam = f"_los_{uuid.uuid4().hex[:8]}.py"
    p = _veilig(naam)
    p.write_text(code, encoding="utf-8")
    try:
        return _uitvoeren([sys.executable, naam], min(int(args.get("seconden", 120)), MAX_SECONDEN), _map())
    finally:
        p.unlink(missing_ok=True)


def installeer(args: dict) -> dict:
    """Een python-pakket bijplaatsen dat een analyse nodig heeft (alleen in de werkplaats)."""
    pakket = str(args["pakket"]).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.\-\[\]=<>]{1,60}", pakket):
        return {"fout": "Die pakketnaam ziet er niet goed uit."}
    r = _uitvoeren([sys.executable, "-m", "pip", "install", "--quiet", pakket], 240, _map())
    if r.get("code"):   # staat de omgeving het niet toe, dan naast de omgeving installeren
        r = _uitvoeren([sys.executable, "-m", "pip", "install", "--quiet", "--user", pakket], 240, _map())
    return r


# ---------- rapporten: lange uitkomsten die niet voor te lezen zijn ----------
def rapport(args: dict) -> dict:
    """Bewaar een lang resultaat als rapport. Komt op Jonas' scherm te staan; de kern spreekt hij uit."""
    titel = " ".join(str(args["titel"]).split())[:120]
    md = str(args["markdown"])
    slug = re.sub(r"[^a-z0-9]+", "-", titel.lower()).strip("-")[:50] or "rapport"
    naam = f"{time.strftime('%Y%m%d-%H%M')}-{slug}.md"
    p = _veilig("rapporten/" + naam)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"# {titel}\n\n_{time.strftime('%d-%m-%Y %H:%M')} · Jonas_\n\n{md}\n", encoding="utf-8")
    return {"rapport": naam, "link": "/werk/rapport/" + naam, "titel": titel,
            "let_op": "Mo ziet dit onder 'Rapporten' in het overzicht. Spreek alleen de kern uit."}


def rapporten(args: dict | None = None) -> dict:
    p = _veilig("rapporten")
    if not p.exists():
        return {"rapporten": []}
    uit = []
    for f in sorted(p.glob("*.md"), reverse=True)[:40]:
        eerste = f.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
        uit.append({"naam": f.name, "titel": (eerste[0].lstrip("# ").strip() if eerste else f.name),
                    "wanneer": time.strftime("%d-%m %H:%M", time.localtime(f.stat().st_mtime)),
                    "link": "/werk/rapport/" + f.name})
    return {"rapporten": uit}


def rapport_tekst(naam: str) -> str:
    p = _veilig("rapporten/" + Path(naam).name)
    if not p.exists():
        raise FileNotFoundError(naam)
    return p.read_text(encoding="utf-8", errors="replace")


def opruimen(dagen: int = 30) -> None:
    """Losse werkbestanden ouder dan een maand weg; rapporten blijven."""
    grens = time.time() - dagen * 86400
    for f in _map().glob("*"):
        if f.name == "rapporten":
            continue
        try:
            if f.stat().st_mtime < grens:
                shutil.rmtree(f) if f.is_dir() else f.unlink()
        except Exception:  # noqa: BLE001
            pass


FUNCS = {
    "werk_schrijf": schrijf,
    "werk_lees": lees,
    "werk_lijst": lijst,
    "shell": shell,
    "python": python_uit,
    "pakket_installeren": installeer,
    "rapport": rapport,
    "rapporten": rapporten,
}

TOOLS = [
    {"name": "python", "description": "Draai Python-code op jouw eigen server, in jouw werkmap. Hiermee doe je analyses, rekenwerk, data omzetten, grafieken maken en bestanden bouwen. Het resultaat is wat de code print. Hiermee doe je het werk dat Mo anders in Claude zou laten doen.",
     "input_schema": {"type": "object", "properties": {"code": {"type": "string"}, "seconden": {"type": "integer", "description": "maximale looptijd, standaard 120"}}, "required": ["code"]}},
    {"name": "shell", "description": "Draai een shell-commando in jouw werkmap op de server (bijv. git clone, curl, ffmpeg, bestanden bekijken). Geen systeembeheer en niet je eigen code.",
     "input_schema": {"type": "object", "properties": {"commando": {"type": "string"}, "seconden": {"type": "integer"}}, "required": ["commando"]}},
    {"name": "pakket_installeren", "description": "Plaats een Python-pakket bij dat je voor een analyse nodig hebt (bijv. pandas, matplotlib).",
     "input_schema": {"type": "object", "properties": {"pakket": {"type": "string"}}, "required": ["pakket"]}},
    {"name": "werk_schrijf", "description": "Schrijf een bestand in je werkmap (script, data, tekst).",
     "input_schema": {"type": "object", "properties": {"pad": {"type": "string"}, "inhoud": {"type": "string"}}, "required": ["pad", "inhoud"]}},
    {"name": "werk_lees", "description": "Lees een bestand of map in je werkmap.",
     "input_schema": {"type": "object", "properties": {"pad": {"type": "string"}}, "required": ["pad"]}},
    {"name": "werk_lijst", "description": "Alle bestanden in je werkmap.",
     "input_schema": {"type": "object", "properties": {"map": {"type": "string"}}}},
    {"name": "rapport", "description": "Bewaar een lang resultaat (analyse, vergelijking, onderzoek, code-uitleg) als rapport in markdown. Mo ziet het op zijn scherm; jij spreekt alleen de kern uit. Gebruik dit altijd als je antwoord langer zou zijn dan drie zinnen.",
     "input_schema": {"type": "object", "properties": {"titel": {"type": "string"}, "markdown": {"type": "string"}}, "required": ["titel", "markdown"]}},
    {"name": "rapporten", "description": "Lijst van je eerdere rapporten.",
     "input_schema": {"type": "object", "properties": {}}},
]


async def draai(naam: str, args: dict):
    """Alles hier is blokkerend (subprocess, schijf); dus in een aparte draad."""
    return await asyncio.to_thread(FUNCS[naam], args)


if __name__ == "__main__":  # handmatig proberen
    print(json.dumps(python_uit({"code": "print(2+2)"}), ensure_ascii=False))
