"""Metrics (onemind.metrics): participation ratio, behavior binning, zero-variance rule, moments path
== stacked path, paired bootstrap, shuffled null, crash metrics."""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra import numpy as hnp

from onemind.metrics import (
    behavior_from_positions,
    bootstrap_neff,
    crash_metrics,
    mean_offdiag_corr,
    neff_from_moments,
    neff_of_behavior,
    participation_ratio,
    shuffled_null,
    stack_tapes,
    tape_moments,
)

# ---------------------------------------------------------------- participation ratio


@pytest.mark.parametrize("n", [1, 2, 5, 40])
def test_pr_identity_is_n(n):
    assert participation_ratio(np.eye(n)) == pytest.approx(n)


@pytest.mark.parametrize("n", [1, 2, 5, 40])
def test_pr_all_ones_is_one(n):
    assert participation_ratio(np.ones((n, n))) == pytest.approx(1.0)


def test_pr_block_structure():
    # 4 independent groups of 10 identical bots -> 4 minds
    c = np.kron(np.eye(4), np.ones((10, 10)))
    assert participation_ratio(c) == pytest.approx(4.0)


def _eig_pr(c: np.ndarray) -> float:
    lam = np.linalg.eigvalsh(c)
    return float(lam.sum() ** 2 / (lam**2).sum())


@settings(max_examples=80, deadline=None)
@given(
    data=hnp.arrays(np.float64, hnp.array_shapes(min_dims=2, max_dims=2, min_side=3, max_side=12),
                    elements=st.floats(-100, 100, allow_nan=False, width=64)),
)
def test_pr_equals_eigenvalue_formula(data):
    # fixed jitter guarantees non-zero variance; hypothesis still shapes the matrix (outliers, ties)
    data = data + np.random.default_rng(0).standard_normal(data.shape)
    c = np.corrcoef(data, rowvar=False)
    n = c.shape[0]
    pr = participation_ratio(c)
    assert pr == pytest.approx(_eig_pr(c), rel=1e-9)
    assert 1 - 1e-9 <= pr <= n + 1e-9


@settings(max_examples=40, deadline=None)
@given(seed=st.integers(0, 2**32 - 1), n=st.integers(2, 30), rank=st.integers(1, 30))
def test_pr_equals_eigenvalue_formula_low_rank(seed, n, rank):
    rng = np.random.default_rng(seed)
    x = rng.standard_normal((200, min(rank, n))) @ rng.standard_normal((min(rank, n), n))
    c = np.corrcoef(x, rowvar=False)
    assert participation_ratio(c) == pytest.approx(_eig_pr(c), rel=1e-8)
    assert participation_ratio(c) <= min(rank, n) + 1e-6


def test_pr_zero_matrix_is_nan():
    assert math.isnan(participation_ratio(np.zeros((3, 3))))


# ---------------------------------------------------------------- behavior_from_positions


def test_behavior_bins_by_hand():
    pos = np.array([[1, 0], [3, -2], [2, -2], [2, 5], [5, 5]], dtype=np.int32)
    # diffs: [1,0], [2,-2], [-1,0], [0,7], [3,0]; bins of 2: [3,-2], [-1,7]; last step dropped
    b = behavior_from_positions(pos, 2)
    assert b.shape == (2, 2)
    assert b.dtype == float
    assert b.tolist() == [[3.0, -2.0], [-1.0, 7.0]]


def test_behavior_bin_one_is_diff():
    pos = np.array([[4], [4], [-6]], dtype=np.int32)
    assert behavior_from_positions(pos, 1).ravel().tolist() == [4.0, 0.0, -10.0]


def test_behavior_fewer_steps_than_bin():
    assert behavior_from_positions(np.ones((3, 2), dtype=np.int32), 5).shape == (0, 2)


@settings(max_examples=60, deadline=None)
@given(
    pos=hnp.arrays(np.int32, st.tuples(st.integers(1, 60), st.integers(1, 5)),
                   elements=st.integers(-100, 100)),
    b=st.integers(1, 12),
)
def test_behavior_telescopes(pos, b):
    T, n = pos.shape
    out = behavior_from_positions(pos, b)
    nb = T // b
    assert out.shape == (nb, n)
    if nb:
        # bin k sums the diffs of steps [k*b, (k+1)*b): pos[(k+1)b-1] - pos[kb-1] (pos[-1] := 0)
        prev = np.vstack([np.zeros((1, n)), pos.astype(float)])
        exp = prev[b::b][:nb] - prev[0:nb * b:b]
        assert np.array_equal(out, exp)
        assert np.array_equal(out.sum(axis=0), pos[nb * b - 1].astype(float))


def test_behavior_no_int32_overflow():
    pos = np.array([[2**31 - 1], [-(2**31)]], dtype=np.int32)
    assert behavior_from_positions(pos, 1).ravel().tolist() == [2**31 - 1, -(2**32) + 1]


# ---------------------------------------------------------------- neff_of_behavior


def test_neff_excludes_zero_variance_columns():
    rng = np.random.default_rng(0)
    x = rng.standard_normal((100, 3))
    xz = np.column_stack([x[:, 0], np.zeros(100), x[:, 1], np.full(100, 7.0), x[:, 2]])
    ne, k = neff_of_behavior(xz)
    ne3, k3 = neff_of_behavior(x)
    assert k == 3 and k3 == 3
    assert ne == pytest.approx(ne3, rel=1e-12)


def test_neff_fewer_than_two_varying_columns_is_nan():
    x = np.column_stack([np.arange(10.0), np.zeros(10), np.ones(10)])
    ne, k = neff_of_behavior(x)
    assert math.isnan(ne) and k == 1
    ne, k = neff_of_behavior(np.zeros((10, 4)))
    assert math.isnan(ne) and k == 0


def test_neff_copies_and_independent():
    rng = np.random.default_rng(1)
    z = rng.standard_normal((5000, 1))
    assert neff_of_behavior(np.repeat(z, 10, axis=1))[0] == pytest.approx(1.0)
    assert neff_of_behavior(-np.hstack([z, -z]))[0] == pytest.approx(1.0)  # anti-correlation = redundant
    ne, _ = neff_of_behavior(rng.standard_normal((20000, 10)))
    assert 9.5 < ne <= 10


def test_mean_offdiag_corr():
    rng = np.random.default_rng(2)
    z = rng.standard_normal(500)
    x = np.column_stack([z, z, -z, np.zeros(500)])
    # pairs: (z,z)=1, (z,-z)=-1 twice -> mean (1 - 1 - 1) / 3
    assert mean_offdiag_corr(x) == pytest.approx(-1 / 3)


# ---------------------------------------------------------------- moments == stacked


@st.composite
def tapes_and_draw(draw):
    n = draw(st.integers(2, 6))
    n_tapes = draw(st.integers(1, 6))
    const_col = draw(st.one_of(st.none(), st.integers(0, n - 1)))
    tapes = []
    for _ in range(n_tapes):
        rows = draw(st.integers(3, 12))
        x = draw(hnp.arrays(np.int64, (rows, n), elements=st.integers(-20, 20), fill=st.nothing())).astype(float)
        if const_col is not None:
            x[:, const_col] = 3.0  # a bot that never varies on any tape
        tapes.append(x)
    idx = np.array(draw(st.lists(st.integers(0, n_tapes - 1), min_size=1, max_size=2 * n_tapes)))
    return tapes, idx


def _same(a: float, b: float) -> bool:
    if math.isnan(a) or math.isnan(b):
        return math.isnan(a) and math.isnan(b)
    return math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-9)


@settings(max_examples=150, deadline=None)
@given(td=tapes_and_draw())
def test_weighted_moments_equal_stacked(td):
    tapes, idx = td
    cnt, s1, s2 = tape_moments(tapes)
    w = np.bincount(idx, minlength=len(tapes)).astype(float)
    ne_m, k_m = neff_from_moments(float(w @ cnt), np.tensordot(w, s1, 1), np.tensordot(w, s2, 1))
    ne_s, k_s = neff_of_behavior(stack_tapes(tapes, idx))
    assert k_m == k_s
    assert _same(ne_m, ne_s), (ne_m, ne_s)


def test_moments_equal_stacked_realistic_scale():
    rng = np.random.default_rng(3)
    common = rng.standard_normal((30, 200, 1))
    tapes = [np.rint(5 * c + 3 * rng.standard_normal((200, 40))) for c in common]
    for t in tapes:
        t[:, 7] = 0.0  # one inactive bot
    idx = rng.integers(0, 30, 30)
    cnt, s1, s2 = tape_moments(tapes)
    w = np.bincount(idx, minlength=30).astype(float)
    ne_m, k_m = neff_from_moments(float(w @ cnt), np.tensordot(w, s1, 1), np.tensordot(w, s2, 1))
    ne_s, k_s = neff_of_behavior(stack_tapes(tapes, idx))
    assert k_m == k_s == 39
    assert ne_m == pytest.approx(ne_s, rel=1e-9)


# ---------------------------------------------------------------- bootstrap


def _pool(seed: int, n_tapes: int = 8, bins: int = 30, n: int = 6) -> list[np.ndarray]:
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n_tapes):
        c = rng.standard_normal((bins, 1))
        out.append(np.rint(3 * c * rng.uniform(0, 1, n) + 2 * rng.standard_normal((bins, n))))
    return out


def test_bootstrap_paired_identical_pools_zero_difference():
    a = _pool(0)
    pools = {"A": a, "B": [x.copy() for x in a], "C": _pool(1)}
    r = bootstrap_neff(pools, 200, seed=5)
    d = r["boot_norm"]["A"] - r["boot_norm"]["B"]
    assert np.all(d == 0)
    assert np.all(r["boot_raw"]["A"] == r["boot_raw"]["B"])
    assert not np.all(r["boot_raw"]["A"] == r["boot_raw"]["C"])
    assert r["point"]["A"] == r["point"]["B"]


def test_bootstrap_paired_column_permutation_invariant():
    a = _pool(2)
    perm = np.array([3, 0, 5, 1, 4, 2])
    r = bootstrap_neff({"A": a, "B": [x[:, perm] for x in a]}, 100, seed=9)
    assert np.allclose(r["boot_raw"]["A"], r["boot_raw"]["B"], rtol=1e-10)


def test_bootstrap_replicates_match_stacked_recompute():
    a, b = _pool(3), _pool(4, n=4)
    n_boot, seed = 50, 11
    r = bootstrap_neff({"A": a, "B": b}, n_boot, seed)
    rng = np.random.default_rng(seed)
    for i in range(n_boot):
        idx = rng.integers(0, len(a), len(a))
        for nm, pool in (("A", a), ("B", b)):
            ne, k = neff_of_behavior(stack_tapes(pool, idx))
            assert r["boot_raw"][nm][i] == pytest.approx(ne, rel=1e-9)
            assert r["boot_norm"][nm][i] == pytest.approx(ne / k, rel=1e-9)
    for nm, pool in (("A", a), ("B", b)):
        ne, k = neff_of_behavior(np.vstack(pool))
        assert r["point"][nm]["neff"] == pytest.approx(ne)
        assert r["point"][nm]["n_included"] == k
        assert r["point"][nm]["n_bots"] == pool[0].shape[1]


def test_bootstrap_deterministic_per_seed():
    pools = {"A": _pool(5), "B": _pool(6)}
    r1 = bootstrap_neff(pools, 60, seed=1)
    r2 = bootstrap_neff(pools, 60, seed=1)
    r3 = bootstrap_neff(pools, 60, seed=2)
    assert r1["boot_raw"]["A"].tobytes() == r2["boot_raw"]["A"].tobytes()
    assert r1["boot_raw"]["A"].tobytes() != r3["boot_raw"]["A"].tobytes()


# ---------------------------------------------------------------- shuffled null


@settings(max_examples=60, deadline=None)
@given(
    tapes=st.lists(hnp.arrays(np.float64, st.tuples(st.integers(1, 25), st.integers(1, 6)),
                              elements=st.integers(-9, 9).map(float)), min_size=1, max_size=5)
        .filter(lambda ts: len({t.shape[1] for t in ts}) == 1),
    seed=st.integers(0, 2**32 - 1),
)
def test_shuffled_null_preserves_column_multisets(tapes, seed):
    out = shuffled_null(tapes, seed)
    assert len(out) == len(tapes)
    for x, y in zip(tapes, out, strict=True):
        assert y.shape == x.shape and y.dtype == x.dtype
        for j in range(x.shape[1]):
            assert np.array_equal(np.sort(x[:, j]), np.sort(y[:, j]))
            # and it is a circular shift of that column (autocorrelation preserved)
            assert any(np.array_equal(np.roll(x[:, j], k), y[:, j]) for k in range(x.shape[0]))


def test_shuffled_null_destroys_synchrony_and_is_seeded():
    rng = np.random.default_rng(7)
    z = rng.standard_normal((500, 1))
    tapes = [np.repeat(z, 20, axis=1)]
    assert neff_of_behavior(tapes[0])[0] == pytest.approx(1.0)
    s1 = shuffled_null(tapes, 3)
    assert neff_of_behavior(s1[0])[0] > 10
    assert np.array_equal(s1[0], shuffled_null(tapes, 3)[0])
    assert not np.array_equal(s1[0], shuffled_null(tapes, 4)[0])
    assert np.array_equal(tapes[0], np.repeat(z, 20, axis=1))  # input untouched


# ---------------------------------------------------------------- crash metrics

F = 10_000.0
SHOCK, WINDOW, SUSTAIN = 300, 300, 50


def _series(post_dev_ticks: dict[int, float], pre_noise: float = 0.0, n: int = 900):
    """mids = F + deviation (ticks). Pre-shock: alternating +-pre_noise. Post: given dict
    {offset from shock: signed deviation}, zero elsewhere."""
    fund = np.full(n, F)
    dev = np.zeros(n)
    dev[:SHOCK] = pre_noise * np.where(np.arange(SHOCK) % 2 == 0, 1.0, -1.0)
    for i, v in post_dev_ticks.items():
        dev[SHOCK + i] = v
    return fund + dev, fund


def _v_dip(start: int, peak: int, end: int, depth: float) -> dict[int, float]:
    """Negative V from start..end inclusive, deepest (-depth) at peak, strictly nonzero inside."""
    out = {}
    for i in range(start, end + 1):
        half = (peak - start + 1) if i <= peak else (end - peak + 1)
        out[i] = -depth * (1 - abs(i - peak) / half)
    return out


def test_crash_known_dip():
    mids, fund = _series(_v_dip(10, 20, 30, 500.0))
    m = crash_metrics(mids, fund, SHOCK, WINDOW, SUSTAIN)
    assert m["max_dev"] == pytest.approx(0.05)
    assert m["max_dev_signed_min"] == pytest.approx(-0.05)
    assert m["pre_p95"] == 0.0
    assert m["recovery_steps"] == 31  # first step back at the pre-shock level, measured from the shock
    assert m["recovery_censored"] is False


def test_crash_recovery_against_pre_shock_noise():
    # pre-shock deviation 2 ticks -> p95 = 2e-4; post-dip residual of 2 ticks counts as recovered
    post = _v_dip(0, 5, 40, 300.0)
    post.update({i: 2.0 for i in range(41, WINDOW)})
    mids, fund = _series(post, pre_noise=2.0)
    m = crash_metrics(mids, fund, SHOCK, WINDOW, SUSTAIN)
    assert m["pre_p95"] == pytest.approx(2e-4)
    assert m["max_dev"] == pytest.approx(0.03)
    assert m["recovery_steps"] == 41
    assert not m["recovery_censored"]


def test_crash_relapse_restarts_recovery():
    post = _v_dip(10, 20, 30, 500.0)
    post.update({i: -50.0 for i in range(60, 70)})  # back above threshold before `sustain` steps pass
    mids, fund = _series(post)
    m = crash_metrics(mids, fund, SHOCK, WINDOW, SUSTAIN)
    assert m["recovery_steps"] == 70
    assert not m["recovery_censored"]


def test_crash_never_recovers_is_censored():
    post = _v_dip(10, 20, 30, 500.0)
    post.update({i: -100.0 for i in range(31, 600)})
    mids, fund = _series(post)
    m = crash_metrics(mids, fund, SHOCK, WINDOW, SUSTAIN)
    assert m["recovery_censored"] is True
    assert m["recovery_steps"] == WINDOW
    assert m["max_dev"] == pytest.approx(0.05)


def test_crash_recovery_too_late_to_confirm_is_censored():
    # recovers at offset 270, but fewer than `sustain` steps remain in the window to confirm it
    post = {i: -200.0 for i in range(0, 270)}
    mids, fund = _series(post)
    m = crash_metrics(mids, fund, SHOCK, WINDOW, SUSTAIN)
    assert m["recovery_censored"] is True and m["recovery_steps"] == WINDOW


def test_crash_ignores_deviation_outside_window():
    post = _v_dip(10, 20, 30, 500.0)
    post[WINDOW + 5] = -2000.0  # after the window
    mids, fund = _series(post)
    mids[SHOCK - 10] = F - 3000.0  # before the shock (enters only the pre-shock percentile)
    m = crash_metrics(mids, fund, SHOCK, WINDOW, SUSTAIN)
    assert m["max_dev"] == pytest.approx(0.05)
    assert m["max_dev_signed_min"] == pytest.approx(-0.05)


def test_crash_upward_spike_counts_in_abs_not_signed_min():
    mids, fund = _series({15: 400.0})
    m = crash_metrics(mids, fund, SHOCK, WINDOW, SUSTAIN)
    assert m["max_dev"] == pytest.approx(0.04)
    assert m["max_dev_signed_min"] == pytest.approx(0.0)
    assert m["recovery_steps"] == 16
