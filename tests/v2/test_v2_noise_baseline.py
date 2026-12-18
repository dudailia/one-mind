"""The exploratory noise baseline's traders never read market data (v2/scripts/noise_baseline.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("noise_baseline", ROOT / "v2" / "scripts" / "noise_baseline.py")
nb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nb)


def _orders(prices: list[float], positions: list[int], seed: int = 3) -> list:
    tr = nb.NoiseTrader(np.random.default_rng(seed), 0.8, np.array([1, 5, 10, 20]), np.array([0.4, 0.7, 0.9, 1.0]),
                        100, 10)
    return [tr.on_tick({"mid": m, "bids": [(m - 0.01, 50)], "asks": [(m + 0.01, 50)], "position": q})
            for m, q in zip(prices, positions, strict=True)]


def test_orders_do_not_depend_on_prices():
    rng = np.random.default_rng(0)
    pos = [0] * 200
    a = _orders(list(100 + rng.normal(0, 1, 200).cumsum()), pos)
    b = _orders(list(50 + rng.normal(0, 5, 200).cumsum()), pos)
    assert a == b
    assert sum(bool(x) for x in a) > 100  # it does trade


def test_respects_position_limit_and_order_size():
    out = _orders([100.0] * 300, [100] * 150 + [-100] * 150)
    for i, o in enumerate(out):
        for order in o:
            assert order["qty"] <= 10
            assert order["side"] == ("sell" if i < 150 else "buy")


def test_profiles_copy_activity_and_sizes():
    pos = np.zeros((2, 100, 1), np.int32)
    pos[:, 10:, 0] = 5
    pos[:, 50:, 0] = -15
    pr = nb.profiles(pos)[0]
    assert abs(pr["p"] - 0.02) < 1e-12
    assert list(pr["sizes"]) == [5, 20]
