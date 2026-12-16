"""Replay bot pools on v2 open-loop tapes (two replays per bot for the noise guard) and score them with v2.metrics.

Each bot is replayed alone on every tape (v1's open-loop design on the v2 engine), once with its RNG seeded from
(tape seed, bot key) and once from (tape seed, bot key + salt); explicit seeds inside bot code are mixed with the same
replay seed (v2.sandbox2). Bot key = "<pool>/<bot id>".
"""

from __future__ import annotations

from multiprocessing import get_context
from pathlib import Path

import numpy as np

from onemind.market import bot_params
from onemind.sandbox import BotTimeout, call_with_budget
from v2 import metrics as M
from v2.engine import V2MarketConfig
from v2.sandbox2 import load_strategy_class, set_replay_salt
from v2.tape import Tape, bot_seed, make_tape, replay

ROOT = Path(__file__).resolve().parents[1]


def pool_sources(pool_dir: Path) -> list[tuple[str, str]]:
    return [(f.stem, f.read_text()) for f in sorted(Path(pool_dir).glob("*.py"))]


def replay_one(key: str, src: str, tape: Tape, cfg: V2MarketConfig, salt: str = "") -> tuple[np.ndarray, dict]:
    T = len(tape.snaps)
    rs = bot_seed(tape.seed, key + salt)
    np.random.seed(rs)
    set_replay_salt(rs)  # explicit seeds in bot code are mixed with this (v2.sandbox2)
    try:
        cls = load_strategy_class(src)
        strat = call_with_budget(cls, cfg.init_budget_s, dict(bot_params(cfg)))
    except (Exception, BotTimeout) as e:  # noqa: BLE001 - counted: zero behavior on this tape
        return np.zeros(T, dtype=np.int32), {"init_error": f"{type(e).__name__}: {e}"[:300]}
    return replay(strat, tape, cfg)


def _tape_job(args):
    seed, steps, market, bots, salt_b = args
    cfg = V2MarketConfig(**market)
    tape = make_tape(cfg, seed, steps)
    pa = np.zeros((steps, len(bots)), dtype=np.int32)
    pb = np.zeros((steps, len(bots)), dtype=np.int32)
    stats = {}
    for j, (key, src) in enumerate(bots):
        pa[:, j], stats[key] = replay_one(key, src, tape, cfg)
        if salt_b is not None:
            pb[:, j], _ = replay_one(key, src, tape, cfg, salt_b)
    return seed, pa, pb, stats, tape.mids


def replay_pools(bots: list[tuple[str, str]], seeds: list[int], steps: int, market: dict | None = None,
                 salt_b: str | None = "#B", workers: int = 7) -> dict:
    """bots = [(key, source)]. Returns pos_a, pos_b (n_tapes, steps, n) int32, per-tape stats, keys, seeds."""
    jobs = [(s, steps, market or {}, bots, salt_b) for s in seeds]
    if workers <= 1:
        res = [_tape_job(j) for j in jobs]
    else:
        with get_context("spawn").Pool(min(workers, len(jobs))) as pool:
            res = pool.map(_tape_job, jobs, chunksize=1)
    res.sort(key=lambda r: r[0])
    return {"keys": [k for k, _ in bots], "seeds": [r[0] for r in res],
            "pos_a": np.stack([r[1] for r in res]), "pos_b": np.stack([r[2] for r in res]),
            "stats": {str(r[0]): r[3] for r in res}, "mids": np.stack([r[4] for r in res])}


def pool_measures(pos_a: np.ndarray, pos_b: np.ndarray | None, bin_size: int, n_slots: int,
                  guards: bool = True, noise_min: float = M.NOISE_MIN, clock_max: float = M.CLOCK_MAX) -> dict:
    """Behavior, activity, idle mask and point measures for one pool (columns = valid bots; n_slots >= columns)."""
    beh = M.behavior(pos_a, bin_size)
    act = M.trade_steps(pos_a).astype(float)
    sa = M.self_agreement(beh, M.behavior(pos_b, bin_size)) if pos_b is not None else None
    idle = M.idle_mask(beh, sa, guards=guards, noise_min=noise_min, clock_max=clock_max)
    ne, kish = M.weighted_neff(beh, act, idle["idle"])
    return {"beh": beh, "act": act, "idle": idle["idle"], "idle_info": idle, "n_slots": n_slots,
            "neff_w": ne, "kish": kish, "median_activity": M.median_activity(act, idle["idle"], n_slots),
            "activity_per_bot": act.mean(axis=0).tolist()}
