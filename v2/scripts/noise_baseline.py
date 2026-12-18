"""v2 EXPLORATORY noise baseline (asked for after the final results were committed; not pre-registered).

  uv run python v2/scripts/noise_baseline.py --run-id noise-baseline

Question: how close is the winning pool W to pure noise? Two parts, both on the 30 held-out tapes of run `final`.

1. Noise pool Z: 40 random traders that never read market data. Trader Z_i copies W bot i's activity and trade sizes
   from run `final`: on each step it trades with probability p_i = W_i's share of steps with a position change, and
   the size of that step's trade is drawn from W_i's empirical distribution of per-step |position change| (split into
   market orders of at most max_order_qty). The side is a fair coin, flipped only when the engine's position limit
   would clip the trade (it reads its own position, never prices). It is replayed through the same open-loop replay
   (v2.tape.replay) and scored with the same measures, guards and paired bootstrap (10,000 resamples, seed 2027) as W.
   - "frozen" noise (main comparison): the trader's random numbers come from (tape seed, trader key) in both replays,
     so the two replays agree and the noise guard lets it through; it is noise that looks deterministic.
   - "fresh" noise: the second replay is salted like every bot's ("#B"); the pre-registered noise guard should then
     screen every trader out (N_eff_w = 0). Reported to show what the guard does to plain randomness.
2. Price response on the same tapes for W, W2, X13, C, P and Z: per active bot, the correlation of its binned (10-step)
   position change with the mid return of the previous bin (trading after a price move), of the same bin (reacting
   within the bin) and of the next bin; reported as medians over bots of |r| and as the share of bots with any of the
   three |r| above 3/sqrt(n_bins). Z is the empirical noise floor for every one of these numbers.
Reads v2/experiments/heldout.yaml and the saved positions of runs `final` and `final-x13`. Writes v2/results/<run_id>/.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from onemind.book import BUY, SELL  # noqa: E402
from v2 import metrics as M  # noqa: E402
from v2.engine import V2MarketConfig  # noqa: E402
from v2.evalpool import pool_measures  # noqa: E402
from v2.tape import bot_seed, make_tape, replay  # noqa: E402

HELD = yaml.safe_load((ROOT / "v2" / "experiments" / "heldout.yaml").read_text())
OL = HELD["open_loop"]
SEEDS = [OL["tape_seed0"] + i for i in range(OL["n_tapes"])]
FINAL = ROOT / "v2" / "results" / "final"
X13 = ROOT / "v2" / "results" / "final-x13"
BIN = OL["bin_size"]


class NoiseTrader:
    """Trades at random; sees only its own position (for the engine's limit), never prices."""

    def __init__(self, rng: np.random.Generator, p: float, sizes: np.ndarray, probs: np.ndarray, max_pos: int,
                 max_qty: int):
        self.rng, self.p, self.sizes, self.probs = rng, p, sizes, probs
        self.max_pos, self.max_qty = max_pos, max_qty

    def on_tick(self, obs: dict):
        r = self.rng
        trade, side_draw, size_draw = r.random() < self.p, r.random(), r.random()
        if not trade:
            return []
        s = int(self.sizes[min(np.searchsorted(self.probs, size_draw), len(self.sizes) - 1)])
        side = BUY if side_draw < 0.5 else SELL
        pos = obs["position"]
        if abs(pos + side * s) > self.max_pos:
            side = -side
        s = min(s, self.max_pos - side * pos)
        if s <= 0:
            return []
        out = []
        while s > 0:
            q = min(s, self.max_qty)
            out.append({"side": "buy" if side == BUY else "sell", "type": "market", "qty": q})
            s -= q
        return out


def profiles(pos_w: np.ndarray) -> list[dict]:
    d = np.abs(np.diff(np.concatenate([np.zeros((pos_w.shape[0], 1, pos_w.shape[2]), np.int64),
                                       pos_w.astype(np.int64)], axis=1), axis=1))
    out = []
    for j in range(pos_w.shape[2]):
        a = d[:, :, j]
        nz = a[a > 0]
        sizes, counts = np.unique(nz, return_counts=True)
        out.append({"p": float((a > 0).mean()), "sizes": sizes, "probs": np.cumsum(counts) / counts.sum()})
    return out


def _tape_job(args):
    seed, steps, market, prof, salt = args
    cfg = V2MarketConfig(**market)
    tape = make_tape(cfg, seed, steps)
    n = len(prof)
    pa = np.zeros((steps, n), np.int32)
    pb = np.zeros((steps, n), np.int32)
    stats = {}
    for j, pr in enumerate(prof):
        key = f"Z/Z{j + 1:02d}"
        for arr, k in ((pa, key), (pb, key + salt)):
            tr = NoiseTrader(np.random.default_rng(bot_seed(tape.seed, k)), pr["p"], pr["sizes"], pr["probs"],
                             cfg.max_position, cfg.max_order_qty)
            arr[:, j], st = replay(tr, tape, cfg)
            if k == key:
                stats[key] = st
    return seed, pa, pb, stats, tape.mids


def corr(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    den = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / den) if den > 0 else 0.0


def price_response(beh: list[np.ndarray], idle: np.ndarray, rets: list[np.ndarray]) -> dict:
    nb = beh[0].shape[0]
    rets = [r[:nb] for r in rets]
    prev_r = np.concatenate([r[:-1] for r in rets])
    same_r = np.concatenate(rets)
    next_r = np.concatenate([r[1:] for r in rets])
    n_bins = len(prev_r)
    thr = 3.0 / np.sqrt(n_bins)
    rows = []
    for j in np.where(~np.asarray(idle, bool))[0]:
        x = [b[:, j] for b in beh]
        p = corr(np.concatenate([v[1:] for v in x]), prev_r)
        s = corr(np.concatenate(x), same_r)
        nx = corr(np.concatenate([v[:-1] for v in x]), next_r)
        rows.append((p, s, nx))
    a = np.array(rows) if rows else np.zeros((0, 3))
    ab = np.abs(a)
    return {"n_active": len(rows), "n_bins": int(n_bins), "threshold_abs_r": float(thr),
            "median_abs_r_after_move": float(np.median(ab[:, 0])),
            "median_abs_r_same_bin": float(np.median(ab[:, 1])),
            "median_abs_r_next_bin": float(np.median(ab[:, 2])),
            "median_max_abs_r": float(np.median(ab.max(axis=1))),
            "share_detectable": float((ab.max(axis=1) > thr).mean()),
            "share_detectable_after_move": float((ab[:, 0] > thr).mean()),
            "median_signed_r_after_move": float(np.median(a[:, 0]))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="noise-baseline")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    out_dir = ROOT / "v2" / "results" / a.run_id
    if out_dir.exists():
        raise SystemExit(f"{out_dir} exists")
    raw = {}
    for p in ("W", "W2", "C", "P"):
        z = np.load(FINAL / f"positions_{p}.npz")
        assert list(z["seeds"]) == SEEDS
        raw[p] = (z["pos_a"], z["pos_b"])
    z = np.load(X13 / "positions_X13.npz")
    assert list(z["seeds"]) == SEEDS
    raw["X13"] = (z["pos_a"], z["pos_b"])
    prof = profiles(raw["W"][0])
    jobs = [(s, OL["steps"], HELD.get("market") or {}, prof, OL["replay_salt_b"]) for s in SEEDS]
    with get_context("spawn").Pool(min(a.workers, len(jobs))) as pool:
        res = sorted(pool.map(_tape_job, jobs, chunksize=1), key=lambda r: r[0])
    out_dir.mkdir(parents=True)
    za, zb = np.stack([r[1] for r in res]), np.stack([r[2] for r in res])
    np.savez_compressed(out_dir / "positions_Z.npz", pos_a=za, pos_b_fresh=zb, seeds=np.array(SEEDS))
    (out_dir / "stats_Z.json").write_text(json.dumps({str(r[0]): r[3] for r in res}))
    raw["Z"] = (za, za)  # frozen: both replays draw the same numbers
    rets = []
    for r in res:
        m = np.log(r[4])
        rets.append(np.diff(np.append(m[::BIN], m[-1]))[: OL["steps"] // BIN])

    slots = {p: raw[p][0].shape[2] for p in raw}
    pm = {p: pool_measures(raw[p][0], raw[p][1], BIN, slots[p]) for p in raw}
    fresh = pool_measures(za, zb, BIN, 40)
    bs = M.bootstrap_weighted({p: {"beh": pm[p]["beh"], "act": pm[p]["act"], "idle": pm[p]["idle"],
                                   "n_slots": slots[p]} for p in pm}, OL["n_boot"], OL["boot_seed"])
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    out = {"run_id": a.run_id, "exploratory": True, "pre_registered": False, "git_head": head, "heldout_tapes": SEEDS,
           "noise_design": "Z_i copies W_i's per-step trade probability and per-step |position change| distribution "
                           "(run final); fair-coin side (flipped only at the position limit); market orders",
           "pools": {}, "vs_Z": {}, "price_response": {}}
    act_w = np.array(pm["W"]["activity_per_bot"])
    act_z = np.array(pm["Z"]["activity_per_bot"])
    out["activity_match"] = {"W_median": float(np.median(act_w)), "Z_median": float(np.median(act_z)),
                             "corr_per_bot": corr(act_w, act_z),
                             "max_abs_rel_diff": float(np.max(np.abs(act_z - act_w) / act_w))}
    for p in pm:
        pt = bs["point"][p]
        out["pools"][p] = {"neff_w": pt["neff_w"], "kish": pt["kish"],
                           "ratio": pt["neff_w"] / pt["kish"] if pt["kish"] else 0.0,
                           "median_activity": pt["median_activity"], "neff_w_ci95": M.ci(bs["boot"][p][:, 0]),
                           "n_idle": int(pm[p]["idle"].sum())}
    out["pools"]["Z_fresh"] = {"neff_w": fresh["neff_w"], "kish": fresh["kish"],
                               "n_idle": int(fresh["idle"].sum()),
                               "idle_by_reason": {k: fresh["idle_info"]["reason"].count(k)
                                                  for k in set(fresh["idle_info"]["reason"]) if k}}
    for p in ("W", "W2", "X13"):
        d = bs["boot"][p][:, 0] - bs["boot"]["Z"][:, 0]
        rr = bs["boot"][p][:, 0] / bs["boot"]["Z"][:, 0]
        out["vs_Z"][p] = {"diff": bs["point"][p]["neff_w"] - bs["point"]["Z"]["neff_w"], "diff_ci95": M.ci(d),
                          "share_of_Z": bs["point"][p]["neff_w"] / bs["point"]["Z"]["neff_w"],
                          "share_of_Z_ci95": M.ci(rr)}
    for p in ("W", "W2", "X13", "C", "P", "Z"):
        out["price_response"][p] = price_response(pm[p]["beh"], pm[p]["idle"], rets)
    (out_dir / "summary.json").write_text(json.dumps(out, indent=1, default=float))
    for p, v in out["pools"].items():
        print(p, {k: (round(x, 3) if isinstance(x, float) else x) for k, x in v.items()})
    print(json.dumps(out["activity_match"], indent=1))
    print(json.dumps(out["vs_Z"], indent=1))
    for p, v in out["price_response"].items():
        print(p, {k: (round(x, 4) if isinstance(x, float) else x) for k, x in v.items()})


if __name__ == "__main__":
    main()
