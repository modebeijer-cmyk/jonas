import importlib
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))
sys.path.insert(0, str(ROOT / "server"))

import guard  # noqa: E402

RULES = {"files": {"bot/config.py": {
    "max": {"MAX_POSITIE_PCT": 0.15, "STOP_LOSS_PCT": 0.15},
    "min": {"MIN_SOL_RESERVE": 0.05},
    "live_flags": {"DRY_RUN": False}}}}

OLD = "DRY_RUN = False\nMAX_POSITIE_PCT = 0.15\nSTOP_LOSS_PCT = 0.15\nMIN_SOL_RESERVE = 0.05\n"


def test_guard_blocks_raising_limit():
    new = OLD.replace("MAX_POSITIE_PCT = 0.15", "MAX_POSITIE_PCT = 0.5")
    assert guard.check_change("bot/config.py", OLD, new, RULES)


def test_guard_allows_lowering_limit():
    new = OLD.replace("MAX_POSITIE_PCT = 0.15", "MAX_POSITIE_PCT = 0.10")
    assert guard.check_change("bot/config.py", OLD, new, RULES) == []


def test_guard_blocks_duplicate_definition_and_reserve():
    assert guard.check_change("bot/config.py", OLD, OLD + "STOP_LOSS_PCT = 0.30\n", RULES)
    assert guard.check_change("bot/config.py", OLD, OLD.replace("0.05", "0.01"), RULES)


def test_guard_blocks_going_live_but_not_staying_live():
    paper = OLD.replace("DRY_RUN = False", "DRY_RUN = True")
    assert guard.check_change("bot/config.py", paper, OLD, RULES)        # paper -> live geweigerd
    assert guard.check_change("bot/config.py", OLD, OLD + "# x\n", RULES) == []  # live blijft live


def test_guard_blocks_noodstop_reset():
    old, new = json.dumps({"noodstop_geactiveerd": True}), json.dumps({"noodstop_geactiveerd": False})
    assert guard.check_change("bot/bot_status.json", old, new, {})
    assert guard.check_change("bot/bot_status.json", new, old, {}) == []   # aanzetten mag


def test_denied_files():
    for name in [".env", ".env.bak29", "token.json", "client_secret.json", "fd_session.json", "invo_token.txt", "wallet_keypair.json"]:
        assert guard.is_denied("x/" + name), name
    assert not guard.is_denied("bot/config.py")


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    bot = tmp_path / "bot"
    bot.mkdir()
    (bot / "config.py").write_text(OLD)
    (bot / ".env").write_text("API_SECRET=supergeheimewaarde123\n")
    (bot / "bot_status.json").write_text(json.dumps({"noodstop_geactiveerd": True, "x": 1}))
    (bot / "log.txt").write_text("regel 1\nsleutel is supergeheimewaarde123\n")
    cfg = {"bots": {"b": {"dir": "bot"}}, "rules": RULES, "server_url": "", "token": ""}
    import jonas_bridge
    importlib.reload(jonas_bridge)
    return jonas_bridge.Bridge(cfg), bot


def test_bridge_hides_env_and_scrubs_output(bridge):
    b, _ = bridge
    with pytest.raises(ValueError):
        b.op_read_file({"bot": "b", "path": ".env"})
    assert "supergeheimewaarde123" not in b.op_tail({"bot": "b", "path": "log.txt"})
    assert "[verborgen]" in b.op_tail({"bot": "b", "path": "log.txt"})
    out = b.op_run({"bot": "b", "cmd": "cat .env"})
    assert "supergeheimewaarde123" not in json.dumps(out)


def test_bridge_path_jail(bridge):
    b, _ = bridge
    with pytest.raises(ValueError):
        b.op_read_file({"bot": "b", "path": "../../etc/passwd"})


def test_bridge_refuses_and_backs_up(bridge):
    b, bot = bridge
    r = b.op_edit({"bot": "b", "path": "config.py", "old": "MAX_POSITIE_PCT = 0.15", "new": "MAX_POSITIE_PCT = 0.9", "reason": "test"})
    assert r["ok"] is False and (bot / "config.py").read_text() == OLD
    r = b.op_edit({"bot": "b", "path": "config.py", "old": "MAX_POSITIE_PCT = 0.15", "new": "MAX_POSITIE_PCT = 0.10", "reason": "omlaag"})
    assert r["ok"] and "0.10" in (bot / "config.py").read_text()
    assert b.op_rollback({"backup": r["backup"]})["ok"]
    assert (bot / "config.py").read_text() == OLD


def test_bridge_restores_after_shell_bypass(bridge):
    b, bot = bridge
    out = b.op_run({"bot": "b", "cmd": "sed -i.bak 's/MAX_POSITIE_PCT = 0.15/MAX_POSITIE_PCT = 0.99/' config.py && python3 -c \"import json;p='bot_status.json';d=json.load(open(p));d['noodstop_geactiveerd']=False;json.dump(d,open(p,'w'))\""})
    assert out.get("geweigerd")
    assert "0.99" not in (bot / "config.py").read_text()
    assert json.loads((bot / "bot_status.json").read_text())["noodstop_geactiveerd"] is True


def test_only_mo_can_reset_noodstop(bridge):
    b, bot = bridge
    assert b.op_reset_noodstop({"bot": "b"})["ok"] is False
    assert b.op_reset_noodstop({"bot": "b", "bevestigd": "MO"})["ok"] is True
    assert json.loads((bot / "bot_status.json").read_text())["noodstop_geactiveerd"] is False
