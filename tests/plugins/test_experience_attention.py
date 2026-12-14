from types import SimpleNamespace

from hermes_constants import get_hermes_home
from plugins.experience_ledger import Turn, register
from plugins.experience_ledger.ledger import database, observe_skill, record
from plugins.experience_ledger import automation
from plugins.experience_ledger.attention import attention


def test_recommendation_requires_independent_sessions_and_no_active_change():
    home = get_hermes_home()
    for _ in range(3):
        record(home, Turn("first", calls=3, errors=2), "completed", 1)
    assert "tools" not in {row["id"] for row in attention()}
    record(home, Turn("other", calls=3, errors=2), "interrupted", 1)
    assert "tools" not in {row["id"] for row in attention()}
    record(home, Turn("other", calls=3, errors=2), "completed", 1)
    assert "tools" in {row["id"] for row in attention()}
    with database(home) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='hypotheses'").fetchone()


def test_read_only_digest_and_threshold():
    home = get_hermes_home()
    hooks = {}
    register(SimpleNamespace(register_hook=hooks.__setitem__, register_cli_command=lambda **kwargs: None))
    report = hooks["on_attention"]
    assert report() == []
    record(home, Turn("prior", calls=20), "completed", 1)
    with database(home) as conn:
        conn.execute("UPDATE turns SET recorded=recorded-604801")
        automation.status(conn)
        conn.execute("UPDATE automation SET decision='awaiting_budget'")
    record(home, Turn("current", calls=19, errors=1), "completed", 1)
    assert {r["id"] for r in report()} == {"coding", "budget"}
    record(home, Turn("current", calls=1), "completed", 1)
    assert {r["id"] for r in report()} == {"coding", "budget", "regression"}
    with database(home) as conn:
        assert automation.status(conn)["last_attempt"] is None


def test_skill_edits_and_loads_are_independent_counts():
    observe_skill("patched", "alpha")
    assert "1 skill edit, 0 skill loads" in next(row["message"] for row in attention() if row["id"] == "coding")
    observe_skill("edited", "alpha")
    observe_skill("loaded", "beta")
    assert "2 skill edits, 1 skill load" in next(row["message"] for row in attention() if row["id"] == "coding")
