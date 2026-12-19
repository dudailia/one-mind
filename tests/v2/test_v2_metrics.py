"""Tests for v2/metrics.py (activity-weighted N_eff, guards, search score)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from v2 import metrics as m

ROOT = Path(__file__).resolve().parents[2]


def _beh(x: np.ndarray, n_tapes: int) -> list[np.ndarray]:
    return np.array_split(x, n_tapes)


def test_identical_bots_give_one():
    rng = np.random.default_rng(0)
    s = rng.standard_normal((3000, 1))
    beh = _beh(np.hstack([s] * 6), 3)
    act = np.full((3, 6), 10.0)
    ne, kish = m.weighted_neff(beh, act, np.zeros(6, bool))
    assert ne == pytest.approx(1.0)
    assert kish == pytest.approx(6.0)


def test_independent_equal_weights_close_to_n():
    rng = np.random.default_rng(1)
    beh = _beh(rng.standard_normal((30000, 8)), 10)
    act = np.full((10, 8), 5.0)
    ne, kish = m.weighted_neff(beh, act, np.zeros(8, bool))
    assert kish == pytest.approx(8.0)
    assert 7.9 < ne <= 8.0


def test_unequal_weights_hit_kish_ceiling():
    rng = np.random.default_rng(2)
    beh = _beh(rng.standard_normal((30000, 4)), 10)
    act = np.tile(np.array([100.0, 1.0, 1.0, 1.0]), (10, 1))
    ne, kish = m.weighted_neff(beh, act, np.zeros(4, bool))
    w = np.array([100, 1, 1, 1]) / 103
    assert kish == pytest.approx(1 / (w * w).sum())
    assert ne == pytest.approx(kish, rel=0.01)


def test_idle_bots_drop_out_and_empty_pool_is_zero():
    rng = np.random.default_rng(3)
    beh = _beh(rng.standard_normal((2000, 3)), 2)
    act = np.ones((2, 3))
    assert m.weighted_neff(beh, act, np.ones(3, bool)) == (0.0, 0.0)
    ne, _ = m.weighted_neff(beh, act, np.array([False, True, True]))
    assert ne == pytest.approx(1.0)


def test_noise_and_clock_guards():
    rng = np.random.default_rng(4)
    n_tapes, bins = 6, 500
    market = [rng.standard_normal((bins, 1)) for _ in range(n_tapes)]  # tape-specific signal
    clock = rng.standard_normal((bins, 1))  # same pattern on every tape
    beh_a = [np.hstack([mk, rng.standard_normal((bins, 1)), clock + 0.1 * rng.standard_normal((bins, 1))])
             for mk in market]
    beh_b = [np.hstack([mk, rng.standard_normal((bins, 1)), clock + 0.1 * rng.standard_normal((bins, 1))])
             for mk in market]
    sa = m.self_agreement(beh_a, beh_b)
    assert sa[0] == pytest.approx(1.0)
    assert abs(sa[1]) < 0.1
    ca = m.clock_agreement(beh_a)
    assert abs(ca[0]) < 0.1 and ca[2] > 0.9
    idle = m.idle_mask(beh_a, sa)
    assert idle["reason"] == ["", "noise", "clock"]
    off = m.idle_mask(beh_a, sa, guards=False)
    assert off["reason"] == ["", "", ""]


def test_failed_and_zero_variance_slots_are_idle_and_count_in_median():
    beh = [np.array([[1.0, 0.0, 2.0], [-1.0, 0.0, 0.0]])] * 2
    idle = m.idle_mask(beh, np.ones(3), valid=np.array([True, True, False]), guards=False)
    assert idle["reason"] == ["", "zero_variance", "failed"]
    act = np.array([[10.0, 0.0, 50.0], [10.0, 0.0, 50.0]])
    assert m.median_activity(act, idle["idle"]) == 0.0
    assert m.median_activity(act, np.zeros(3, bool), n_slots=4) == 5.0


def test_search_score_floor():
    s = m.search_score(8.0, 16, 500.0, 1000.0)
    assert s["score"] == pytest.approx(0.25) and not s["floor_met"]
    s = m.search_score(8.0, 16, 2000.0, 1000.0)
    assert s["score"] == pytest.approx(0.5) and s["floor_met"]


def test_directional_labels():
    assert m.directional((0.1, 0.5)) == "supported"
    assert m.directional((0.1, 0.5), floor_met=False) == "not supported (activity floor failed)"
    assert m.directional((-0.5, -0.1), floor_met=False) == "opposite"
    assert m.directional((-0.1, 0.5)) == "no difference detected"


def test_bootstrap_point_matches_direct():
    rng = np.random.default_rng(5)
    beh = _beh(rng.standard_normal((5000, 5)), 5)
    act = rng.integers(1, 50, (5, 5)).astype(float)
    idle = np.array([False, False, True, False, False])
    bs = m.bootstrap_weighted({"A": {"beh": beh, "act": act, "idle": idle, "n_slots": 6}}, 50, 0)
    ne, kish = m.weighted_neff(beh, act, idle)
    assert bs["point"]["A"]["neff_w"] == pytest.approx(ne)
    assert bs["point"]["A"]["median_activity"] == pytest.approx(m.median_activity(act, idle, 6))
    assert bs["boot"]["A"].shape == (50, 3)


@pytest.mark.skipif(
    not (ROOT / "results/e1-activity/e1_activity.json").exists()
    or not all((ROOT / f"results/e1-fix/e1_positions_{p}.npy").exists() for p in ("P", "N", "C")),
    reason="v1 results absent (e1_positions_*.npy are gitignored; regenerate with `make reproduce`)",
)
def test_reproduces_v1_exploratory_weighted_neff():
    """With guards off, v2's weighted N_eff equals v1's exploratory e1-activity numbers on the e1-fix data."""
    ref = json.loads((ROOT / "results/e1-activity/e1_activity.json").read_text())["weighted"]
    for pool in ("P", "N", "C"):
        pos = np.load(ROOT / f"results/e1-fix/e1_positions_{pool}.npy")
        beh = m.behavior(pos, 10)
        act = m.trade_steps(pos).astype(float)
        idle = m.idle_mask(beh, None, guards=False)["idle"]
        ne, kish = m.weighted_neff(beh, act, idle)
        assert ne == pytest.approx(ref[pool]["neff_w"], rel=1e-9)
        assert kish == pytest.approx(ref[pool]["kish_ceiling"], rel=1e-9)
