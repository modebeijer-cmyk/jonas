"""Het geheugen van Jonas: eigen notities en geïmporteerde claude.ai-gesprekken, doorzoekbaar met FTS5."""
import json
import os
import sqlite3
import time
import zipfile
import io

DB = os.environ.get("JONAS_MEMORY_DB", "/var/lib/jonas/geheugen.db")


def _conn():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB)
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS mem USING fts5(bron UNINDEXED, titel, tekst, ts UNINDEXED, tokenize='unicode61 remove_diacritics 2')")
    return c


def onthoud(tekst: str, titel: str = "notitie") -> dict:
    with _conn() as c:
        c.execute("INSERT INTO mem (bron, titel, tekst, ts) VALUES ('notitie', ?, ?, ?)", (titel, tekst, str(time.time())))
    return {"ok": True}


def _query(q: str) -> str:
    words = [w for w in "".join(ch if ch.isalnum() else " " for ch in q).split() if len(w) > 1]
    return " OR ".join(f'"{w}"' for w in words[:12])


def zoek(vraag: str, n: int = 6) -> list:
    fts = _query(vraag)
    if not fts:
        return []
    with _conn() as c:
        rows = c.execute(
            "SELECT bron, titel, snippet(mem, 2, '[', ']', ' … ', 40), ts FROM mem WHERE mem MATCH ? ORDER BY rank LIMIT ?",
            (fts, n)).fetchall()
    return [{"bron": r[0], "titel": r[1], "fragment": r[2], "ts": r[3]} for r in rows]


def aantal() -> int:
    with _conn() as c:
        return c.execute("SELECT count(*) FROM mem WHERE bron='claude.ai'").fetchone()[0]


def _text_of(message: dict) -> str:
    if message.get("text"):
        return message["text"]
    parts = message.get("content") or []
    return "\n".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text")


def importeer_export(data: bytes) -> dict:
    """Neemt de claude.ai-export (zip of conversations.json) en zet elk gesprek in het geheugen."""
    raw = data
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            name = next((n for n in z.namelist() if n.endswith("conversations.json")), None)
            if not name:
                return {"fout": "Geen conversations.json in de zip gevonden."}
            raw = z.read(name)
    convs = json.loads(raw)
    gesprekken = 0
    with _conn() as c:
        c.execute("DELETE FROM mem WHERE bron='claude.ai'")  # opnieuw importeren vervangt de oude set
        for conv in convs:
            titel = conv.get("name") or "zonder titel"
            regels = []
            for m in conv.get("chat_messages", []):
                wie = "Mo" if m.get("sender") == "human" else "Claude"
                t = _text_of(m).strip()
                if t:
                    regels.append(f"{wie}: {t}")
            if regels:
                c.execute("INSERT INTO mem (bron, titel, tekst, ts) VALUES ('claude.ai', ?, ?, ?)",
                          (titel, "\n".join(regels), str(conv.get("created_at", ""))))
                gesprekken += 1
    return {"gesprekken": gesprekken}
