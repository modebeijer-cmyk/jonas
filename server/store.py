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
    c.execute("CREATE TABLE IF NOT EXISTS metingen (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, soort TEXT, ms INT, extra TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS meldingen (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, tekst TEXT, soort TEXT, gezien INT DEFAULT 0)")
    c.execute("CREATE TABLE IF NOT EXISTS wensen (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, wens TEXT, reden TEXT, nodig TEXT, aantal INT DEFAULT 1, status TEXT DEFAULT 'open')")
    if "issue" not in [r[1] for r in c.execute("PRAGMA table_info(wensen)").fetchall()]:
        c.execute("ALTER TABLE wensen ADD COLUMN issue INT DEFAULT 0")
    if "link" not in [r[1] for r in c.execute("PRAGMA table_info(wensen)").fetchall()]:
        c.execute("ALTER TABLE wensen ADD COLUMN link TEXT DEFAULT ''")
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


def wens_issue(nr: int, nummer: int, link: str = "") -> None:
    """De wens staat nu als issue bij Claude; hij blijft open tot hij echt opgelost is."""
    with _conn() as c:
        c.execute("UPDATE wensen SET issue=?, link=?, status='verstuurd' WHERE id=?", (int(nummer), link[:300], int(nr)))


def wens(nr: int) -> dict | None:
    for w in wensen(alleen_open=False):
        if w["id"] == int(nr):
            return w
    return None


def wens_status(nr: int, status: str) -> dict:
    with _conn() as c:
        n = c.execute("UPDATE wensen SET status=? WHERE id=?", (status, int(nr))).rowcount
    return {"bijgewerkt": bool(n)}


def wens_sluit(trefwoorden: tuple, reden: str = "") -> int:
    """Sluit open wensen waar een van de trefwoorden in staat (hoofdletterongevoelig)."""
    n = 0
    with _conn() as c:
        for id_, wens in c.execute("SELECT id, wens FROM wensen WHERE status='open'").fetchall():
            if any(t.lower() in wens.lower() for t in trefwoorden):
                c.execute("UPDATE wensen SET status='opgelost', nodig=? WHERE id=?", (reden[:300] or "opgelost", id_))
                n += 1
    return n


def wensen(alleen_open: bool = True) -> list:
    with _conn() as c:
        q = ("SELECT id, ts, wens, reden, nodig, aantal, status, issue, link FROM wensen"
             + (" WHERE status IN ('open','verstuurd','wacht-op-mo')" if alleen_open else "") + " ORDER BY aantal DESC, id")
        rows = c.execute(q).fetchall()
    return [{"id": r[0], "datum": time.strftime("%d-%m-%Y", time.localtime(r[1])), "wens": r[2], "reden": r[3], "nodig": r[4],
             "aantal": r[5], "status": r[6], "issue": r[7], "link": r[8] or ""} for r in rows]


def wensen_markdown() -> str:
    w = wensen()
    if not w:
        return "Jonas: wensenlijst is leeg."
    uit = ["# Jonas: wensenlijst (dit kan hij nog niet)", "", "Graag oplossen. Per punt: wat Mo wilde, waarom het niet lukte, wat er nodig is.", ""]
    for x in w:
        extra = f" — al naar Claude gestuurd: {x['link']}" if x["status"] == "verstuurd" else ""
        uit.append(f"{x['id']}. **{x['wens']}** (gevraagd {x['aantal']}x, laatst {x['datum']}){extra}")
        uit.append(f"   - Waarom niet: {x['reden']}")
        uit.append(f"   - Nodig: {x['nodig']}")
    return "\n".join(uit)


# ---------- metingen: waar gaat de tijd heen (opname, herkennen, denken, stem) ----------
def meet(soort: str, ms: float, extra=None) -> None:
    """Eén stap van een beurt, in milliseconden. Zonder dit is 'het is traag' een gevoel en geen feit."""
    try:
        with _conn() as c:
            c.execute("INSERT INTO metingen (ts, soort, ms, extra) VALUES (?,?,?,?)",
                      (time.time(), soort[:40], int(ms), json.dumps(extra, ensure_ascii=False)[:500] if extra is not None else None))
    except Exception:
        pass


def tijden(uren: float = 24.0) -> dict:
    """Gemiddelde en slechtste tijd per stap over de afgelopen uren, plus het aantal metingen."""
    sinds = time.time() - uren * 3600
    with _conn() as c:
        rows = c.execute("SELECT soort, COUNT(*), AVG(ms), MAX(ms) FROM metingen WHERE ts>=? GROUP BY soort ORDER BY AVG(ms) DESC", (sinds,)).fetchall()
    return {"uren": uren, "stappen": [{"stap": r[0], "aantal": r[1], "gemiddeld_s": round(r[2] / 1000, 2), "langste_s": round(r[3] / 1000, 2)} for r in rows]}


def laatste_beurten(n: int = 10) -> list:
    """De laatste beurten met hun tijden, zodat te zien is welke stap traag was."""
    with _conn() as c:
        rows = c.execute("SELECT ts, soort, ms, extra FROM metingen ORDER BY id DESC LIMIT ?", (int(n) * 6,)).fetchall()
    return [{"tijd": time.strftime("%H:%M:%S", time.localtime(r[0])), "stap": r[1], "s": round(r[2] / 1000, 2), "extra": r[3]} for r in rows]


# ---------- meldingen: wat Jonas aan Mo wil zeggen (klaar met een taak, kosten, fout) ----------
def meld(tekst: str, soort: str = "melding") -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO meldingen (ts, tekst, soort) VALUES (?,?,?)", (time.time(), " ".join(tekst.split())[:500], soort[:30]))
    return cur.lastrowid


def open_meldingen(markeer: bool = True) -> list:
    with _conn() as c:
        rows = c.execute("SELECT id, ts, tekst, soort FROM meldingen WHERE gezien=0 ORDER BY id").fetchall()
        if markeer and rows:
            c.execute("UPDATE meldingen SET gezien=1 WHERE id<=?", (rows[-1][0],))
    return [{"id": r[0], "tijd": time.strftime("%H:%M", time.localtime(r[1])), "tekst": r[2], "soort": r[3]} for r in rows]


# ---------- kosten: schatting in euro, met meldingen bij 50, 100 en 200 ----------
# Prijzen per miljoen tokens in dollar; pas aan als Anthropic ze wijzigt.
PRIJS_IN, PRIJS_UIT, DOLLAR = 3.0, 15.0, 0.92
GRENZEN = (50, 100, 200, 400, 800)


def euro(tin: int, tout: int) -> float:
    return round((tin / 1e6 * PRIJS_IN + tout / 1e6 * PRIJS_UIT) * DOLLAR, 2)


def kosten() -> dict:
    """Kosten van deze maand en van vandaag (schatting), plus het gemiddelde van de dagen ervoor."""
    maand = time.mktime(time.strptime(time.strftime("%Y-%m-01"), "%Y-%m-%d"))
    vandaag = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    with _conn() as c:
        m = c.execute("SELECT COALESCE(SUM(tin),0), COALESCE(SUM(tout),0) FROM usage WHERE ts>=?", (maand,)).fetchone()
        d = c.execute("SELECT COALESCE(SUM(tin),0), COALESCE(SUM(tout),0) FROM usage WHERE ts>=?", (vandaag,)).fetchone()
        eerder = c.execute("SELECT COALESCE(SUM(tin),0), COALESCE(SUM(tout),0), COUNT(DISTINCT date(ts,'unixepoch')) FROM usage WHERE ts>=? AND ts<?", (maand, vandaag)).fetchone()
    dagen = max(1, eerder[2])
    return {"maand_euro": euro(*m), "vandaag_euro": euro(*d), "gemiddelde_dag_euro": round(euro(eerder[0], eerder[1]) / dagen, 2),
            "tokens_in": m[0], "tokens_uit": m[1], "schatting": True}


def kosten_controle() -> list:
    """Meldt een overschreden grens (eenmalig per maand) en een ongewone dagpiek (eenmalig per dag)."""
    k, nieuw = kosten(), []
    maand = time.strftime("%Y-%m")
    with _conn() as c:
        gemeld = {r[0] for r in c.execute("SELECT detail FROM log WHERE soort='kostenmelding' AND ts>=?",
                                          (time.mktime(time.strptime(maand + "-01", "%Y-%m-%d")),)).fetchall()}
    for g in GRENZEN:
        sleutel = json.dumps(f"grens-{g}-{maand}")
        if k["maand_euro"] >= g and sleutel not in gemeld:
            log("kostenmelding", f"grens-{g}-{maand}")
            nieuw.append(f"De kosten van deze maand staan op ongeveer {k['maand_euro']:.0f} euro (grens van {g} voorbij).")
    piek = json.dumps("piek-" + time.strftime("%Y-%m-%d"))
    if (k["gemiddelde_dag_euro"] >= 1 and k["vandaag_euro"] > 3 * k["gemiddelde_dag_euro"] and piek not in gemeld):
        log("kostenmelding", "piek-" + time.strftime("%Y-%m-%d"))
        nieuw.append(f"Vandaag is ongewoon duur: ongeveer {k['vandaag_euro']:.2f} euro, tegen {k['gemiddelde_dag_euro']:.2f} euro op een gewone dag.")
    for t in nieuw:
        meld(t, "kosten")
    return nieuw
