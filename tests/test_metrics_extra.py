"""Metrics not covered elsewhere: percentile CI, crash-metric edge cases, autocorrelation, stylized facts."""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

from onemind.metrics import autocorr, ci, crash_metrics, mean_offdiag_corr, stylized_facts

finite = st.floats(-1e6, 1e6, allow_nan=False, allow_infinity=False)


# ---------------------------------------------------------------- ci


def test_ci_all_nonfinite_is_nan_pair():
    for x in ([], [np.nan, np.nan], [np.inf, -np.inf, np.nan]):
        lo, hi = ci(np.array(x, dtype=float))
        assert math.isnan(lo) and math.isnan(hi)


def test_ci_known_values():
    x = np.arange(101, dtype=float)  # percentiles of 0..100 are exact
    assert ci(x) == pytest.approx((2.5, 97.5))
    assert ci(x, 0.9) == pytest.approx((5.0, 95.0))
    assert ci(np.array([3.0])) == (3.0, 3.0)


def test_ci_drops_nonfinite_values():
    x = np.arange(101, dtype=float)
    assert ci(np.concatenate([x, [np.nan, np.inf, -np.inf]])) == ci(x)


@settings(max_examples=80, deadline=None)
@given(hnp.arrays(float, st.integers(1, 60), elements=finite), st.floats(0.5, 0.999))
def test_ci_ordered_and_within_range(x, level):
    lo, hi = ci(x, level)
    assert x.min() <= lo <= hi <= x.max()
    lo2, hi2 = ci(x, min(0.9999, level + 0.0005))  # wider level -> interval never shrinks
    assert lo2 <= lo and hi <= hi2


@settings(max_examples=50, deadline=None)
@given(hnp.arrays(float, st.integers(2, 40), elements=finite), st.randoms(use_true_random=False))
def test_ci_order_invariant(x, rnd):
    y = x.copy()
    rnd.shuffle(y)
    assert ci(x) == ci(y)


# ---------------------------------------------------------------- crash_metrics edge cases

F = 10_000.0


def test_crash_shock_at_step_zero_has_zero_threshold():
    mids = np.full(200, F)
    mids[5] = F - 100
    m = crash_metrics(mids, np.full(200, F), 0, 100, 10)
    assert m["pre_p95"] == 0.0
    assert m["max_dev"] == pytest.approx(0.01)
    assert m["recovery_steps"] == 6 and not m["recovery_censored"]


def test_crash_flat_market_recovers_immediately():
    mids = np.full(500, F)
    m = crash_metrics(mids, np.full(500, F), 200, 100, 20)
    assert m == {"max_dev": 0.0, "max_dev_signed_min": 0.0, "recovery_steps": 0, "recovery_censored": False,
                 "pre_p95": 0.0}


def test_crash_pre_shock_window_is_last_1000_steps_only():
    n, shock = 2500, 2000
    fund = np.full(n, F)
    mids = fund.copy()
    mids[:shock - 1000] = F - 5000  # huge deviation, but older than 1000 steps before the shock
    m = crash_metrics(mids, fund, shock, 300, 10)
    assert m["pre_p95"] == 0.0


def test_crash_window_longer_than_series_is_censored_at_window():
    mids = np.full(400, F)
    mids[300:] = F - 200  # never recovers; only 100 post-shock steps exist
    m = crash_metrics(mids, np.full(400, F), 300, 1000, 50)
    assert m["recovery_censored"] and m["recovery_steps"] == 1000


@settings(max_examples=60, deadline=None)
@given(
    dev=hnp.arrays(float, st.integers(260, 400), elements=st.floats(-0.2, 0.2, allow_nan=False)),
    shock=st.integers(1, 150), window=st.integers(20, 100), sustain=st.integers(1, 30),
)
def test_crash_metrics_invariants(dev, shock, window, sustain):
    fund = np.full(len(dev), F) * np.exp(np.linspace(0, 0.01, len(dev)))
    mids = fund * (1 + dev)
    m = crash_metrics(mids, fund, shock, window, sustain)
    post = np.abs(mids - fund)[shock:shock + window] / fund[shock:shock + window]
    assert m["max_dev"] == pytest.approx(post.max())
    assert m["max_dev"] >= 0 and m["max_dev"] >= -m["max_dev_signed_min"] - 1e-12
    assert m["pre_p95"] >= 0
    assert 0 <= m["recovery_steps"] <= window
    if m["recovery_censored"]:
        assert m["recovery_steps"] == window
    else:
        r = m["recovery_steps"]
        assert r >= int(np.argmax(post))  # never before the peak
        assert (post[r:r + sustain] <= m["pre_p95"]).all()  # sustained below the threshold
        assert r + sustain <= len(post)


# ---------------------------------------------------------------- autocorr / stylized facts


def test_autocorr_constant_series_is_nan():
    assert math.isnan(autocorr(np.full(10, 3.0), 1))


def test_autocorr_known_values():
    alt = np.array([1.0, -1.0] * 50)
    assert autocorr(alt, 1) == pytest.approx(-0.99)  # sum over 99 pairs / 100
    assert autocorr(alt, 2) == pytest.approx(0.98)
    ramp = np.arange(4.0)  # centred: -1.5 -0.5 0.5 1.5; lag-1 products 0.75-0.25+0.75=1.25; denom 5
    assert autocorr(ramp, 1) == pytest.approx(0.25)


@settings(max_examples=60, deadline=None)
@given(hnp.arrays(float, st.integers(3, 80), elements=st.floats(-100, 100, allow_nan=False)),
       st.integers(1, 2), finite.filter(lambda a: abs(a) > 1e-3), finite)
def test_autocorr_bounded_and_affine_invariant(x, lag, a, b):
    r = autocorr(x, lag)
    if np.ptp(x) < 1e-6:
        return
    assert -1 - 1e-9 <= r <= 1 + 1e-9
    assert autocorr(a * x + b, lag) == pytest.approx(r, abs=1e-6)


def test_stylized_facts_random_walk():
    rng = np.random.default_rng(0)
    mids = 10_000 * np.exp(np.cumsum(rng.normal(0, 1e-3, 5001)))
    f = stylized_facts(mids)
    assert f["sample_every"] == 1
    assert abs(f["excess_kurtosis"]) < 0.5  # Gaussian increments
    assert abs(f["ac1_returns"]) < 0.06
    assert abs(f["ac1_abs_returns"]) < 0.06 and abs(f["ac10_abs_returns"]) < 0.06
    assert f["frac_zero_returns"] == 0.0
    g = stylized_facts(mids, 10)
    assert g["sample_every"] == 10 and math.isfinite(g["ac10_abs_returns"])


def test_stylized_facts_short_series_and_zero_returns():
    mids = np.array([100.0, 100.0, 101.0, 101.0, 100.0, 100.0, 100.0, 102.0])
    f = stylized_facts(mids)
    assert math.isnan(f["ac10_abs_returns"])  # fewer than 21 returns
    assert f["frac_zero_returns"] == pytest.approx(4 / 7)


def test_stylized_facts_fat_tails_detected():
    rng = np.random.default_rng(1)
    r = rng.standard_t(3, 20_000) * 1e-3
    f = stylized_facts(100 * np.exp(np.cumsum(np.concatenate([[0.0], r]))))
    assert f["excess_kurtosis"] > 2


def test_mean_offdiag_corr_needs_two_varying_columns():
    x = np.column_stack([np.arange(10.0), np.zeros(10), np.full(10, 3.0)])
    assert math.isnan(mean_offdiag_corr(x))
    assert math.isnan(mean_offdiag_corr(np.zeros((5, 4))))
    y = np.column_stack([np.arange(10.0), np.zeros(10), -np.arange(10.0)])  # zero column excluded
    assert mean_offdiag_corr(y) == pytest.approx(-1.0)
