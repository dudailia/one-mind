"""EXPLORATORY, post-hoc (added after the primary E2 results; not pre-registered; never changes H3/H3b).

Two questions about the primary E2 result:
1. Measurement robustness. The pre-registered price is the mid; when one book side is empty the mid falls back to the
   other side's best price, which understates dislocation on exactly the steps where liquidity vanished. Re-measure the
   max dislocation in the shock window with (a) the mid on two-sided steps only, (b) the last trade price, (c) the
   volume-weighted trade price per step (steps without trades carry the previous value), and count one-sided steps and
   the share of the shock that filled.
2. Mechanism. Which bots sell into the shock? Aggressive (taker) sell volume per bot in the window from the shock start
   to 200 steps after the shock end, averaged over seeds; and net position change over the same window.

The markets are rebuilt with the same code, seeds and configuration as the primary run (deterministic), so the price
paths are identical to the --e2-run run; the script checks that the mids match the saved arrays of the --e2-run run.

uv run python scripts/e2_diagnostics.py --e2-run e2-fix --run-id e2-diag-fix
Writes results/<run_id>/e2_diagnostics.json.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from multiprocessing import get_context
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from analyze_e2 import paired_boot  # noqa: E402
from run_e2 import build_market  # noqa: E402

from onemind.market import Shock  # noqa: E402
from onemind.runmeta import run_meta  # noqa: E402


def _work(args):
    pool, seed, cfg_y, bots_root = args
    sh = cfg_y["shock"]
    steps = cfg_y["steps"]
    m, _failed, cfg, names = build_market(pool, seed, cfg_y, bots_root, Shock(sh["step"], sh["total_qty"], sh["duration"]))
    owner_name = {s.owner: s.name for s in m.slots}
    mids = np.empty(steps)
    fund = np.empty(steps)
    two_sided = np.zeros(steps, dtype=bool)
    no_bid = np.zeros(steps, dtype=bool)
    last_px = np.empty(steps)
    vwap = np.empty(steps)
    n_tr = 0
    lp = None
    vw = None
    w0, w1 = sh["step"], sh["step"] + sh["duration"] + 200
    taker_sell = dict.fromkeys(names, 0)
    taker_buy = dict.fromkeys(names, 0)
    pos_at = {}
    for t in range(steps):
        if t == w0:
            pos_at["start"] = {s.name: m.shares[s.owner] for s in m.slots}
        m.step()
        new = m.trades[n_tr:]
        n_tr = len(m.trades)
        if new:
            q = sum(x[2] for x in new)
            vw = sum(x[1] * x[2] for x in new) / q
            lp = new[-1][1]
            if w0 <= t < w1:
                for (_st, _px, qty, buyer, seller, aggr) in new:
                    if aggr < 0 and seller in owner_name:
                        taker_sell[owner_name[seller]] += qty
                    if aggr > 0 and buyer in owner_name:
                        taker_buy[owner_name[buyer]] += qty
        mid = m.mid_ticks()
        mids[t] = mid
        fund[t] = m.fundamental
        b, a = m.book.best_bid(), m.book.best_ask()
        two_sided[t] = b is not None and a is not None
        no_bid[t] = b is None
        last_px[t] = lp if lp is not None else mid
        vwap[t] = vw if vw is not None else mid
        if t == w1 - 1:
            pos_at["end"] = {s.name: m.shares[s.owner] for s in m.slots}
    win = slice(sh["step"], sh["step"] + cfg_y["window"])

    def maxdev(px, mask=None):
        d = np.abs(px[win] - fund[win]) / fund[win]
        if mask is not None:
            d = d[mask[win]]
        return float(d.max()) if d.size else float("nan")

    net = {n: pos_at["end"].get(n, 0) - pos_at["start"].get(n, 0) for n in names}
    return pool, seed, {
        "mids": mids, "max_dev_mid": maxdev(mids), "max_dev_two_sided": maxdev(mids, two_sided),
        "max_dev_last_trade": maxdev(last_px), "max_dev_vwap": maxdev(vwap),
        "one_sided_steps": int((~two_sided[win]).sum()), "no_bid_steps": int(no_bid[win].sum()),
        "shock_filled": -m.shares[2], "taker_sell": taker_sell, "taker_buy": taker_buy, "net_change": net,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e2-run", default="e2-fix")
    ap.add_argument("--run-id", default="e2-diag-fix")
    ap.add_argument("--workers", type=int, default=7)
    a = ap.parse_args()
    src = ROOT / "results" / a.e2_run
    meta = json.loads((src / "e2_meta.json").read_text())
    cfg_y = meta["config"]
    seeds = meta["seeds"]
    pools = cfg_y["pools"]
    out_dir = ROOT / "results" / a.run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    jobs = [(p, s, cfg_y, str(ROOT)) for p in pools for s in seeds]
    with get_context("spawn").Pool(a.workers) as pool_:
        res = pool_.map(_work, jobs, chunksize=1)
    by = {p: sorted([(s, r) for q, s, r in res if q == p], key=lambda x: x[0]) for p in pools}

    # identical price paths to the primary run?
    match = {}
    for p in pools:
        f = src / f"e2_{p}.npz"
        if f.exists():
            z = np.load(f)
            match[p] = bool(np.array_equal(z["mids"], np.stack([r["mids"] for _, r in by[p]])))
    measures = ("max_dev_mid", "max_dev_two_sided", "max_dev_last_trade", "max_dev_vwap")
    per_pool = {}
    for p, rows in by.items():
        d = {m: float(np.nanmean([r[m] for _, r in rows])) for m in measures}
        d.update({"one_sided_steps_mean": float(np.mean([r["one_sided_steps"] for _, r in rows])),
                  "no_bid_steps_mean": float(np.mean([r["no_bid_steps"] for _, r in rows])),
                  "shock_filled_mean": float(np.mean([r["shock_filled"] for _, r in rows]))})
        if p != "none":
            names = list(rows[0][1]["taker_sell"])
            ts = {n: float(np.mean([r["taker_sell"][n] for _, r in rows])) for n in names}
            tb = {n: float(np.mean([r["taker_buy"][n] for _, r in rows])) for n in names}
            nc = {n: float(np.mean([r["net_change"][n] for _, r in rows])) for n in names}
            tot = sum(ts.values())
            top = sorted(names, key=lambda n: -ts[n])[:10]
            d["taker_sell_total_mean"] = tot
            d["taker_buy_total_mean"] = float(sum(tb.values()))
            d["net_change_total_mean"] = float(sum(nc.values()))
            d["top_taker_sellers"] = [{"bot": n, "taker_sell_mean": ts[n], "share": ts[n] / tot if tot else None,
                                       "net_change_mean": nc[n]} for n in top]
            shares = sorted((v / tot for v in ts.values()), reverse=True) if tot else []
            d["top5_share_of_taker_selling"] = float(sum(shares[:5])) if shares else None
        per_pool[p] = d
    comps = {}
    for x, y in (("P", "C"), ("N", "C"), ("P", "N")):
        ax, ay = dict(by[x]), dict(by[y])
        common = sorted(set(ax) & set(ay))
        comps[f"{x}-{y}"] = {m: paired_boot(np.array([ax[s][m] for s in common]), np.array([ay[s][m] for s in common]),
                                             10000, 13) for m in measures}
    out = {"run_id": a.run_id, "exploratory": True, "post_hoc": True, "source_run": a.e2_run,
           "window_attribution": [cfg_y["shock"]["step"], cfg_y["shock"]["step"] + cfg_y["shock"]["duration"] + 200],
           "price_paths_identical_to_source": match, "per_pool": per_pool, "comparisons": comps,
           "per_seed": {p: [{"seed": s, **{k: v for k, v in r.items() if k in measures or k in
                                           ("one_sided_steps", "no_bid_steps", "shock_filled")}} for s, r in rows]
                        for p, rows in by.items()},
           "meta": run_meta(a.run_id, "e2-diag", cfg_y, pools, ROOT, extra={"seeds": seeds,
                                                                             "elapsed_s": round(time.time() - t0, 1)})}
    (out_dir / "e2_diagnostics.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({"identical_paths": match, "per_pool": {p: {k: v for k, v in d.items() if k != "top_taker_sellers"}
                                                             for p, d in per_pool.items()},
                      "P-C": comps["P-C"], "P_top": per_pool["P"].get("top_taker_sellers")}, indent=1))


if __name__ == "__main__":
    main()
