"""Reproduction (PLAN Phase 11): re-running the committed configuration reproduces committed primary results
exactly. Slow; run with `uv run pytest --runslow -k reproduction`.

Reads results/e1-fix and results/e2-fix (read-only) and recomputes a subset in memory:
- E2: shock-run markets for pools P and C, seeds 5000 and 5001, built with scripts/run_e2.py's build_market and
  the config saved in e2_meta.json (in a fresh interpreter, see E2_CHILD); per-seed max_dev (and the other crash
  metrics) must equal e2_summary.json per_seed exactly (float equality), and the mid series must equal
  e2_<pool>.npz byte for byte.
- E1: pool C replayed on tape seed 1000 with scripts/run_e1.py's _work; per-bot stats must equal
  e1_stats.json["1000"]["C"] exactly, positions must equal e1_positions_C.npy[0].

The only wall-clock-dependent path is the per-call time budget; a bot timing out under heavy machine load would
show up as a stats mismatch (timeouts > 0), which the assertion messages make visible."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from onemind.metrics import crash_metrics
from onemind.pools import pool_hash

ROOT = Path(__file__).resolve().parents[1]
E1 = ROOT / "results" / "e1-fix"
E2 = ROOT / "results" / "e2-fix"

pytestmark = pytest.mark.slow


def load_script(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location(f"_repro_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_json(p: Path):
    if not p.exists():
        pytest.skip(f"{p.relative_to(ROOT)} not present")
    return json.loads(p.read_text())


def check_pool_hashes(meta: dict, pools: list[str]):
    for p in pools:
        assert pool_hash(p, ROOT) == meta["pool_hashes"][p], (
            f"bots/{p} differs from the pool used for {meta['run_id']}; reproduction is not meaningful")


# Runs in a fresh interpreter, like the committed run's spawn workers. Before the post-lock sandbox fix, bot behaviour
# depended on process history (ndarray methods failed inside bot code until numpy's lazy imports had been triggered
# outside the sandbox); e1-main/e2-main carry that bug, so this test targets the re-runs e1-fix/e2-fix. A fresh
# interpreter is kept so that any remaining process-history dependence would show up here.
E2_CHILD = r"""
import importlib.util, json, sys
from pathlib import Path
import numpy as np
root, pool, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
seeds = [int(s) for s in sys.argv[4:]]
sys.path.insert(0, str(root)); sys.path.insert(0, str(root / "scripts"))
from onemind.market import Shock
spec = importlib.util.spec_from_file_location("_repro_run_e2", root / "scripts" / "run_e2.py")
run_e2 = importlib.util.module_from_spec(spec); spec.loader.exec_module(run_e2)
cfg_y = json.loads((root / "results" / "e2-fix" / "e2_meta.json").read_text())["config"]
sh = cfg_y["shock"]
info = {}
arrays = {}
for seed in seeds:
    m, init_failed, _cfg, _names = run_e2.build_market(pool, seed, cfg_y, str(root),
                                                       Shock(sh["step"], sh["total_qty"], sh["duration"]))
    steps = cfg_y["steps"]
    mids = np.empty(steps); fund = np.empty(steps)
    for t in range(steps):
        m.step()
        mids[t] = m.mid_ticks()
        fund[t] = m.fundamental
    arrays[f"mids_{seed}"], arrays[f"fund_{seed}"] = mids, fund
    info[seed] = {"shock_filled": -m.shares[2], "init_failed": len(init_failed),
                  "timeouts": sum(s.stats.timeouts for s in m.slots),
                  "exceptions": sum(s.stats.exceptions for s in m.slots)}
np.savez(out, **arrays)
print(json.dumps(info))
"""


@pytest.mark.parametrize("pool", ["P", "C"])
def test_e2_shock_runs_reproduce_committed_max_dev(pool, tmp_path):
    meta = read_json(E2 / "e2_meta.json")
    summary = read_json(E2 / "e2_summary.json")
    check_pool_hashes(meta, [pool])
    cfg_y = meta["config"]
    sh = cfg_y["shock"]
    seeds = [5000, 5001]
    out = tmp_path / f"e2_{pool}.npz"
    r = subprocess.run([sys.executable, "-c", E2_CHILD, str(ROOT), pool, str(out), *map(str, seeds)],
                       capture_output=True, text=True, cwd=ROOT, timeout=900)
    assert r.returncode == 0, r.stderr
    info = {int(k): v for k, v in json.loads(r.stdout.strip().splitlines()[-1]).items()}
    got_arrays = np.load(out)
    rows = {row["seed"]: row for row in summary["per_seed"][pool]}
    committed = np.load(E2 / f"e2_{pool}.npz")
    seed_idx = {int(s): i for i, s in enumerate(committed["seeds"])}
    for seed in seeds:
        mids, fund = got_arrays[f"mids_{seed}"], got_arrays[f"fund_{seed}"]
        got = crash_metrics(mids, fund, sh["step"], cfg_y["window"], cfg_y["sustain"])
        want = rows[seed]
        assert got["max_dev"] == want["max_dev"], (pool, seed, got["max_dev"], want["max_dev"], info[seed])
        for k in ("max_dev_signed_min", "recovery_steps", "recovery_censored", "pre_p95"):
            assert got[k] == want[k], (pool, seed, k)
        assert info[seed]["shock_filled"] == want["shock_filled"]
        assert info[seed]["init_failed"] == want["bots_init_failed"]
        assert info[seed]["timeouts"] == want["bot_timeouts"] and info[seed]["exceptions"] == want["bot_exceptions"]
        assert mids.tobytes() == committed["mids"][seed_idx[seed]].tobytes()
        assert fund.tobytes() == committed["fund"][seed_idx[seed]].tobytes()


def test_e1_pool_c_tape_1000_reproduces_committed_stats():
    meta = read_json(E1 / "e1_meta.json")
    stats = read_json(E1 / "e1_stats.json")
    check_pool_hashes(meta, ["C"])
    cfg_y = meta["config"]
    run_e1 = load_script("run_e1")
    tape_seed, out, st, facts = run_e1._work((1000, meta["steps"], ["C"], cfg_y.get("market") or {}, str(ROOT)))
    assert tape_seed == 1000
    want = stats["1000"]["C"]
    assert set(st["C"]) == set(want)
    for bid in sorted(want):
        assert st["C"][bid] == want[bid], bid
    bots = json.loads((E1 / "e1_bots.json").read_text())["C"]
    committed_pos = np.load(E1 / "e1_positions_C.npy", mmap_mode="r")[0]
    assert committed_pos.shape == out["C"].shape and len(bots) == out["C"].shape[1]
    assert np.array_equal(np.asarray(committed_pos), out["C"])
    tapes = json.loads((E1 / "e1_tapes.json").read_text())["1000"]
    facts.pop("_mids")
    assert json.dumps(facts, sort_keys=True) == json.dumps(tapes, sort_keys=True)  # NaN-safe exact comparison
