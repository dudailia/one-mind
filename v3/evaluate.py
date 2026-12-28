"""Part 3 evaluation (v3/DECLARATION.md; exploratory). Two steps; both read frozen v1/v2 results and never write to them.

  uv run python scripts/run_e1.py --run-id e1-opus56 --pools P56 N56 --bots-root v3      # v1's runner, v1's 30 tapes
  uv run python -m v3.evaluate replay --run-id opus56 [--bots-root v3]                    # the 30 held-out v2 tapes
  uv run python -m v3.evaluate score --run-id opus56 --e1-run e1-opus56

`score` first recomputes the saved numbers of P, N, C (runs e1-fix, e1-activity) and of P, C, Z (run noise-baseline) and
stops if any differs. Writes v3/results/<run_id>/summary.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import yaml
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from e1_activity import trade_steps, weighted_pr  # noqa: E402

from onemind.metrics import (  # noqa: E402
    behavior_from_positions,
    bootstrap_neff,
    ci,
    neff_of_behavior,
    participation_ratio,
    tape_moments,
)
from onemind.pools import pool_hash  # noqa: E402
from v2.evalpool import pool_measures, replay_pools  # noqa: E402
from v2.scripts.noise_baseline import price_response  # noqa: E402

RES = ROOT / "results"
OUT = ROOT / "v3" / "results"
V2R = ROOT / "v2" / "results"
OL = yaml.safe_load((ROOT / "v2" / "experiments" / "heldout.yaml").read_text())["open_loop"]
HELD_MARKET = yaml.safe_load((ROOT / "v2" / "experiments" / "heldout.yaml").read_text()).get("market")
SEEDS_V2 = [OL["tape_seed0"] + i for i in range(OL["n_tapes"])]
BIN = 10
COUNT_BOOT, COUNT_SEED = 10000, 7  # experiments/e1.yaml
W_BOOT, W_SEED = 2000, 310  # scripts/e1_activity.py
N_PERM, PERM_SEED = 10000, 56
PAIRS = [("N56", "N"), ("P56", "P"), ("N56", "C"), ("P56", "C"), ("P56", "N56"), ("P2", "P")]


def close(a, b, what: str) -> None:
    if not np.allclose(a, b, rtol=1e-9, atol=1e-9):
        raise SystemExit(f"cannot reproduce saved {what}: {a} vs {b}")


# ------------------------------------------------------------------ v1 tapes: count and activity-weighted N_eff
def load_v1(e1_run: str) -> dict:
    out = {}
    for run, pools in (("e1-fix", ["P", "N", "C"]), ("e1-stretch", ["P2"]), (e1_run, ["P56", "N56"])):
        d = RES / run
        meta = json.loads((d / "e1_meta.json").read_text())
        assert meta["seeds"] == list(range(1000, 1030)) and meta["steps"] == 5000 and meta["config"]["bin_size"] == BIN
        ids = json.loads((d / "e1_bots.json").read_text())
        stats = json.loads((d / "e1_stats.json").read_text())
        for p in pools:
            pos = np.load(d / f"e1_positions_{p}.npy")
            per = [stats[str(s)][p] for s in meta["seeds"]]
            out[p] = {"ids": ids[p], "beh": [behavior_from_positions(x, BIN) for x in pos],
                      "act": trade_steps(pos).astype(float),
                      "maker": sum(b.get("maker_qty", 0) for s in per for b in s.values()),
                      "taker": sum(b.get("taker_qty", 0) for s in per for b in s.values()),
                      "init_errors": sum("init_error" in b for s in per for b in s.values())}
    return out


def corr_of(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    keep = x.std(axis=0) > 0
    return np.corrcoef(x[:, keep], rowvar=False), keep


def weighted_boot(d: dict) -> tuple[dict, dict]:
    mom = {p: tape_moments(d[p]["beh"]) for p in d}

    def stat(p, tw):
        cnt, s1, s2 = mom[p]
        c, a, b = float(tw @ cnt), np.tensordot(tw, s1, 1), np.tensordot(tw, s2, 1)
        cov = b / c - np.outer(a / c, a / c)
        v = np.diag(cov)
        k = v > 1e-12 * max(1.0, float(np.max(np.abs(v))))
        sd = np.sqrt(v[k])
        return weighted_pr(cov[np.ix_(k, k)] / np.outer(sd, sd), (tw @ d[p]["act"])[k])

    n = len(next(iter(d.values()))["beh"])
    rng = np.random.default_rng(W_SEED)
    boot = {p: np.empty((W_BOOT, 2)) for p in d}
    for b in range(W_BOOT):
        tw = np.bincount(rng.integers(0, n, n), minlength=n).astype(float)
        for p in d:
            boot[p][b] = stat(p, tw)
    return {p: stat(p, np.ones(n)) for p in d}, boot


def relabel_test(a: dict, b: dict) -> dict:
    """Two-sided relabeling test of a - b: the bots of both pools are split at random into groups of the same sizes."""
    x = np.hstack([np.vstack(a["beh"]), np.vstack(b["beh"])])
    w = np.concatenate([a["act"].mean(0), b["act"].mean(0)])
    c, keep = corr_of(x)
    full = np.zeros((x.shape[1], x.shape[1]))
    full[np.ix_(keep, keep)] = c * c
    na = a["act"].shape[1]

    def stats(idx):
        i = idx[keep[idx]]
        s = full[np.ix_(i, i)]
        v = w[i] / w[i].sum()
        return len(i) / s.sum(), 1.0 / (v @ s @ v)  # N_eff / n included = n^2 / ||C||^2 / n; weighted N_eff

    al = np.arange(x.shape[1])
    obs = np.subtract(stats(al[:na]), stats(al[na:]))
    rng = np.random.default_rng(PERM_SEED)
    null = np.empty((N_PERM, 2))
    for k in range(N_PERM):
        q = rng.permutation(al)
        null[k] = np.subtract(stats(q[:na]), stats(q[na:]))
    p = (1 + (np.abs(null) >= np.abs(obs) - 1e-12).sum(0)) / (N_PERM + 1)
    return {"neff_norm": {"diff": float(obs[0]), "p": float(p[0]), "null95": ci(null[:, 0])},
            "neff_w": {"diff": float(obs[1]), "p": float(p[1]), "null95": ci(null[:, 1])}}


def stacks(x: np.ndarray, ids: list[str]) -> list[list[str]]:
    c, keep = corr_of(x)
    d = np.clip(1 - c, 0, 2)
    np.fill_diagonal(d, 0)
    lab = fcluster(linkage(squareform((d + d.T) / 2, checks=False), method="average"), 0.5, "distance")
    kept = [i for i, k in zip(ids, keep, strict=True) if k]
    return sorted(([b for b, g in zip(kept, lab, strict=True) if g == v] for v in set(lab)), key=lambda g: (-len(g), g[0]))


def stacks_v1(d: dict, trio: tuple[str, str, str]) -> dict[str, list[list[str]]]:
    """v1's stacks (scripts/analyze_e1.py): persona, plain and classic pools clustered together, then split by pool."""
    x = np.hstack([np.vstack(d[p]["beh"]) for p in trio])
    g = stacks(x, [f"{p}/{i}" for p in trio for i in d[p]["ids"]])
    out = {}
    for p in trio:
        own = [[b.split("/", 1)[1] for b in s if b.startswith(f"{p}/")] for s in g]
        out[p] = sorted((s for s in own if s), key=lambda s: (-len(s), s[0]))
    return out


def bins_check(e1_run: str) -> dict:
    """Post-hoc: count N_eff of the plain pools at v1's two pre-registered sensitivity bin sizes."""
    out = {}
    for p, run in (("N", "e1-fix"), ("N56", e1_run)):
        pos = np.load(RES / run / f"e1_positions_{p}.npy")
        out[p] = {str(b): neff_of_behavior(np.vstack([behavior_from_positions(x, b) for x in pos]))[0] for b in (1, 50)}
    return out


def merged(a: dict, b: dict, ia: list[str], ib: list[str]) -> dict:
    """The two pools as one: is a bot of one model as close to the other model's bots as to its own?"""
    x = np.hstack([np.vstack(a["beh"]), np.vstack(b["beh"])])
    c, keep = corr_of(x)
    who = np.concatenate([np.zeros(len(ia)), np.ones(len(ib))])[keep]
    A, B = who == 0, who == 1

    def off(m):
        return float((m.sum() - np.trace(m)) / (m.shape[0] * (m.shape[0] - 1)))

    ne_w, _ = weighted_pr(c, np.concatenate([a["act"].mean(0), b["act"].mean(0)])[keep])
    return {"n_included": int(len(who)), "neff": participation_ratio(c), "neff_w": ne_w,
            "mean_corr_within_new": off(c[np.ix_(A, A)]), "mean_corr_within_old": off(c[np.ix_(B, B)]),
            "mean_corr_between": float(c[np.ix_(A, B)].mean()),
            "stacks": stacks(x, [f"new/{i}" for i in ia] + [f"old/{i}" for i in ib])}


# ------------------------------------------------------------------ held-out tapes: price response
def do_replay(a) -> None:
    out = OUT / a.run_id
    f = out / "positions_heldout.npz"
    if f.exists():
        raise SystemExit(f"{f} exists")
    root = Path(a.bots_root)
    out.mkdir(parents=True, exist_ok=True)
    arr, stats = {}, {}
    for p in ("P56", "N56"):
        files = sorted((root / "bots" / p).glob("*.py"))
        r = replay_pools([(f"{p}/{x.stem}", x.read_text()) for x in files], SEEDS_V2, OL["steps"], HELD_MARKET,
                         OL["replay_salt_b"], a.workers)
        arr[f"{p}_a"], arr[f"{p}_b"], arr["mids"] = r["pos_a"], r["pos_b"], r["mids"]
        stats[p] = r["stats"]
        print(p, r["pos_a"].shape, flush=True)
    np.savez_compressed(f, seeds=np.array(SEEDS_V2), **arr)
    (out / "stats_heldout.json").write_text(json.dumps(stats, sort_keys=True))


def heldout(run_dir: Path) -> dict:
    saved = json.loads((V2R / "noise-baseline" / "summary.json").read_text())
    z = np.load(run_dir / "positions_heldout.npz")
    assert list(z["seeds"]) == SEEDS_V2
    raw = {p: (z[f"{p}_a"], z[f"{p}_b"]) for p in ("N56", "P56")}
    for p in ("N", "P", "C"):
        q = np.load(V2R / "final" / f"positions_{p}.npz")
        assert list(q["seeds"]) == SEEDS_V2
        raw[p] = (q["pos_a"], q["pos_b"])
    q = np.load(V2R / "noise-baseline" / "positions_Z.npz")
    raw["Z"] = (q["pos_a"], q["pos_a"])
    rets = []
    for m in np.log(z["mids"]):
        rets.append(np.diff(np.append(m[::BIN], m[-1]))[: OL["steps"] // BIN])
    out = {"tapes": SEEDS_V2, "pools": {}}
    for p, (pa, pb) in raw.items():
        m = pool_measures(pa, pb, BIN, 40)
        pr = price_response(m["beh"], m["idle"], rets)
        out["pools"][p] = {"neff_w": m["neff_w"], "kish": m["kish"], "n_idle": int(m["idle"].sum()),
                           "median_activity": m["median_activity"], "price_response": pr}
        if p in ("P", "C", "Z"):
            close(pr["median_abs_r_after_move"], saved["price_response"][p]["median_abs_r_after_move"], f"price response {p}")
            close(pr["share_detectable"], saved["price_response"][p]["share_detectable"], f"detectable share {p}")
            close(m["neff_w"], saved["pools"][p]["neff_w"], f"held-out neff_w {p}")
    return out


# ------------------------------------------------------------------ reading rules (declaration, "How it will be read")
def answer(diffs: dict, pool: str) -> str:
    below = [diffs[f"{pool}-C"][m]["ci95"][1] < 0 for m in ("neff_norm", "neff_w")]
    return "yes" if all(below) else "no" if not any(below) else "mixed"


def change(diff: dict, perm: dict) -> str:
    lo, hi = diff["ci95"]
    if perm["p"] < 0.05 and (lo > 0 or hi < 0):
        return "more diverse" if lo > 0 else "less diverse"
    return "no clear change"


def do_score(a) -> None:
    out_dir = OUT / a.run_id
    if (out_dir / "summary.json").exists():
        raise SystemExit("summary.json exists")
    d = load_v1(a.e1_run)
    bs = bootstrap_neff({p: d[p]["beh"] for p in d}, COUNT_BOOT, COUNT_SEED)
    wp, wb = weighted_boot(d)
    e1s = json.loads((RES / "e1-activity" / "e1_activity.json").read_text())
    for p in ("P", "N", "C"):
        close(bs["point"][p]["neff"], e1s["filters"]["baseline"]["pools"][p]["neff"], f"count N_eff {p}")
        close(wp[p][0], e1s["weighted"][p]["neff_w"], f"weighted N_eff {p}")
        close(ci(wb[p][:, 0]), e1s["weighted"][p]["neff_w_ci95"], f"weighted CI {p}")
    by_pool = {**stacks_v1(d, ("P2", "N", "C")), **stacks_v1(d, ("P", "N", "C"))}
    by_pool.update({p: g for p, g in stacks_v1(d, ("P56", "N56", "C")).items() if p != "C"})
    emb = json.loads((RES / "e1-fix" / "e1_embedding.json").read_text())["points"]
    for p in ("P", "N", "C"):
        lab = [q["cluster"] for q in emb if q["id"].startswith(f"{p}/") and q["cluster"] is not None]
        close([len(s) for s in by_pool[p]], sorted((lab.count(v) for v in set(lab)), reverse=True), f"stacks {p}")
    pools = {}
    for p in d:
        x = np.vstack(d[p]["beh"])
        pt = bs["point"][p]
        g = by_pool[p]
        pools[p] = {"n_bots": len(d[p]["ids"]), "n_included": pt["n_included"], "neff": pt["neff"],
                    "neff_ci95": ci(bs["boot_raw"][p]), "neff_norm": pt["neff_norm"], "neff_norm_ci95": ci(bs["boot_norm"][p]),
                    "mean_corr": pt["mean_corr"], "neff_w": wp[p][0], "neff_w_ci95": ci(wb[p][:, 0]), "kish": wp[p][1],
                    "median_trade_steps": float(np.median(d[p]["act"].mean(0))),
                    "passive_share": d[p]["maker"] / max(1, d[p]["maker"] + d[p]["taker"]),
                    "init_errors": d[p]["init_errors"], "stack_sizes": [len(s) for s in g], "stacks": g,
                    "zero_variance": [i for i, s in zip(d[p]["ids"], x.std(0), strict=True) if s == 0],
                    "trade_steps": dict(zip(d[p]["ids"], d[p]["act"].mean(0).tolist(), strict=True))}
    diffs = {}
    for x, y in PAIRS:
        diffs[f"{x}-{y}"] = {
            "neff_norm": {"point": bs["point"][x]["neff_norm"] - bs["point"][y]["neff_norm"],
                          "ci95": ci(bs["boot_norm"][x] - bs["boot_norm"][y])},
            "neff_w": {"point": wp[x][0] - wp[y][0], "ci95": ci(wb[x][:, 0] - wb[y][:, 0])}}
    perm = {f"{x}-{y}": relabel_test(d[x], d[y]) for x, y in (("N56", "N"), ("P56", "P"), ("P2", "P"))}
    for k, t in perm.items():
        for m in t:
            close(t[m]["diff"], diffs[k][m]["point"], f"relabel statistic {k} {m}")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    res = {"run_id": a.run_id, "e1_run": a.e1_run, "exploratory": True, "pre_registered": False, "git_head": head,
           "created_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
           "models": {"P56": "claude-opus-5-6", "N56": "claude-opus-5-6", "P": "claude-opus-5-5", "N": "claude-opus-5-5",
                      "P2": "claude-opus-5-5"},
           "pool_hashes": {p: pool_hash(p, Path(a.bots_root)) for p in ("P56", "N56")},
           "pools": pools, "diffs": diffs, "relabel": perm,
           "reading": {"still_one_mind": {p: answer(diffs, p) for p in ("N56", "P56")},
                       "change": {k: {m: change(diffs[k][m], perm[k][m]) for m in ("neff_norm", "neff_w")} for k in perm}},
           "merged_plain": merged(d["N56"], d["N"], d["N56"]["ids"], d["N"]["ids"]),
           "bins_check": bins_check(a.e1_run),
           "heldout": heldout(out_dir)}
    (out_dir / "summary.json").write_text(json.dumps(res, indent=1, default=float) + "\n")
    for p, v in pools.items():
        print(p, {k: (round(x, 3) if isinstance(x, float) else x) for k, x in v.items() if k not in ("stacks", "trade_steps")})
    print(json.dumps({"diffs": diffs, "relabel": perm, "reading": res["reading"]}, indent=1, default=float))
    print({k: v for k, v in res["merged_plain"].items() if k != "stacks"}, [len(s) for s in res["merged_plain"]["stacks"]])
    for p, v in res["heldout"]["pools"].items():
        print(p, {k: (round(x, 4) if isinstance(x, float) else x) for k, x in {**v, **v["price_response"]}.items() if k != "price_response"})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["replay", "score"])
    ap.add_argument("--run-id", default="opus56")
    ap.add_argument("--e1-run", default="e1-opus56")
    ap.add_argument("--bots-root", default=str(ROOT / "v3"))
    ap.add_argument("--workers", type=int, default=7)
    a = ap.parse_args()
    (do_replay if a.cmd == "replay" else do_score)(a)


if __name__ == "__main__":
    main()
