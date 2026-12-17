"""Crowding scanner (v2/scan.py): fingerprint, neighbours, crowding score, CLI, on short tapes and a tiny archive."""

from __future__ import annotations

import json

import numpy as np
import pytest

from v2 import scan as S
from v2.engine import V2MarketConfig
from v2.tape import make_tape

from .test_v2_guards_gen import MARKET_ONLY, SEEDED_NOISE

CONTRA = MARKET_ONLY.replace('"side": "buy"', '"side": "TMP"').replace('"side": "sell"', '"side": "buy"').replace(
    '"side": "TMP"', '"side": "sell"').replace("short-term momentum", "short-term contrarian")


@pytest.fixture(scope="module")
def small():
    cfg = V2MarketConfig()
    tapes = [make_tape(cfg, s, 600) for s in (7000, 7001)]
    sig = [S.signal_matrix(t) for t in tapes]
    xs, bots = [], []
    for key, src in (("A/mom", MARKET_ONLY), ("A/contra", CONTRA), ("A/noise", SEEDED_NOISE)):
        fp, x = S.fingerprint(S.replay_bot(key, src, tapes, cfg), sig)
        xs.append(x)
        bots.append({"key": key, "pool": "A", "summary": key, "activity": fp.activity, "idle_reason": fp.idle_reason})
    return tapes, (np.stack(xs, axis=1), bots)


def test_scan_finds_twin_and_scores_crowding(small):
    tapes, archive = small
    res = S.scan_source(MARKET_ONLY, tapes=tapes, archive=archive)
    assert res["valid"]
    near = res["neighbours"][0]
    assert near["key"] in ("A/mom", "A/contra") and abs(near["corr"]) > 0.99  # identical or mirror image
    assert res["fingerprint"]["exposures"]["short_momentum"] > 0
    # noise bot is idle in the archive: only mom (same side, r ~ +1) and contra (mirror, r ~ -1) count;
    # crowding counts same-side bots only, the mirror is reported separately
    assert res["n_active_archive"] == 2 and res["n_similar"] == 1 and res["n_mirror"] == 1
    assert res["crowding_score"] > 0 and res["mirror_score"] > 0
    assert res["crowding_score"] + res["mirror_score"] == pytest.approx(100.0)
    assert "Crowding score" in res["explanation"] and "trade against it" in res["explanation"]
    assert res["closest_same_side"]["key"] == "A/mom" and res["closest_against"]["key"] == "A/contra"
    assert "Most similar archived bot: A/mom" in res["explanation"]
    assert "Strongest counterparty: A/contra" in res["explanation"]


def test_scan_excludes_itself_and_reports_idle(small):
    tapes, archive = small
    res = S.scan_source(SEEDED_NOISE, tapes=tapes, archive=archive, exclude="A/noise")
    assert all(n["key"] != "A/noise" for n in res["neighbours"])
    assert res["fingerprint"]["idle_reason"] == "noise"
    assert res["explanation"].startswith("Not scored")


def test_invalid_strategy():
    assert S.scan_source("def x(:\n")["valid"] is False


def test_cli_json(small, monkeypatch, tmp_path, capsys):
    tapes, archive = small
    monkeypatch.setattr(S, "_tapes", lambda cfg=None, seeds=None, steps=S.SCAN_STEPS: tapes)
    monkeypatch.setattr(S, "load_archive", lambda: archive)
    f = tmp_path / "bot.py"
    f.write_text(CONTRA)
    assert S.cli(["scan", str(f), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["neighbours"][0]["corr"] < -0.99 or out["neighbours"][0]["key"] == "A/contra"
