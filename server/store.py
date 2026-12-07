"""Logboek en verbruik in SQLite."""
import json
import os
import sqlite3
import time

DB = os.environ.get("JONAS_DB", "/var/lib/jonas/jonas.db")


def _conn():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB)
    c.execute("CREATE TABLE IF NOT EXISTS log (ts REAL, soort TEXT, detail TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS usage (ts REAL, model TEXT, tin INT, tout INT)")
    c.execute("CREATE TABLE IF NOT EXISTS lessen (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, tekst TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS wensen (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, wens TEXT, reden TEXT, nodig TEXT, aantal INT DEFAULT 1, status TEXT DEFAULT 'open')")
    return c


def log(soort: str, detail) -> None:
    with _conn() as c:
        c.execute("INSERT INTO log VALUES (?,?,?)", (time.time(), soort, json.dumps(detail, ensure_ascii=False)[:4000]))


def recent(n: int = 50) -> list:
    with _conn() as c:
        rows = c.execute("SELECT ts, soort, detail FROM log ORDER BY ts DESC LIMIT ?", (n,)).fetchall()
    return [{"ts": r[0], "soort": r[1], "detail": r[2]} for r in rows]


def add_usage(model: str, tin: int, tout: int) -> None:
    with _conn() as c:
        c.execute("INSERT INTO usage VALUES (?,?,?,?)", (time.time(), model, tin, tout))


def month_usage() -> dict:
    start = time.mktime(time.strptime(time.strftime("%Y-%m-01"), "%Y-%m-%d"))
    with _conn() as c:
        tin, tout = c.execute("SELECT COALESCE(SUM(tin),0), COALESCE(SUM(tout),0) FROM usage WHERE ts>=?", (start,)).fetchone()
    return {"tokens_in": tin, "tokens_uit": tout}


# ---------- lessen: wat Jonas van Mo's gesprekken leert ----------
def les_toevoegen(tekst: str) -> dict:
    tekst = " ".join(tekst.split())[:300]
    with _conn() as c:
        if c.execute("SELECT 1 FROM lessen WHERE lower(tekst)=lower(?)", (tekst,)).fetchone():
            return {"les": "stond er al"}
        cur = c.execute("INSERT INTO lessen (ts, tekst) VALUES (?,?)", (time.time(), tekst))
    return {"les_nr": cur.lastrowid, "opgeslagen": tekst}


def les_vergeten(nr: int) -> dict:
    with _conn() as c:
        n = c.execute("DELETE FROM lessen WHERE id=?", (int(nr),)).rowcount
    return {"vergeten": bool(n)}


def lessen(n: int = 40) -> list:
    with _conn() as c:
        return [{"id": r[0], "tekst": r[1]} for r in c.execute("SELECT id, tekst FROM lessen ORDER BY id DESC LIMIT ?", (n,)).fetchall()][::-1]


def lessen_tekst(limiet: int = 2500) -> str:
    regels = [f"- {x['tekst']}" for x in lessen()]
    tekst = "\n".join(regels)
    while len(tekst) > limiet and regels:
        regels.pop(0)
        tekst = "\n".join(regels)
    return tekst


# ---------- wensenlijst: wat Jonas nog niet kan ----------
def wens_toevoegen(wens: str, reden: str, nodig: str) -> dict:
    wens, reden, nodig = " ".join(wens.split())[:200], " ".join(reden.split())[:300], " ".join(nodig.split())[:300]
    with _conn() as c:
        r = c.execute("SELECT id FROM wensen WHERE lower(wens)=lower(?) AND status='open'", (wens,)).fetchone()
        if r:
            c.execute("UPDATE wensen SET aantal=aantal+1, ts=? WHERE id=?", (time.time(), r[0]))
            return {"wens_nr": r[0], "al_op_de_lijst": True}
        cur = c.execute("INSERT INTO wensen (ts, wens, reden, nodig) VALUES (?,?,?,?)", (time.time(), wens, reden, nodig))
    return {"wens_nr": cur.lastrowid, "op_de_lijst_gezet": True}


def wens_status(nr: int, status: str) -> dict:
    with _conn() as c:
        n = c.execute("UPDATE wensen SET status=? WHERE id=?", (status, int(nr))).rowcount
    return {"bijgewerkt": bool(n)}


def wensen(alleen_open: bool = True) -> list:
    with _conn() as c:
        q = "SELECT id, ts, wens, reden, nodig, aantal, status FROM wensen" + (" WHERE status='open'" if alleen_open else "") + " ORDER BY aantal DESC, id"
        rows = c.execute(q).fetchall()
    return [{"id": r[0], "datum": time.strftime("%d-%m-%Y", time.localtime(r[1])), "wens": r[2], "reden": r[3], "nodig": r[4], "aantal": r[5], "status": r[6]} for r in rows]


def wensen_markdown() -> str:
    w = wensen()
    if not w:
        return "Jonas: wensenlijst is leeg."
    uit = ["# Jonas: wensenlijst (dit kan hij nog niet)", "", "Graag oplossen. Per punt: wat Mo wilde, waarom het niet lukte, wat er nodig is.", ""]
    for x in w:
        uit.append(f"{x['id']}. **{x['wens']}** (gevraagd {x['aantal']}x, laatst {x['datum']})")
        uit.append(f"   - Waarom niet: {x['reden']}")
        uit.append(f"   - Nodig: {x['nodig']}")
    return "\n".join(uit)
