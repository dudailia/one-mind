"""Noise guard vs hard-coded seeds (v2.sandbox2), recipes, and the generator end to end with a fake model."""

from __future__ import annotations

import json

import numpy as np
import pytest

from v2 import gen as G
from v2 import metrics as M
from v2.engine import V2MarketConfig
from v2.evalpool import pool_measures, replay_pools
from v2.recipe_lib import PLACEHOLDERS, build_prompt, lint_template, list_recipes, load_recipe, summary_line

SEEDED_NOISE = """
# Strategy: trades on a hard-coded random stream, gated by a market signal.
class Strategy:
    def __init__(self, params):
        self.rng = np.random.default_rng(42)
        self.last = None
    def on_tick(self, obs):
        m = obs["mid"]
        out = []
        if self.last is not None and self.rng.random() < 0.5:
            side = "buy" if self.rng.random() < 0.5 else "sell"
            out = [{"side": side, "type": "market", "qty": 3}]
        self.last = m
        return out
"""

MARKET_ONLY = """
# Strategy: short-term momentum on the mid.
class Strategy:
    def __init__(self, params):
        self.last = None
    def on_tick(self, obs):
        m = obs["mid"]
        out = []
        if self.last is not None:
            if m > self.last:
                out = [{"side": "buy", "type": "market", "qty": 5}]
            elif m < self.last:
                out = [{"side": "sell", "type": "market", "qty": 5}]
        self.last = m
        return out
"""


def test_hard_coded_seed_is_caught_by_noise_guard():
    r = replay_pools([("t/noise", SEEDED_NOISE), ("t/mom", MARKET_ONLY)], [7000, 7001], 800, workers=1)
    pm = pool_measures(r["pos_a"], r["pos_b"], 10, 2)
    assert pm["idle_info"]["reason"] == ["noise", ""]
    assert pm["idle_info"]["self_agreement"][1] == pytest.approx(1.0)


def test_idle_mask_without_second_replay_does_not_flag_noise():
    rng = np.random.default_rng(0)
    beh = [rng.standard_normal((100, 3)) for _ in range(3)]
    out = M.idle_mask(beh, None)
    assert out["reason"] == ["", "", ""] and not out["noise_guard_applied"]


def test_all_recipes_lint_clean_and_are_deterministic():
    for rid in list_recipes():
        r = load_recipe(rid)
        assert lint_template(r) == [], rid
        a = build_prompt(r, "search", 5, ["x"] if r.sequential else None)
        b = build_prompt(r, "search", 5, ["x"] if r.sequential else None)
        assert a == b
        assert not any("{" + ph + "}" in a[0] for ph in PLACEHOLDERS)  # every placeholder filled


def test_slots_get_distinct_list_items_and_final_differs_from_search():
    r = load_recipe("R03_taxonomy")
    fams = [build_prompt(r, "search", k)[1]["family"] for k in range(16)]
    assert len(set(fams)) == 16
    assert [build_prompt(r, "final", k)[1]["family"] for k in range(16)] != fams


def test_lint_rejects_digits_and_code():
    r = load_recipe("R02_plain_active")
    r.template = r.template + "\nUse a lookback of 20 steps."
    assert "digits outside placeholders" in lint_template(r)
    r.template = r.template.replace("20", "") + "\n```python\nx\n```"
    assert "code in template" in lint_template(r)


def test_summary_line():
    assert summary_line(MARKET_ONLY.lstrip()) == "short-term momentum on the mid."
    assert summary_line("x = 1") == "(no summary line)"


def test_generator_end_to_end_with_fake_model(tmp_path, monkeypatch):
    """Runs a critic batch (sequential, revisions, process pool) and a parallel batch without any model call."""
    monkeypatch.setattr(G, "RAW", tmp_path / "raw")
    monkeypatch.setattr(G, "BOTS", tmp_path / "bots")
    monkeypatch.setattr(G, "CALLS", tmp_path / "raw" / "calls.jsonl")
    monkeypatch.setenv("ONE_MIND_MAX_CALLS", "40")
    replies = {"n": 0}

    def fake_run(cmd, input, capture_output, text, cwd, env, timeout):  # noqa: A002
        assert "ANTHROPIC_API_KEY" not in env and cmd[cmd.index("--model") + 1] == "claude-opus-5-5"
        replies["n"] += 1
        code = MARKET_ONLY if replies["n"] % 3 else "def broken(:\n"
        out = {"result": f"```python\n{code}```", "is_error": False, "modelUsage": {"claude-opus-5-5": {}},
               "session_id": f"s{replies['n']}", "num_turns": 1}

        class P:
            returncode, stdout, stderr = 0, json.dumps(out), ""
        return P()

    monkeypatch.setattr(G.subprocess, "run", fake_run)
    monkeypatch.setattr(G.time, "sleep", lambda s: None)
    rc = G.run("search", ["R07_critic", "R02_plain_active"], None, 3, 2)
    assert rc == 0
    calls = [json.loads(x) for x in (tmp_path / "raw" / "calls.jsonl").read_text().splitlines()]
    assert len(calls) == replies["n"] and all(c["phase"] == "search" for c in calls)
    st = json.loads((tmp_path / "raw" / "search" / "R07_critic" / "status.json").read_text())
    assert all(e["final"] for e in st["slots"].values())
    # identical momentum bots: the critic must flag the 2nd and 3rd valid bots as too similar and ask for a revision
    kinds = [a["kind"] for e in st["slots"].values() for a in e["attempts"]]
    assert "revision" in kinds
    for e in st["slots"].values():
        if e["valid"]:
            assert (tmp_path / "bots" / "search" / "R07_critic" / f"{e['bot_file'].split('/')[-1]}").exists()
    assert V2MarketConfig().band_pct == 0.05


LIMIT_REPLY = {"is_error": True, "api_error_status": 429, "api_error": "usage_limit_reached", "modelUsage": {},
               "result": "You've hit your 5-hour limit · resets 6:50pm (America/New_York)", "terminal_reason": "api_error"}


def test_usage_limit_reply_is_detected():
    assert G.is_limit_reply(LIMIT_REPLY, LIMIT_REPLY["result"], "")
    assert G.is_limit_reply({}, "You've hit your 5-hour limit", "")
    assert not G.is_limit_reply({"is_error": True}, "SyntaxError somewhere", "")


def test_limit_replies_back_off_and_repair_resumes(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "RAW", tmp_path / "raw")
    monkeypatch.setattr(G, "BOTS", tmp_path / "bots")
    monkeypatch.setattr(G, "CALLS", tmp_path / "raw" / "calls.jsonl")
    monkeypatch.setenv("ONE_MIND_MAX_CALLS", "40")
    n = {"i": 0}

    def fake_run(cmd, input, capture_output, text, cwd, env, timeout):  # noqa: A002
        n["i"] += 1
        out = LIMIT_REPLY if n["i"] <= 2 else {"result": f"```python\n{MARKET_ONLY}```", "is_error": False,
                                                 "modelUsage": {"claude-opus-5-5": {}}}

        class P:
            returncode, stdout, stderr = (1 if n["i"] <= 2 else 0), json.dumps(out), ""
        return P()

    waits = []
    monkeypatch.setattr(G.subprocess, "run", fake_run)
    monkeypatch.setattr(G.time, "sleep", lambda s: waits.append(s))
    assert G.run("search", ["R02_plain_active"], None, 1, 1) == 0
    st = json.loads((tmp_path / "raw" / "search" / "R02_plain_active" / "status.json").read_text())
    e = st["slots"]["R02_plain_active_s01"]
    assert e["valid"] and [a["kind"] for a in e["attempts"]] == ["first"]  # limit replies never became attempts
    assert G.BACKOFF[0] in waits and G.limit_calls() == {1, 2}
    # A slot whose recorded attempt was a limit reply is reopened by repair and resumed at that attempt
    e["attempts"][0]["call"] = 1
    e["attempts"][0]["valid"] = False
    (tmp_path / "raw" / "search" / "R02_plain_active" / "status.json").write_text(json.dumps(st))
    G.repair_limits()
    st2 = json.loads((tmp_path / "raw" / "search" / "R02_plain_active" / "status.json").read_text())
    e2 = st2["slots"]["R02_plain_active_s01"]
    assert not e2.get("final") and e2["attempts"] == [] and len(e2["discarded_usage_limit_attempts"]) == 1
    assert G.run("search", ["R02_plain_active"], None, 1, 1) == 0
    e3 = json.loads((tmp_path / "raw" / "search" / "R02_plain_active" / "status.json").read_text())["slots"][
        "R02_plain_active_s01"]
    assert e3["valid"] and e3["discarded_usage_limit_attempts"]


def test_stop_during_revision_keeps_the_first_attempt(tmp_path, monkeypatch):
    """DV3: a usage-limit stop during a slot's revision must not lose its valid first attempt; the resume reuses it and
    makes only the revision call (the bug redrew the slot from scratch)."""
    monkeypatch.setattr(G, "RAW", tmp_path / "raw")
    monkeypatch.setattr(G, "BOTS", tmp_path / "bots")
    monkeypatch.setattr(G, "CALLS", tmp_path / "raw" / "calls.jsonl")
    monkeypatch.setenv("ONE_MIND_MAX_CALLS", "40")
    mode = {"limit_after": 2, "n": 0}

    def fake_run(cmd, input, capture_output, text, cwd, env, timeout):  # noqa: A002
        mode["n"] += 1
        lim = mode["limit_after"] is not None and mode["n"] > mode["limit_after"]
        out = LIMIT_REPLY if lim else {"result": f"```python\n{MARKET_ONLY}```", "is_error": False,
                                       "modelUsage": {"claude-opus-5-5": {}}}

        class P:
            returncode, stdout, stderr = (1 if lim else 0), json.dumps(out), ""
        return P()

    monkeypatch.setattr(G.subprocess, "run", fake_run)
    monkeypatch.setattr(G.time, "sleep", lambda s: None)
    G.run("search", ["R07_critic"], None, 2, 1)  # slot 2's first attempt is valid but too similar; its revision hits the limit
    sf = tmp_path / "raw" / "search" / "R07_critic" / "status.json"
    e = json.loads(sf.read_text())["slots"]["R07_critic_s02"]
    assert not e["final"] and [(a["kind"], a["call"], a["valid"]) for a in e["attempts"]] == [("first", 2, True)]
    mode["limit_after"] = None
    assert G.run("search", ["R07_critic"], None, 2, 1) == 0
    e = json.loads(sf.read_text())["slots"]["R07_critic_s02"]
    assert e["final"] and [a["kind"] for a in e["attempts"]] == ["first", "revision"]
    assert e["attempts"][0]["call"] == 2  # the original first attempt, not a redraw
    calls = [json.loads(x) for x in (tmp_path / "raw" / "calls.jsonl").read_text().splitlines()]
    assert [c["kind"] for c in calls if c["slot"] == "R07_critic_s02" and not c["rate_limited"]] == ["first", "revision"]
