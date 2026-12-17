"""Crowding scanner (v2 Phase 19, RESEARCH PROTOTYPE; in this simulator only).

  uv run onemind scan path/to/strategy.py [--json] [--top 5]
  python -m v2.scan path/to/strategy.py

Runs a strategy in the sandbox on the standard scan tapes (10 open-loop tapes of the v2 engine, seeds 7000-7009), and
reports:
- its behavior fingerprint: activity, passive share, typical holding time, and its correlation with five simple market
  signals (short momentum, long trend, order flow, touch imbalance, spread);
- its nearest neighbours among every archived bot (v1 and v2 pools), by correlation of binned position changes;
- a crowding score: the share of the archive's trading (activity-weighted, active bots only) done by bots whose behavior
  correlates with this one above +0.5 (same side), from 0 (nobody trades like it) to 100 (everyone does); bots below
  -0.5 (trading against it) are reported separately as a mirror score; with a plain-English summary.
The archive (v2/results/scan_archive/archive.npz + archive.json) is built by v2/scripts/build_scan_archive.py.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from onemind.validate import validate_source
from v2 import metrics as M
from v2.engine import V2MarketConfig
from v2.evalpool import replay_one
from v2.tape import Tape, make_tape

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "v2" / "results" / "scan_archive"
SCAN_SEEDS = list(range(7000, 7010))
SCAN_STEPS = 5000
BIN = 10
CROWD_R = 0.5
SIGNALS = {
    "short_momentum": "short-term price moves",
    "long_trend": "the longer trend (last 200 steps)",
    "order_flow": "the background order flow (buyers vs sellers)",
    "touch_imbalance": "the size imbalance at the best bid and ask",
    "spread": "the width of the bid-ask spread",
}


@dataclass
class Fingerprint:
    activity: float  # mean trade-steps per tape (steps with a position change)
    activity_frac: float
    passive_share: float  # maker volume / total fill volume
    mean_abs_position: float
    holding_steps: float  # mean length of runs with an unchanged nonzero position
    exposures: dict[str, float] = field(default_factory=dict)  # contemporaneous corr of binned behavior with signals
    self_agreement: float = float("nan")
    clock_agreement: float = float("nan")
    idle_reason: str = ""


def _tapes(cfg: V2MarketConfig | None = None, seeds: list[int] | None = None, steps: int = SCAN_STEPS) -> list[Tape]:
    cfg = cfg or V2MarketConfig()
    return [make_tape(cfg, s, steps) for s in (seeds or SCAN_SEEDS)]


def signal_matrix(tape: Tape, bin_size: int = BIN) -> np.ndarray:
    """(bins, 5) market signals over each bin, z-scored per tape: mid change over the bin, mid change over the 200 steps
    ending at the bin's end, signed trade volume printed during the bin, mean touch imbalance and mean spread over the
    bin. Exposures are contemporaneous correlations: they describe what a bot trades along with, not what it predicts."""
    mids = np.asarray(tape.mids, float)
    T = len(mids)
    nb = T // bin_size
    imb = np.array([(s["bids"][0][1] - s["asks"][0][1]) / max(1, s["bids"][0][1] + s["asks"][0][1])
                    if s["bids"] and s["asks"] else 0.0 for s in tape.snaps])
    spr = np.array([s["spread"] for s in tape.snaps], float)
    flow = np.array([sum(side * qty for side, _p, qty in arr) for arr in tape.arrivals], float)  # signed background volume
    out = np.zeros((nb, len(SIGNALS)))
    for k in range(nb):
        a, b = k * bin_size, min(T - 1, (k + 1) * bin_size)
        out[k] = (mids[b] - mids[a], mids[b] - mids[max(0, b - 200)], flow[a:b].sum(), imb[a:b].mean(), spr[a:b].mean())
    sd = out.std(axis=0)
    return (out - out.mean(axis=0)) / np.where(sd > 0, sd, 1.0)


def replay_bot(key: str, src: str, tapes: list[Tape], cfg: V2MarketConfig) -> dict:
    pa, pb, stats = [], [], []
    for t in tapes:
        p, s = replay_one(key, src, t, cfg)
        q, _ = replay_one(key, src, t, cfg, "#B")
        pa.append(p)
        pb.append(q)
        stats.append(s)
    return {"pos_a": np.stack(pa)[:, :, None], "pos_b": np.stack(pb)[:, :, None], "stats": stats}


def fingerprint(r: dict, signals: list[np.ndarray]) -> tuple[Fingerprint, np.ndarray]:
    pos = r["pos_a"][:, :, 0]
    beh = M.behavior(r["pos_a"], BIN)
    x = np.vstack(beh)[:, 0]
    sa = M.self_agreement(beh, M.behavior(r["pos_b"], BIN))
    idle = M.idle_mask(beh, sa)
    act = M.trade_steps(r["pos_a"])[:, 0].astype(float)
    maker = sum(s.get("maker_qty", 0) for s in r["stats"])
    taker = sum(s.get("taker_qty", 0) for s in r["stats"])
    runs = []
    for p in pos:
        ch = np.flatnonzero(np.diff(p) != 0)
        edges = np.concatenate([[0], ch + 1, [len(p)]])
        runs += [int(b - a) for a, b in zip(edges[:-1], edges[1:], strict=True) if p[a] != 0]
    S = np.vstack(signals)
    expo = {}
    for j, name in enumerate(SIGNALS):
        expo[name] = float(np.corrcoef(x, S[:, j])[0, 1]) if x.std() > 0 and S[:, j].std() > 0 else 0.0
    fp = Fingerprint(activity=float(act.mean()), activity_frac=float(act.mean() / pos.shape[1]),
                     passive_share=float(maker / (maker + taker)) if maker + taker else 0.0,
                     mean_abs_position=float(np.abs(pos).mean()), holding_steps=float(np.mean(runs)) if runs else 0.0,
                     exposures=expo, self_agreement=float(idle["self_agreement"][0]),
                     clock_agreement=float(idle["clock_agreement"][0]), idle_reason=idle["reason"][0])
    return fp, x


def load_archive() -> tuple[np.ndarray, list[dict]]:
    z = np.load(ARCHIVE / "archive.npz")
    meta = json.loads((ARCHIVE / "archive.json").read_text())
    return z["X"], meta["bots"]


def neighbours_and_crowding(x: np.ndarray, X: np.ndarray, bots: list[dict], top: int = 5,
                            exclude: str | None = None) -> dict:
    """x: (bins,) behavior; X: (bins, n_archive). Correlations with every archived bot; crowding over active bots."""
    xc = x - x.mean()
    Xc = X - X.mean(axis=0)
    den = np.sqrt((xc * xc).sum() * (Xc * Xc).sum(axis=0))
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where(den > 0, (xc @ Xc) / np.where(den > 0, den, 1), 0.0)
    mask = np.array([b["key"] != exclude for b in bots])
    active = np.array([not b["idle_reason"] for b in bots]) & mask
    w = np.array([b["activity"] for b in bots]) * active
    ok = w.sum() > 0 and x.std() > 0
    # crowding = same-side only (bots that buy when it buys); bots that mirror it are reported separately
    crowd = float(100 * w[r > CROWD_R].sum() / w.sum()) if ok else 0.0
    mirror = float(100 * w[r < -CROWD_R].sum() / w.sum()) if ok else 0.0
    order = [i for i in np.argsort(-np.abs(r)) if mask[i]][:top]
    def entry(i):
        return {"key": bots[i]["key"], "pool": bots[i]["pool"], "label": bots[i].get("label", ""),
                "summary": bots[i].get("summary", ""), "corr": float(r[i])}

    near = [entry(i) for i in order]
    cand = [i for i in range(len(bots)) if mask[i]]
    same = max(cand, key=lambda i: r[i], default=None)
    against = min(cand, key=lambda i: r[i], default=None)
    return {"crowding_score": crowd, "mirror_score": mirror, "n_archive": int(mask.sum()),
            "n_active_archive": int(active.sum()), "n_similar": int((r[active] > CROWD_R).sum()) if ok else 0,
            "n_mirror": int((r[active] < -CROWD_R).sum()) if ok else 0, "neighbours": near,
            "closest_same_side": entry(same) if same is not None and r[same] > 0 else None,
            "closest_against": entry(against) if against is not None and r[against] < 0 else None}


def explain(fp: Fingerprint, nc: dict) -> str:
    if fp.idle_reason:
        why = {"zero_variance": "it never changed its position on the scan tapes",
               "noise": "its trades are driven mostly by random numbers (two runs on the same market disagree)",
               "clock": "its trades follow the step counter rather than the market",
               "failed": "it failed validation"}[fp.idle_reason]
        return f"Not scored as an active strategy: {why}."
    top = max(fp.exposures.items(), key=lambda kv: abs(kv[1]))
    style = ("trades with" if top[1] > 0 else "trades against") + f" {SIGNALS[top[0]]}"

    s = (f"Trades in {100 * fp.activity_frac:.0f}% of steps, {100 * fp.passive_share:.0f}% of its volume passive, "
         f"keeping a nonzero position unchanged for {fp.holding_steps:.0f} step{'s' if round(fp.holding_steps) != 1 else ''} on average. Its strongest link to a simple signal: it {style} "
         f"(correlation {top[1]:+.2f}). ")
    if nc.get("closest_same_side"):
        n = nc["closest_same_side"]
        s += f"Most similar archived bot: {n['key']} (correlation {n['corr']:+.2f}). "
    if nc.get("closest_against") and nc["closest_against"]["corr"] < -CROWD_R:
        n = nc["closest_against"]
        s += f"Strongest counterparty: {n['key']} (correlation {n['corr']:+.2f}). "
    s += (f"Crowding score {nc['crowding_score']:.0f}/100: {nc['n_similar']} of {nc['n_active_archive']} active archived "
          f"bots trade on the same side as it (correlation above {CROWD_R}), weighted by how much they trade.")
    if nc.get("n_mirror"):
        s += (f" A further {nc['n_mirror']} trade against it (correlation below -{CROWD_R}; "
              f"{nc['mirror_score']:.0f}/100 by the same weighting).")
    return s


def scan_source(src: str, key: str = "scan/candidate", top: int = 5, tapes: list[Tape] | None = None,
                archive: tuple[np.ndarray, list[dict]] | None = None, exclude: str | None = None) -> dict:
    v = validate_source(src)
    if not v.ok:
        return {"valid": False, "error": v.error}
    cfg = V2MarketConfig()
    tapes = tapes or _tapes(cfg)
    r = replay_bot(key, src, tapes, cfg)
    fp, x = fingerprint(r, [signal_matrix(t) for t in tapes])
    X, bots = archive or load_archive()
    nc = neighbours_and_crowding(x, X, bots, top, exclude)
    return {"valid": True, "fingerprint": asdict(fp), **nc, "explanation": explain(fp, nc),
            "scan_tapes": [t.seed for t in tapes], "prototype": "research prototype; in this simulator only"}


def cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="onemind")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("scan", help="scan a strategy file for crowding (research prototype)")
    sp.add_argument("path")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--top", type=int, default=5)
    a = ap.parse_args(argv)
    src = Path(a.path).read_text()
    archive = load_archive()
    # a file that is itself archived (same source text) is not its own neighbour
    same = [b["key"] for b in archive[1]
            if b.get("file") and (ROOT / b["file"]).exists() and (ROOT / b["file"]).read_text() == src]
    res = scan_source(src, top=a.top, archive=archive, exclude=same[0] if same else None)
    if same:
        res["excluded_self"] = same[0]
    if a.json:
        print(json.dumps(res, indent=1))
    elif not res["valid"]:
        print(f"invalid strategy: {res['error']}")
    else:
        if res.get("excluded_self"):
            print(f"(this file is archived as {res['excluded_self']}; it is left out of its own comparison)\n")
        print(res["explanation"])
        print("\nNearest archived bots:")
        for n in res["neighbours"]:
            print(f"  {n['corr']:+.2f}  {n['key']:<28} {n['summary'][:80]}")
        print("\n(research prototype; scores describe behavior in the ONE MIND simulator only)")
    return 0 if res["valid"] else 1


if __name__ == "__main__":
    sys.exit(cli(["scan", *sys.argv[1:]] if sys.argv[1:2] != ["scan"] else sys.argv[1:]))
