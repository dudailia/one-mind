"""Part 3 generator: v1 prompts, cap, model check, retry rule, resume after a usage limit (fake `claude`)."""

import json
import subprocess
import types
from concurrent.futures import ThreadPoolExecutor

import pytest

from v3 import gen as G

GOOD = "```python\nclass Strategy:\n    def __init__(self, params):\n        pass\n\n    def on_tick(self, obs):\n        return []\n```"
BAD = "```python\nimport os\nclass Strategy:\n    pass\n```"


def fake_validate(code):  # the real one starts a process per bot; test_validation_in_a_worker_thread covers it
    ok = bool(code) and "import os" not in code
    return types.SimpleNamespace(ok=ok, error="" if ok else "import of os is not allowed")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "RAW", tmp_path / "v3" / "generation" / "raw")
    monkeypatch.setattr(G, "BOTS", tmp_path / "v3" / "bots")
    monkeypatch.setattr(G, "ROOT", tmp_path)
    monkeypatch.setattr(G, "_next", {"n": None})
    monkeypatch.setattr(G, "validate", fake_validate)
    G.STOP.clear()
    monkeypatch.setattr("sys.argv", ["gen", "run", "--workers", "4"])
    seen = []

    def install(reply):
        def fake(cmd, input=None, **kw):
            if cmd[1] == "--version":
                return types.SimpleNamespace(stdout="test", returncode=0, stderr="")
            assert "ANTHROPIC_API_KEY" not in kw["env"]
            seen.append(input)
            text, model, err = reply(len(seen), input)
            return types.SimpleNamespace(stdout=json.dumps({"result": text, "is_error": err, "modelUsage": {model: {}}}),
                                         stderr="", returncode=int(err))
        monkeypatch.setattr(subprocess, "run", fake)
    yield install, seen, tmp_path
    G.STOP.clear()


def test_prompts_are_v1_prompts():
    js = G.jobs()
    G.check_prompts(js)
    assert sorted({j["pool"] for j in js}) == ["N56", "P56"] and len(js) == 80
    js[0]["prompt"] += " "
    with pytest.raises(SystemExit):
        G.check_prompts(js)


def test_command_is_v1_command_with_the_new_model():
    a, b = G.V1.claude_cmd("opus"), G.V1.claude_cmd(G.MODEL)
    assert a[:-1] == b[:-1] and b[-1] == "claude-opus-5-6"


def test_full_run_and_bots_byte_identical(env):
    install, seen, root = env
    install(lambda n, p: (GOOD, G.MODEL, False))
    assert G.main() == 0
    assert len(seen) == 80 and len(list((root / "v3/bots").rglob("*.py"))) == 80
    st = G.load_status()
    assert all((root / e["bot_file"]).read_bytes() == (root / e["source_code_file"]).read_bytes() for e in st.values())
    assert sorted(c["call"] for c in G.read_calls()) == list(range(1, 81))


def test_cap_is_never_passed_and_failures_stay(env):
    install, seen, _ = env
    install(lambda n, p: (BAD, G.MODEL, False))
    assert G.main() == 5
    assert len(seen) == 100 == len(G.read_calls())
    assert all(len(e["attempts"]) == 2 and not e["valid"] for e in G.load_status().values() if e.get("final"))


def test_wrong_model_stops_and_is_not_used(env):
    install, seen, root = env
    install(lambda n, p: (GOOD, "claude-opus-5-5", False))
    assert G.main() == 4
    assert len(seen) <= 8 and not list((root / "v3").rglob("bots/*/*.py")) and G.load_status() == {}


def test_usage_limit_stops_then_resumes_without_losing_the_slot(env):
    install, seen, _ = env
    install(lambda n, p: ("You've hit your limit", G.MODEL, True) if n == 10 else (GOOD, G.MODEL, False))
    assert G.main() == 3
    used = len(G.read_calls())
    assert used < 20
    G.STOP.clear()
    G._next["n"] = None
    install(lambda n, p: (GOOD, G.MODEL, False))
    assert G.main() == 0
    st = G.load_status()
    assert len(st) == 80 and all(e["valid"] and len(e["attempts"]) == 1 for e in st.values())
    assert len(G.read_calls()) == 81


def test_validation_in_a_worker_thread():
    with ThreadPoolExecutor(2) as ex:
        good, bad = ex.map(G.validate, [GOOD.split("\n", 1)[1][:-3], BAD.split("\n", 1)[1][:-3]])
    assert good.ok, good.error
    assert not bad.ok and "main thread" not in bad.error
