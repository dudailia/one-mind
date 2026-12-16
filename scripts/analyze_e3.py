"""E3 (exploratory): code similarity vs behavior similarity, hidden twins, persona traits.

uv run python scripts/analyze_e3.py --e1-run e1-main
Writes results/<e1_run>/e3_summary.json. Everything here is exploratory and labelled so.
"""

from __future__ import annotations

import argparse
import ast
import io
import itertools
import json
import re
import sys
import tokenize
from pathlib import Path

import numpy as np
import yaml
from scipy.stats import spearmanr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onemind.metrics import behavior_from_positions  # noqa: E402

TWIN_THRESHOLD = 0.9  # from PLAN.md


def token_shingles(src: str, n: int = 4) -> set:
    toks = []
    try:
        for t in tokenize.generate_tokens(io.StringIO(src).readline):
            if t.type in (tokenize.NAME, tokenize.OP, tokenize.NUMBER):
                toks.append(t.string)
            elif t.type == tokenize.STRING:
                toks.append("STR")
    except (tokenize.TokenError, IndentationError):
        pass
    return {tuple(toks[i:i + n]) for i in range(max(0, len(toks) - n + 1))}


def ast_shingles(src: str, n: int = 4) -> set:
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return set()
    seq = [type(node).__name__ for node in ast.walk(tree)]
    return {tuple(seq[i:i + n]) for i in range(max(0, len(seq) - n + 1))}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def horizon_rank(h: str) -> int:
    h = h.lower()
    for rank, keys in ((1, ("microsecond", "sub-second", "second")), (2, ("minute",)), (3, ("intraday", "hour", "full day")),
                       (4, ("day",)), (5, ("week",)), (6, ("month", "year"))):
        if any(k in h for k in keys):
            return rank
    return 0


def risk_rank(r: str) -> int:
    r = r.lower()
    for rank, k in ((4, "reckless"), (3, "high"), (2, "moderate"), (1, "low")):
        if re.match(rf"\s*{k}", r):
            return rank
    return 0


def behavior_features(pos: np.ndarray, mids: np.ndarray, maxpos: int, bin_size: int) -> dict:
    """pos: (n_tapes, T) one bot; mids: (n_tapes, T) tape mids at snapshot. Features averaged over tapes."""
    act, absp, turn, trend = [], [], [], []
    for i in range(pos.shape[0]):
        p = pos[i].astype(float)
        d = np.diff(np.concatenate([[0.0], p]))
        act.append(float((d != 0).mean()))
        absp.append(float(np.abs(p).mean() / maxpos))
        turn.append(float(np.abs(d).sum() / len(d) * 1000))
        b = behavior_from_positions(pos[i][:, None], bin_size)[:, 0]
        # mid at the end of each bin; r[j] = log return over bin j+1
        m_end = mids[i][bin_size - 1::bin_size][: len(b)]
        r = np.diff(np.log(m_end))
        # position change in bin k vs the return over bin k-1 (k = 2 .. nb-1)
        x, y = b[2:], r[: len(b) - 2]
        if len(x) > 2 and x.std() > 0 and y.std() > 0:
            trend.append(float(np.corrcoef(x, y)[0, 1]))
    return {"activity": float(np.mean(act)), "mean_abs_position": float(np.mean(absp)),
            "turnover_per_1000": float(np.mean(turn)), "trend_score": float(np.mean(trend)) if trend else float("nan")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e1-run", required=True)
    ap.add_argument("--config", default="experiments/e1.yaml")
    a = ap.parse_args()
    cfg = yaml.safe_load(Path(a.config).read_text())
    run_dir = ROOT / "results" / a.e1_run
    summary = json.loads((run_dir / "e1_summary.json").read_text())
    labels = summary["labels"]
    corr = np.load(run_dir / "e1_corr_all.npy")
    lab_i = {lab: i for i, lab in enumerate(labels)}
    src = {lab: (ROOT / "bots" / lab.split("/")[0] / f"{lab.split('/')[1]}.py").read_text() for lab in labels}
    tok = {lab: token_shingles(s) for lab, s in src.items()}
    asts = {lab: ast_shingles(s) for lab, s in src.items()}

    out: dict = {"run_id": a.e1_run, "exploratory": True, "twin_threshold": TWIN_THRESHOLD}
    # code vs behavior, within each pool
    cvb = {}
    for pool in ("P", "N", "C"):
        labs = [lab for lab in labels if lab.startswith(pool + "/")]
        rows = []
        for x, y in itertools.combinations(labs, 2):
            c = corr[lab_i[x], lab_i[y]]
            if np.isfinite(c):
                rows.append((jaccard(tok[x], tok[y]), jaccard(asts[x], asts[y]), float(c)))
        if len(rows) > 5:
            r = np.array(rows)
            cvb[pool] = {"n_pairs": len(rows), "spearman_token_vs_behavior": float(spearmanr(r[:, 0], r[:, 2])[0]),
                         "spearman_ast_vs_behavior": float(spearmanr(r[:, 1], r[:, 2])[0]),
                         "mean_token_jaccard": float(r[:, 0].mean()), "mean_ast_jaccard": float(r[:, 1].mean()),
                         "pairs": [[round(u, 4), round(v, 4), round(w, 4)] for u, v, w in rows]}
    out["code_vs_behavior"] = cvb

    # hidden twins: pairs from different personas (pool P) with behavior corr > threshold
    personas = {p["id"]: p for p in yaml.safe_load((ROOT / "generation" / "personas.yaml").read_text())}
    twins = []
    pl = [lab for lab in labels if lab.startswith("P/")]
    for x, y in itertools.combinations(pl, 2):
        c = corr[lab_i[x], lab_i[y]]
        if np.isfinite(c) and c > TWIN_THRESHOLD:
            twins.append({"a": x.split("/")[1], "b": y.split("/")[1], "corr": float(c),
                          "token_jaccard": jaccard(tok[x], tok[y]), "ast_jaccard": jaccard(asts[x], asts[y]),
                          "a_archetype": personas[x.split("/")[1]]["archetype"],
                          "b_archetype": personas[y.split("/")[1]]["archetype"]})
    twins.sort(key=lambda t: -t["corr"])
    out["twins"] = twins
    # also the top-10 most similar P pairs regardless of threshold (descriptive)
    allp = sorted(((float(corr[lab_i[x], lab_i[y]]), x, y) for x, y in itertools.combinations(pl, 2)
                   if np.isfinite(corr[lab_i[x], lab_i[y]])), reverse=True)
    out["top_pairs_P"] = [{"a": x.split("/")[1], "b": y.split("/")[1], "corr": c} for c, x, y in allp[:10]]

    # cross-pool twins (P vs N): how many P bots have a near-identical N bot
    nl = [lab for lab in labels if lab.startswith("N/")]
    cross = []
    for x in pl:
        cs = [(corr[lab_i[x], lab_i[y]], y) for y in nl if np.isfinite(corr[lab_i[x], lab_i[y]])]
        if cs:
            c, y = max(cs)
            cross.append({"p": x.split("/")[1], "nearest_n": y.split("/")[1], "corr": float(c)})
    out["nearest_neutral_for_each_persona"] = cross

    # persona traits vs behavior features
    pos = np.load(run_dir / "e1_positions_P.npy")  # (tapes, T, n)
    mids = np.load(run_dir / "e1_mids.npy")
    ids = json.loads((run_dir / "e1_bots.json").read_text())["P"]
    feats = {}
    for j, bid in enumerate(ids):
        feats[bid] = behavior_features(pos[:, :, j], mids, 100, cfg["bin_size"])
    out["features_P"] = feats
    traits = []
    for trait, fn in (("horizon", lambda p: horizon_rank(p["horizon"])), ("risk", lambda p: risk_rank(p["risk_appetite"]))):
        xs = [fn(personas[b]) for b in ids]
        for feat in ("activity", "mean_abs_position", "turnover_per_1000", "trend_score"):
            ys = [feats[b][feat] for b in ids]
            ok = [(x, y) for x, y in zip(xs, ys, strict=True) if x > 0 and np.isfinite(y)]
            if len(ok) > 5:
                rho = spearmanr([u for u, _ in ok], [v for _, v in ok])[0]
                traits.append({"trait": trait, "feature": feat, "spearman": float(rho), "n": len(ok)})
    out["traits"] = traits
    out["trait_coding"] = {"horizon": "1 sub-second/seconds, 2 minutes, 3 intraday/hours, 4 days, 5 weeks, 6 months/years "
                                      "(first matching keyword)", "risk": "1 low, 2 moderate, 3 high, 4 reckless (first word)"}
    (run_dir / "e3_summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({"twins": len(twins), "top_pairs_P": out["top_pairs_P"][:5],
                      "code_vs_behavior": {k: {kk: vv for kk, vv in v.items() if kk != "pairs"} for k, v in cvb.items()},
                      "traits": traits}, indent=1))


if __name__ == "__main__":
    main()
