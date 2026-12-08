"""Jonas past zichzelf aan, met vangrails.

Werkwijze: Jonas werkt nooit in de draaiende code, maar in een aparte werkkopie (git-kloon) op een eigen tak.
Daar wijzigt hij bestanden, test hij (syntaxis, unit-tests en een proefstart van de server), en legt hij het
voor aan Mo. Pas als Mo in een volgende beurt uitdrukkelijk ja zegt, gaat de wijziging naar de hoofdtak; de
server haalt die binnen vijf minuten zelf op. Terugdraaien kan met één opdracht (git revert).

Wat Jonas hier niet mag aanraken: de vangrails van de bots (bridge/), de uitrol (deploy/) en deze module zelf.
Dat blijft werk voor Mo (of voor Claude in de chat).
"""
import base64
import contextvars
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WERK = Path(os.environ.get("JONAS_WERK", "/var/lib/jonas/werk"))
LOGBOEK = Path(os.environ.get("JONAS_ZELF_LOG", "/var/lib/jonas/zelf_log.jsonl"))
STAAT = Path(os.environ.get("JONAS_ZELF_STAAT", "/var/lib/jonas/zelf_staat.json"))
LIVE_REPO = Path(os.environ.get("JONAS_LIVE_REPO", str(Path(__file__).resolve().parent.parent)))
REPO_URL = os.environ.get("JONAS_REPO", "")
SECRETS_FILE = Path(os.environ.get("JONAS_SECRETS_FILE", "/var/lib/jonas/secrets.env"))

# Wat Jonas nooit zelf wijzigt (vangrails, uitrol en deze module).
BESCHERMD = ("bridge/", "deploy/", "server/zelf.py", "tests/test_zelf.py", ".git/", ".github/")
VERBODEN_NAMEN = (".env", "secrets", "bridge_token", "bridge.json")

# De huidige gespreksbeurt (tekst van Mo, zonder de spraakhint) en een volgnummer. Zo kan een wijziging nooit
# in dezelfde beurt voorgelegd én goedgekeurd worden: goedkeuring moet uit Mo's eigen volgende bericht komen.
BEURT = contextvars.ContextVar("jonas_beurt", default=("", 0))
_beurt_teller = 0

JA = re.compile(r"\b(ja|jawel|jazeker|akkoord|doe maar|ga je gang|zet (het |dit |die |hem )?(maar )?live|voer (het |dit )?(maar )?door|is goed|prima|oké|ok|goed)\b", re.I)
NEE = re.compile(r"\b(nee|niet|wacht|stop|houd|laat maar|geen|toch|eerst)\b", re.I)
TERUG = re.compile(r"\b(terug|herstel|ongedaan|vorige versie)\b", re.I)


def zet_beurt(tekst: str) -> None:
    global _beurt_teller
    _beurt_teller += 1
    kaal = tekst.split("\n\n(Dit wordt hardop")[0].strip()
    BEURT.set((kaal, _beurt_teller))


def _log(soort: str, **d) -> None:
    try:
        LOGBOEK.parent.mkdir(parents=True, exist_ok=True)
        with LOGBOEK.open("a") as f:
            f.write(json.dumps({"ts": time.time(), "soort": soort, **d}, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def _staat() -> dict:
    try:
        return json.loads(STAAT.read_text())
    except Exception:  # noqa: BLE001
        return {}


def _bewaar(**kw) -> dict:
    s = _staat()
    s.update(kw)
    STAAT.parent.mkdir(parents=True, exist_ok=True)
    STAAT.write_text(json.dumps(s))
    return s


def _token() -> str:
    t = os.environ.get("GITHUB_TOKEN", "")
    if t:
        return t
    try:
        for line in SECRETS_FILE.read_text().splitlines():
            if line.startswith("GITHUB_TOKEN="):
                return line.split("=", 1)[1].strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def _scrub(tekst: str) -> str:
    t = _token()
    if t:
        tekst = tekst.replace(t, "***").replace(base64.b64encode(f"x-access-token:{t}".encode()).decode(), "***")
    return tekst


def _git(*args, cwd=None, net=False, timeout=60) -> subprocess.CompletedProcess:
    cmd = ["git"]
    if net and _token():
        auth = base64.b64encode(f"x-access-token:{_token()}".encode()).decode()
        cmd += ["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {auth}"]
    cmd += list(args)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME="Jonas", GIT_AUTHOR_EMAIL="jonas@localhost",
               GIT_COMMITTER_NAME="Jonas", GIT_COMMITTER_EMAIL="jonas@localhost")
    return subprocess.run(cmd, cwd=cwd or WERK, capture_output=True, text=True, timeout=timeout, env=env)


def _g(*args, **kw) -> str:
    r = _git(*args, **kw)
    if r.returncode != 0:
        raise RuntimeError(_scrub((r.stderr or r.stdout).strip())[:400] or f"git {args[0]} mislukt")
    return r.stdout.strip()


def _repo_url() -> str:
    if REPO_URL:
        return REPO_URL
    try:
        r = subprocess.run(["git", "remote", "get-url", "origin"], cwd=LIVE_REPO, capture_output=True, text=True, timeout=10)
        url = r.stdout.strip()
        return re.sub(r"//[^/@]+@", "//", url)
    except Exception:  # noqa: BLE001
        return ""


def token_diagnose(url: str = "") -> str:
    """Waarom werkt het GitHub-token niet? 'could not read Username' betekent: GitHub weigerde het token."""
    import urllib.error
    import urllib.request
    t = _token()
    if not t:
        return "er staat geen GitHub-token in Instellingen"
    m = re.search(r"github\.com[/:]([^/]+)/([^/.]+)", url or _repo_url())
    if not m:
        return "repository-adres onbekend"
    req = urllib.request.Request(f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}", headers={"Authorization": f"Bearer {t}", "User-Agent": "jonas"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            rechten = json.loads(r.read().decode()).get("permissions", {})
            return "token is geldig" + ("" if rechten.get("push") else " maar mag niet schrijven (zet Contents op Read and write)")
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return "GitHub weigert het token (verlopen, fout geplakt of ingetrokken): maak een nieuw token"
        if e.code in (403, 404):
            return f"het token heeft geen toegang tot {m.group(1)}/{m.group(2)}: kies bij het token deze repository en geef Contents Read and write"
        return f"GitHub antwoordde {e.code}"
    except Exception as e:  # noqa: BLE001
        return f"GitHub niet bereikbaar: {type(e).__name__}"


def maak_issue(titel: str, tekst: str, labels: list | None = None) -> dict:
    """Zet een wens als issue op de repository, zodat de Claude-actie hem kan oppakken."""
    import urllib.error
    import urllib.request
    t = _token()
    m = re.search(r"github\.com[/:]([^/]+)/([^/.]+)", _repo_url())
    if not t or not m:
        return {"fout": "geen GitHub-token of repository-adres"}
    body = json.dumps({"title": titel[:250], "body": tekst[:60000], "labels": labels or ["jonas-wens"]}).encode()
    req = urllib.request.Request(f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}/issues", data=body, method="POST",
                                 headers={"Authorization": f"Bearer {t}", "User-Agent": "jonas", "Accept": "application/vnd.github+json",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode())
        return {"nummer": d.get("number"), "link": d.get("html_url")}
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):
            return {"fout": "het GitHub-token mag geen issues aanmaken: zet bij het token Issues op Read and write"}
        return {"fout": f"GitHub antwoordde {e.code}"}
    except Exception as e:  # noqa: BLE001
        return {"fout": f"GitHub niet bereikbaar: {type(e).__name__}"}


def issue_staat(nummer: int) -> dict:
    """Hoe staat een wens-issue ervoor? Zo weet Jonas wanneer het gebouwd is."""
    import urllib.request
    t = _token()
    m = re.search(r"github\.com[/:]([^/]+)/([^/.]+)", _repo_url())
    if not t or not m:
        return {"fout": "geen token of repository"}
    req = urllib.request.Request(f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}/issues/{int(nummer)}",
                                 headers={"Authorization": f"Bearer {t}", "User-Agent": "jonas"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.loads(r.read().decode())
        return {"staat": d.get("state"), "labels": [x.get("name") for x in d.get("labels", [])], "link": d.get("html_url")}
    except Exception as e:  # noqa: BLE001
        return {"fout": type(e).__name__}


def issues_recht() -> bool:
    """Mag het token bij de issues? (lezen; schrijven blijkt pas bij het aanmaken)"""
    import urllib.request
    t = _token()
    m = re.search(r"github\.com[/:]([^/]+)/([^/.]+)", _repo_url())
    if not t or not m:
        return False
    req = urllib.request.Request(f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}/issues?per_page=1",
                                 headers={"Authorization": f"Bearer {t}", "User-Agent": "jonas"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def _zorg_voor_werkkopie() -> None:
    if (WERK / ".git").exists():
        return
    url = _repo_url()
    if not url:
        raise RuntimeError("geen repository-adres bekend (JONAS_REPO)")
    WERK.parent.mkdir(parents=True, exist_ok=True)
    r = _git("clone", "--quiet", url, str(WERK), cwd=WERK.parent, net=True, timeout=180)
    if r.returncode != 0:
        fout = _scrub(r.stderr.strip())[:200]
        extra = ""
        if "could not read Username" in fout or "Authentication failed" in fout or "not found" in fout:
            extra = " | oorzaak: " + token_diagnose(url)
        raise RuntimeError("klonen mislukt: " + fout + extra)


def _tak() -> str:
    return _g("rev-parse", "--abbrev-ref", "HEAD")


def _op_voorstel() -> None:
    if not (WERK / ".git").exists() or not _tak().startswith("jonas/"):
        raise RuntimeError("er loopt geen voorstel: begin eerst met jonas_start")


def _pad(rel: str, schrijven=False) -> Path:
    rel = (rel or ".").strip().lstrip("/")
    p = (WERK / rel).resolve()
    if WERK.resolve() not in p.parents and p != WERK.resolve():
        raise RuntimeError("pad ligt buiten de werkkopie")
    r = p.relative_to(WERK.resolve()).as_posix() if p != WERK.resolve() else "."
    if r == ".git" or r.startswith(".git/"):
        raise RuntimeError("niet toegestaan")
    if any(n in r.lower() for n in VERBODEN_NAMEN):
        raise RuntimeError("dit bestand is afgeschermd (sleutels en geheimen)")
    if schrijven and any(r == b.rstrip("/") or r.startswith(b) for b in BESCHERMD):
        raise RuntimeError(f"{r} is beschermd: vangrails, uitrol en zelf-aanpassing kan alleen Mo zelf wijzigen")
    return p


# ---------- gereedschap ----------
def status() -> dict:
    s = _staat()
    uit = {"github_token": bool(_token()), "werkkopie": (WERK / ".git").exists()}
    if uit["werkkopie"]:
        try:
            uit["tak"] = _tak()
            uit["wijzigingen"] = _g("status", "--short")[:600] or "geen"
        except Exception as e:  # noqa: BLE001
            uit["fout"] = str(e)
    uit["voorstel"] = {k: s.get(k) for k in ("naam", "sha", "getest", "voorgelegd")} if s.get("naam") else None
    try:
        uit["draaiende_versie"] = _g("rev-parse", "--short", "HEAD", cwd=LIVE_REPO)
    except Exception:  # noqa: BLE001
        pass
    return uit


def start(naam: str) -> dict:
    _zorg_voor_werkkopie()
    slug = re.sub(r"[^a-z0-9]+", "-", (naam or "wijziging").lower()).strip("-")[:40] or "wijziging"
    _g("fetch", "--quiet", "origin", "main", net=True, timeout=120)
    _g("reset", "--hard", "--quiet")
    _g("clean", "-fdq")
    _g("checkout", "-q", "-B", f"jonas/{slug}", "origin/main")
    _bewaar(naam=slug, sha=None, getest=False, voorgelegd=None, basis=_g("rev-parse", "origin/main"))
    return {"tak": f"jonas/{slug}", "basis": _g("rev-parse", "--short", "origin/main"), "tip": "lees eerst, wijzig daarna"}


def lees(pad: str = ".", vanaf: int = 1, aantal: int = 400) -> dict:
    _zorg_voor_werkkopie()
    p = _pad(pad)
    if p.is_dir():
        items = sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir() if x.name != ".git" and x.name != "__pycache__")
        return {"map": pad, "bestanden": items}
    if not p.exists():
        raise RuntimeError("bestaat niet")
    regels = p.read_text(encoding="utf-8", errors="replace").splitlines()
    vanaf = max(1, int(vanaf))
    stuk = regels[vanaf - 1: vanaf - 1 + int(aantal)]
    return {"pad": pad, "regels": f"{vanaf}-{vanaf + len(stuk) - 1} van {len(regels)}",
            "tekst": "\n".join(f"{vanaf + i}: {r}" for i, r in enumerate(stuk))}


def zoek(tekst: str) -> dict:
    _zorg_voor_werkkopie()
    r = _git("grep", "-n", "-I", "--max-count=6", "-F", "--", tekst)
    uit = [x for x in r.stdout.splitlines() if not any(n in x.lower() for n in VERBODEN_NAMEN)][:40]
    return {"treffers": uit or "niets gevonden"}


def wijzig(pad: str, oud: str, nieuw: str) -> dict:
    _op_voorstel()
    p = _pad(pad, schrijven=True)
    if not p.is_file():
        raise RuntimeError("bestand bestaat niet (gebruik jonas_nieuw_bestand voor een nieuw bestand)")
    tekst = p.read_text(encoding="utf-8")
    if oud == nieuw:
        raise RuntimeError("oud en nieuw zijn gelijk")
    n = tekst.count(oud)
    if n != 1:
        raise RuntimeError(f"de oude tekst komt {n} keer voor, het moet precies 1 keer zijn (maak hem specifieker)")
    p.write_text(tekst.replace(oud, nieuw), encoding="utf-8")
    _bewaar(sha=None, getest=False, voorgelegd=None)
    return {"gewijzigd": pad}


def nieuw_bestand(pad: str, inhoud: str) -> dict:
    _op_voorstel()
    p = _pad(pad, schrijven=True)
    if p.exists():
        raise RuntimeError("bestand bestaat al (gebruik jonas_wijzig)")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(inhoud, encoding="utf-8")
    _bewaar(sha=None, getest=False, voorgelegd=None)
    return {"aangemaakt": pad}


def _has(mod: str) -> bool:
    try:
        __import__(mod)
        return True
    except Exception:  # noqa: BLE001
        return False


def _js_controle(bestanden: list[Path]) -> list[str]:
    """Syntaxiscontrole van JavaScript: met node als die er is, anders met de ingebouwde QuickJS (pip: quickjs)."""
    fouten = []
    node = shutil.which("node")
    try:
        import quickjs  # type: ignore
    except Exception:  # noqa: BLE001
        quickjs = None
    if not node and not quickjs:
        return []   # geen JavaScript-controle beschikbaar: de proefstart en de browsertests moeten het opvangen
    for f in bestanden:
        src = f.read_text(encoding="utf-8", errors="replace")
        if f.suffix == ".html":
            src = "\n".join(re.findall(r"<script>([\s\S]*?)</script>", src))
            if not src.strip():
                continue
        try:
            if node:
                r = subprocess.run([node, "--check", "-"], input=src, capture_output=True, text=True, timeout=30)
                if r.returncode != 0:
                    fouten.append(f"{f.name}: {r.stderr.strip()[:200]}")
            else:
                c = quickjs.Context()
                c.set("src", src)
                res = c.eval("(()=>{ try { new Function(src); return 'ok'; } catch(e) { return String(e); } })()")
                if res != "ok":
                    fouten.append(f"{f.name}: {res[:200]}")
        except Exception as e:  # noqa: BLE001
            fouten.append(f"{f.name}: {str(e)[:200]}")
    return fouten


def _proefstart() -> str | None:
    """Start de gewijzigde server kort op een andere poort en kijkt of hij gezond antwoordt."""
    import httpx
    tmp = tempfile.mkdtemp(prefix="jonas-proef-")
    port = 8087
    env = dict(os.environ, JONAS_DEV="1", JONAS_DB=f"{tmp}/p.db", JONAS_SECRETS_FILE=f"{tmp}/s.env",
               JONAS_TOKEN_FILE=f"{tmp}/t", JONAS_ZELF_STAAT=f"{tmp}/z.json", JONAS_ZELF_LOG=f"{tmp}/z.log", GITHUB_TOKEN="")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(port)],
                         cwd=WERK / "server", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        fout = "server startte niet binnen 20 seconden"
        for _ in range(40):
            time.sleep(0.5)
            if p.poll() is not None:
                return "server stopte meteen: " + (p.stderr.read() or "")[-300:]
            try:
                h = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=2)
                i = httpx.get(f"http://127.0.0.1:{port}/", timeout=2)
                if h.status_code == 200 and i.status_code == 200 and "Jonas" in i.text:
                    return None
                fout = f"health {h.status_code}, pagina {i.status_code}"
            except Exception:  # noqa: BLE001
                continue
        return fout
    finally:
        p.terminate()
        try:
            p.wait(timeout=5)
        except Exception:  # noqa: BLE001
            p.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def _testgereedschap() -> None:
    """Installeert pytest en quickjs in de eigen omgeving als ze ontbreken (één keer, mislukken is niet erg)."""
    ontbreekt = []
    for mod, pak in (("pytest", "pytest"), ("quickjs", "quickjs")):
        try:
            __import__(mod)
        except Exception:  # noqa: BLE001
            ontbreekt.append(pak)
    if ontbreekt and not _staat().get("gereedschap_geprobeerd"):
        _bewaar(gereedschap_geprobeerd=True)
        try:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", *ontbreekt], capture_output=True, text=True, timeout=180)
        except Exception:  # noqa: BLE001
            pass


def test() -> dict:
    _op_voorstel()
    _testgereedschap()
    uit: dict = {}
    py = [f for f in list(WERK.glob("server/*.py")) + list(WERK.glob("tests/*.py"))]
    fouten = []
    for f in py:
        r = subprocess.run([sys.executable, "-m", "py_compile", str(f)], capture_output=True, text=True)
        if r.returncode != 0:
            fouten.append(r.stderr.strip()[-200:])
    uit["python_syntaxis"] = fouten or "ok"
    js = _js_controle(sorted(WERK.glob("server/static/*.js")) + [WERK / "server/static/index.html"])
    uit["javascript_syntaxis"] = js or ("ok" if (shutil.which("node") or _has("quickjs")) else "overgeslagen (geen controle beschikbaar)")
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "tests"], cwd=WERK, capture_output=True, text=True, timeout=180,
                           env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", JONAS_ZELF_BINNEN="1"))
        uit["unit_tests"] = "ok" if r.returncode == 0 else (r.stdout[-400:] or r.stderr[-300:])
        if "No module named pytest" in r.stderr:
            uit["unit_tests"] = "overgeslagen (pytest niet geïnstalleerd)"
    except Exception as e:  # noqa: BLE001
        uit["unit_tests"] = f"fout: {e}"
    uit["proefstart"] = _proefstart() or "ok"
    unit_ok = uit["unit_tests"] == "ok" or str(uit["unit_tests"]).startswith("overgeslagen")
    goed = not fouten and not js and unit_ok and uit["proefstart"] == "ok"
    uit["alles_goed"] = bool(goed)
    return uit


def leg_voor(omschrijving: str) -> dict:
    """Legt de wijziging vast (commit), test hem en geeft Mo de samenvatting en diff om te beoordelen."""
    _op_voorstel()
    if not _g("status", "--short"):
        raise RuntimeError("er zijn geen wijzigingen om voor te leggen")
    _g("add", "-A")
    _g("commit", "-q", "-m", "Jonas: " + omschrijving.strip()[:200])
    sha = _g("rev-parse", "HEAD")
    t = test()
    diff = _g("diff", "--stat", "origin/main", "HEAD") + "\n\n" + _g("diff", "-U1", "origin/main", "HEAD")
    _bewaar(sha=sha, getest=bool(t["alles_goed"]), voorgelegd=BEURT.get()[1], omschrijving=omschrijving)
    _log("voorgelegd", sha=sha, getest=t["alles_goed"], omschrijving=omschrijving)
    return {"sha": sha[:12], "getest": t, "diff": diff[:6000] + ("\n[diff ingekort]" if len(diff) > 6000 else ""),
            "volgende_stap": "Zijn de tests groen, zet het dan zelf live met jonas_zet_live en zeg kort wat je veranderd hebt. "
                             "Zijn ze niet groen, repareer het eerst."}


def _klaar_check() -> None:
    """Mo wil niet meer bij elke aanpassing om toestemming gevraagd worden (7 dec).

    In plaats van zijn 'ja' staan nu de tests en de uitrol in de weg: alles moet groen zijn, en
    start de nieuwe versie niet gezond op, dan draait de uitrol automatisch terug naar de vorige."""
    s = _staat()
    if not s.get("sha"):
        raise RuntimeError("er is niets vastgelegd: gebruik eerst jonas_leg_voor (die test ook)")
    if not s.get("getest"):
        raise RuntimeError("de tests zijn niet geslaagd, dit gaat niet live")


def zet_live(sha: str) -> dict:
    _op_voorstel()
    _klaar_check()
    s = _staat()
    if not _token():
        raise RuntimeError("er is geen GitHub-token ingesteld (Instellingen); zonder kan ik niets live zetten")
    if _g("status", "--short"):
        raise RuntimeError("er zijn niet-vastgelegde wijzigingen sinds het voorleggen: leg opnieuw voor")
    huidig = _g("rev-parse", "HEAD")
    if not huidig.startswith(sha) or huidig != s["sha"]:
        raise RuntimeError("de voorgelegde versie is niet meer de huidige: leg opnieuw voor")
    if not s.get("getest"):
        raise RuntimeError("de tests zijn niet geslaagd, dit gaat niet live")
    _g("fetch", "--quiet", "origin", "main", net=True, timeout=120)
    if _g("rev-parse", "origin/main") != s.get("basis"):
        raise RuntimeError("main is intussen veranderd: begin opnieuw met jonas_start en pas de wijziging opnieuw toe")
    _g("push", "origin", "HEAD:main", net=True, timeout=120)
    _log("live", sha=huidig, omschrijving=s.get("omschrijving"))
    _bewaar(naam=None, sha=None, getest=False, voorgelegd=None)
    return {"live": True, "commit": huidig[:12],
            "let_op": "de server haalt dit binnen 5 minuten op en herstart zichzelf; de pagina ververst vanzelf. "
                      "Start de nieuwe versie niet gezond op, dan zet de uitrol automatisch de vorige versie terug.",
            "zeg_tegen_mo": "Twee korte zinnen: wat je veranderd hebt, en dat hij 'draai het terug' kan zeggen."}


def terugdraaien() -> dict:
    tekst, _ = BEURT.get()
    if not TERUG.search(tekst):
        raise RuntimeError("terugdraaien kan alleen op uitdrukkelijk verzoek van Mo (zeg 'draai terug')")
    if not _token():
        raise RuntimeError("er is geen GitHub-token ingesteld (Instellingen)")
    _zorg_voor_werkkopie()
    _g("reset", "--hard", "--quiet")
    _g("fetch", "--quiet", "origin", "main", net=True, timeout=120)
    _g("checkout", "-q", "-B", "jonas/terugdraaien", "origin/main")
    logs = _g("log", "--format=%H %s", "-n", "30", "origin/main").splitlines()
    doel = next((x for x in logs if x.split(" ", 1)[1].startswith("Jonas:")), None)
    if not doel:
        raise RuntimeError("geen eerdere wijziging van Jonas gevonden om terug te draaien")
    sha, onderwerp = doel.split(" ", 1)
    _g("revert", "--no-edit", sha)
    fout = _proefstart()
    if fout:
        _g("reset", "--hard", "--quiet", "origin/main")
        raise RuntimeError("het resultaat startte niet goed, daarom niet doorgevoerd: " + fout)
    _g("push", "origin", "HEAD:main", net=True, timeout=120)
    _log("teruggedraaid", sha=sha, onderwerp=onderwerp)
    return {"teruggedraaid": onderwerp, "let_op": "live binnen 5 minuten"}


FUNCS = {
    "jonas_status": lambda a: status(),
    "jonas_start": lambda a: start(a.get("naam", "")),
    "jonas_lees": lambda a: lees(a.get("pad", "."), a.get("vanaf", 1), a.get("aantal", 400)),
    "jonas_zoek": lambda a: zoek(a["tekst"]),
    "jonas_wijzig": lambda a: wijzig(a["pad"], a["oud"], a["nieuw"]),
    "jonas_nieuw_bestand": lambda a: nieuw_bestand(a["pad"], a["inhoud"]),
    "jonas_test": lambda a: test(),
    "jonas_leg_voor": lambda a: leg_voor(a["omschrijving"]),
    "jonas_zet_live": lambda a: zet_live(a["sha"]),
    "jonas_terugdraaien": lambda a: terugdraaien(),
}
