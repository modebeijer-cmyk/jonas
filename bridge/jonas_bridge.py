#!/usr/bin/env python3
"""Jonas-bridge: draait op de Mac en voert opdrachten van de Jonas-server uit.

- Opent zelf een uitgaande verbinding naar de server (geen open poort op de Mac).
- Alleen mappen uit de config zijn bereikbaar, sleutelbestanden nooit.
- Elke wijziging krijgt eerst een backup; grenzen worden hier afgedwongen.
- Waarden uit .env-bestanden worden uit alle uitvoer verwijderd.
"""
import asyncio
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

import ssl

import certifi
import websockets

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import guard  # noqa: E402

HOME = pathlib.Path.home()
STATE = HOME / ".jonas"
BACKUPS = STATE / "backups"
CONFIG_PATH = pathlib.Path(os.environ.get("JONAS_BRIDGE_CONFIG", STATE / "bridge.json"))
MAX_READ = 60_000



def _ssl_ctx(url):
    """TLS-context met certifi-CA's (Mac-Python mist vaak een CA-bundel)."""
    if not url.startswith("wss://"):
        return None
    return ssl.create_default_context(cafile=certifi.where())


def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text())


class Bridge:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.rules = cfg.get("rules", {})
        self.uid = os.getuid()

    # ---------- hulpfuncties ----------
    def bot_dir(self, bot: str) -> pathlib.Path:
        try:
            return (HOME / self.cfg["bots"][bot]["dir"]).resolve()
        except KeyError:
            raise ValueError(f"onbekende bot '{bot}'")

    def resolve(self, bot: str, rel: str) -> pathlib.Path:
        base = self.bot_dir(bot)
        p = (base / rel).resolve()
        if base != p and base not in p.parents:
            raise ValueError("pad valt buiten de botmap")
        if guard.is_denied(str(p.relative_to(base))):
            raise ValueError("dit bestand bevat sleutels en is afgeschermd")
        return p

    def secrets(self) -> set:
        found = set()
        for conf in self.cfg["bots"].values():
            d = (HOME / conf["dir"])
            for env in list(d.glob(".env*")) + list(d.glob("*/.env*")):
                try:
                    for line in env.read_text(errors="ignore").splitlines():
                        if "=" in line and not line.lstrip().startswith("#"):
                            v = line.split("=", 1)[1].strip().strip("'\"")
                            if len(v) >= 8:
                                found.add(v)
                except OSError:
                    pass
        return found

    def scrub(self, text: str) -> str:
        for s in sorted(self.secrets(), key=len, reverse=True):
            text = text.replace(s, "[verborgen]")
        return text

    def rel_key(self, bot: str, path: pathlib.Path) -> str:
        return str(path.relative_to(HOME)).replace("\\", "/")

    def guarded_files(self, bot: str) -> list:
        base = self.bot_dir(bot)
        files = set()
        for rel in self.rules.get("files", {}):
            p = HOME / rel
            if base == p or base in p.parents:
                files.add(p)
        for p in base.rglob("*status*.json"):
            if ".venv" not in p.parts and "node_modules" not in p.parts:
                files.add(p)
        return [p for p in files if p.exists()]

    def snapshot(self, bot: str) -> dict:
        return {p: p.read_text(errors="ignore") for p in self.guarded_files(bot)}

    def verify_and_restore(self, snap: dict) -> list:
        problems = []
        for p, old in snap.items():
            try:
                new = p.read_text(errors="ignore")
            except OSError:
                continue
            if new == old:
                continue
            bad = guard.check_change(str(p.relative_to(HOME)).replace("\\", "/"), old, new, self.rules)
            if bad:
                p.write_text(old)
                problems += [f"{p.name}: {b} (teruggezet)" for b in bad]
        return problems

    def backup(self, path: pathlib.Path, reason: str) -> str:
        bid = time.strftime("%Y%m%d-%H%M%S")
        dest = BACKUPS / bid / str(path.relative_to(HOME))
        dest.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            shutil.copy2(path, dest)
        (BACKUPS / bid / "reden.txt").write_text(reason)
        return bid

    # ---------- operaties ----------
    def op_overview(self, a):
        out = {}
        desk = HOME / "botdesk" / "botdesk.json"
        if desk.exists():
            out["botdesk"] = json.loads(desk.read_text())
            out["botdesk_leeftijd_sec"] = int(time.time() - desk.stat().st_mtime)
        gestopt = {k: v for k, v in self.cfg["bots"].items() if v.get("gestopt")}
        codes = {v["botdesk_code"] for v in gestopt.values() if v.get("botdesk_code")}
        if codes and isinstance(out.get("botdesk"), dict) and isinstance(out["botdesk"].get("bots"), list):
            out["botdesk"]["bots"] = [b for b in out["botdesk"]["bots"] if b.get("code") not in codes]
        out["bots"] = {k: v.get("beschrijving", "") for k, v in self.cfg["bots"].items() if k not in gestopt}
        if gestopt:
            out["gestopt"] = sorted(gestopt)
        return out

    def op_read_file(self, a):
        p = self.resolve(a["bot"], a["path"])
        return self.scrub(p.read_text(errors="replace")[:MAX_READ])

    def op_tail(self, a):
        p = self.resolve(a["bot"], a["path"])
        n = min(int(a.get("lines", 40)), 400)
        lines = p.read_text(errors="replace").splitlines()[-n:]
        return self.scrub("\n".join(lines))

    def op_list(self, a):
        base = self.bot_dir(a["bot"])
        sub = self.resolve(a["bot"], a.get("path", "."))
        out = []
        for p in sorted(sub.iterdir()):
            if p.name in {".venv", "venv", "node_modules", "__pycache__", ".git"}:
                continue
            if guard.is_denied(p.name):
                continue
            out.append(("d " if p.is_dir() else "f ") + str(p.relative_to(base)))
        return "\n".join(out[:300])

    def op_write_file(self, a):
        p = self.resolve(a["bot"], a["path"])
        old = p.read_text(errors="replace") if p.exists() else ""
        new = a["content"]
        bad = guard.check_change(self.rel_key(a["bot"], p), old, new, self.rules)
        if bad:
            return {"ok": False, "geweigerd": bad}
        bid = self.backup(p, a.get("reason", ""))
        tmp = p.with_suffix(p.suffix + ".jonas-tmp")
        tmp.write_text(new)
        os.replace(tmp, p)
        return {"ok": True, "backup": bid}

    def op_edit(self, a):
        p = self.resolve(a["bot"], a["path"])
        old = p.read_text(errors="replace")
        if old.count(a["old"]) != 1:
            return {"ok": False, "fout": f"oude tekst komt {old.count(a['old'])}x voor, moet precies 1x"}
        return self.op_write_file({**a, "content": old.replace(a["old"], a["new"], 1)})

    def op_rollback(self, a):
        src_root = BACKUPS / a["backup"]
        if not src_root.exists():
            return {"ok": False, "fout": "backup bestaat niet"}
        restored = []
        for f in src_root.rglob("*"):
            if f.is_file() and f.name != "reden.txt":
                target = HOME / f.relative_to(src_root)
                shutil.copy2(f, target)
                restored.append(str(target.relative_to(HOME)))
        return {"ok": True, "hersteld": restored}

    def op_backups(self, a):
        if not BACKUPS.exists():
            return []
        out = []
        for d in sorted(BACKUPS.iterdir())[-30:]:
            reden = (d / "reden.txt").read_text() if (d / "reden.txt").exists() else ""
            out.append({"id": d.name, "reden": reden})
        return out

    def op_run(self, a):
        base = self.bot_dir(a["bot"])
        snap = self.snapshot(a["bot"])
        try:
            r = subprocess.run(
                ["bash", "-lc", a["cmd"]], cwd=base, capture_output=True, text=True,
                timeout=min(int(a.get("timeout", 60)), 120),
            )
            out = {"exit": r.returncode, "stdout": self.scrub(r.stdout[-8000:]), "stderr": self.scrub(r.stderr[-4000:])}
        except subprocess.TimeoutExpired:
            out = {"exit": None, "fout": "time-out"}
        bad = self.verify_and_restore(snap)
        if bad:
            out["geweigerd"] = bad
        return out

    def _launchctl(self, *args):
        r = subprocess.run(["launchctl", *args], capture_output=True, text=True)
        return {"exit": r.returncode, "uit": (r.stdout + r.stderr).strip()[-400:]}

    def op_restart(self, a):
        res = []
        for label in self.cfg["bots"][a["bot"]].get("launchd", []):
            res.append({label: self._launchctl("kickstart", "-k", f"gui/{self.uid}/{label}")})
        return res or "deze bot draait niet via launchd, gebruik run"

    def op_stop(self, a):
        res = []
        for label in self.cfg["bots"][a["bot"]].get("launchd", []):
            res.append({label: self._launchctl("bootout", f"gui/{self.uid}/{label}")})
        for pat in self.cfg["bots"][a["bot"]].get("pgrep", []):
            subprocess.run(["pkill", "-f", pat])
            res.append({pat: "gestopt"})
        return res

    def op_start(self, a):
        res = []
        for label in self.cfg["bots"][a["bot"]].get("launchd", []):
            plist = HOME / "Library" / "LaunchAgents" / f"{label}.plist"
            res.append({label: self._launchctl("bootstrap", f"gui/{self.uid}", str(plist))})
        return res

    def op_reset_noodstop(self, a):
        """Alleen via de knop van Mo (de server vraagt hem om een vaste zin). Het model kan dit niet aanroepen."""
        if a.get("bevestigd") != "MO":
            return {"ok": False, "fout": "alleen Mo mag een noodstop opheffen"}
        reset = []
        for p in self.bot_dir(a["bot"]).rglob("*status*.json"):
            if ".venv" in p.parts:
                continue
            try:
                data = json.loads(p.read_text())
            except Exception:
                continue
            keys = [k for k, v in data.items() if "nood" in k.lower() and v is True] if isinstance(data, dict) else []
            if keys:
                self.backup(p, "noodstop opgeheven door Mo")
                for k in keys:
                    data[k] = False
                p.write_text(json.dumps(data, indent=2, ensure_ascii=False))
                reset.append(f"{p.name}: {', '.join(keys)}")
        return {"ok": True, "opgeheven": reset}

    def op_kill_all(self, a):
        return {b: self.op_stop({"bot": b}) for b in self.cfg["bots"] if self.cfg["bots"][b].get("stoppable", True)}

    # ---------- dispatch ----------
    def handle(self, msg: dict) -> dict:
        op, args = msg["op"], msg.get("args", {})
        fn = getattr(self, f"op_{op}", None)
        if not fn:
            return {"id": msg["id"], "ok": False, "fout": f"onbekende operatie {op}"}
        try:
            return {"id": msg["id"], "ok": True, "result": fn(args)}
        except Exception as e:  # noqa: BLE001
            return {"id": msg["id"], "ok": False, "fout": str(e)}


async def main():
    cfg = load_config()
    bridge = Bridge(cfg)
    url = cfg["server_url"]
    while True:
        try:
            async with websockets.connect(url, additional_headers={"Authorization": f"Bearer {cfg['token']}"}, ping_interval=20, ssl=_ssl_ctx(url)) as ws:
                print("verbonden met", url, flush=True)
                async for raw in ws:
                    reply = await asyncio.to_thread(bridge.handle, json.loads(raw))
                    await ws.send(json.dumps(reply))
        except Exception as e:  # noqa: BLE001
            print("verbinding weg:", e, "- opnieuw over 5 sec", flush=True)
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
