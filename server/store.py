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
