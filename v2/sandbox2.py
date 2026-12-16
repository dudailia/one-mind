"""v2 bot loader: v1's sandbox (onemind.sandbox, frozen) with one change for the noise guard (PREREGISTRATION_v2.md):
every *explicit* seed a bot passes to numpy's random API (np.random.seed, default_rng(seed), RandomState(seed), the bit
generators) is mixed with the current replay salt. Without this, a bot that hard-codes `default_rng(42)` would draw the
same numbers in both replays and pass the noise guard while trading on random numbers. Bots that never seed explicitly
behave exactly as under v1's sandbox (their RNG comes from the global numpy RNG, seeded per replay by the caller).
"""

from __future__ import annotations

import math
import types
import zlib
from typing import Any

import numpy as np

from onemind import sandbox as S

_SALT = [0]


def set_replay_salt(salt: int) -> None:
    """Called before a bot is instantiated for a replay (tape seed, bot key, replay)."""
    _SALT[0] = int(salt) & 0xFFFFFFFF


def _entropy(seed: Any) -> int:
    try:
        return int(seed) & 0xFFFFFFFFFFFFFFFF
    except (TypeError, ValueError):
        return zlib.crc32(repr(seed).encode())


def _mix(seed: Any) -> int:
    return int(np.random.SeedSequence([_entropy(seed), _SALT[0]]).generate_state(1)[0])


def _salted(cls):
    def make(seed=None, *args, **kwargs):
        return cls(S._seed_from_global() if seed is None else _mix(seed), *args, **kwargs)

    return make


def _default_rng(seed=None):
    if seed is None:
        return S._GlobalBackedGenerator()
    return np.random.default_rng(_mix(seed))


def _seed(seed=None):
    np.random.seed(S._seed_from_global() if seed is None else _mix(seed))


def _make_salted_numpy() -> types.SimpleNamespace:
    rnd = S._public_namespace(np.random, {
        "default_rng": _default_rng,
        "seed": _seed,
        "RandomState": _salted(np.random.RandomState),
        **{bg: _salted(getattr(np.random, bg)) for bg in ("PCG64", "PCG64DXSM", "MT19937", "Philox", "SFC64")},
    })
    return S._public_namespace(np, {"random": rnd, "linalg": S._public_namespace(np.linalg),
                                    "fft": S._public_namespace(np.fft)})


SALTED_NP = _make_salted_numpy()


def load_strategy_class(src: str) -> type:
    """v1's load_strategy_class with the salted numpy namespace."""
    tree = S.check_source(src)
    code = compile(tree, "<bot>", "exec")
    ns: dict[str, Any] = {"__builtins__": S.make_builtins(), "__name__": "bot", "math": math, "np": SALTED_NP}
    exec(code, ns)  # noqa: S102 - restricted namespace, statically checked (v1's checker)
    cls = ns.get("Strategy")
    if not isinstance(cls, type):
        raise S.SandboxViolation("Strategy is not a class")
    return cls
