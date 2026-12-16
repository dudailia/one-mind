"""Sandbox runtime pieces: the seeded stand-ins for unseeded numpy RNG constructors, runtime getattr/import
guards, the 'Strategy is not a class' check, and timeouts swallowed by a bare `except:`."""

from __future__ import annotations

import time

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from onemind.sandbox import (
    SAFE_NP,
    BotTimeout,
    SandboxViolation,
    _safe_getattr,
    _safe_import,
    call_with_budget,
    load_strategy_class,
)

from .test_sandbox import bot_with


def draws(expr: str, seed: int):
    """Evaluate `expr` inside a sandboxed bot after seeding the global numpy RNG (what the engine does)."""
    cls = load_strategy_class(bot_with(f"return {expr}"))
    s = cls({})
    np.random.seed(seed)
    return s.on_tick({})


# ---------------------------------------------------------------- unseeded RNG constructors are seeded by the engine


@pytest.mark.parametrize("expr", [
    "np.random.default_rng().random(5).tolist()",
    "np.random.default_rng().random()",
    "np.random.default_rng().integers(10, size=4).tolist()",
    "np.random.default_rng().integers(3, 9)",
    "np.random.default_rng().normal(0, 1, 3).tolist()",
    "np.random.RandomState().rand(3).tolist()",
    "np.random.default_rng(np.random.PCG64()).random(2).tolist()",
    "np.random.Generator(np.random.MT19937()).random(2).tolist()",
    "[np.random.seed(), np.random.rand()][1]",
])
def test_unseeded_rng_is_reproducible_from_global_seed(expr):
    a, b, c = draws(expr, 7), draws(expr, 7), draws(expr, 8)
    assert a == b
    assert a != c


def test_explicitly_seeded_rng_ignores_global_state():
    a = draws("np.random.default_rng(123).random(3).tolist()", 1)
    b = draws("np.random.default_rng(123).random(3).tolist()", 2)
    assert a == b == np.random.default_rng(123).random(3).tolist()
    assert draws("[np.random.seed(5), np.random.rand()][1]", 1) == draws("[np.random.seed(5), np.random.rand()][1]", 2)


@settings(max_examples=60, deadline=None)
@given(low=st.integers(-50, 50), span=st.integers(1, 50), endpoint=st.booleans(), size=st.none() | st.integers(1, 6),
       one_arg=st.booleans(), seed=st.integers(0, 2**31 - 2))
def test_global_backed_integers_in_range(low, span, endpoint, size, one_arg, seed):
    g = SAFE_NP.random.default_rng()
    np.random.seed(seed)
    if one_arg:
        lo, hi = 0, span
        out = g.integers(span, size=size, endpoint=endpoint)
    else:
        lo, hi = low, low + span
        out = g.integers(low, hi, size=size, endpoint=endpoint)
    top = hi if endpoint else hi - 1
    if size is None:
        assert type(out) is int and lo <= out <= top
    else:
        arr = np.asarray(out)
        assert arr.shape == (size,) and arr.dtype == np.int64
        assert ((arr >= lo) & (arr <= top)).all()


def test_global_backed_integers_endpoint_reaches_top():
    g = SAFE_NP.random.default_rng()
    np.random.seed(0)
    assert set(g.integers(0, 1, size=200, endpoint=True).tolist()) == {0, 1}
    assert set(g.integers(0, 1, size=50).tolist()) == {0}


def test_global_backed_random_shape_and_range():
    g = SAFE_NP.random.default_rng()
    np.random.seed(0)
    x = g.random((3, 4))
    assert x.shape == (3, 4) and ((x >= 0) & (x < 1)).all()
    assert isinstance(g.random(), float)


def test_global_backed_generator_hides_private_attributes():
    g = SAFE_NP.random.default_rng()
    with pytest.raises(AttributeError):
        g._bit_generator  # noqa: B018
    with pytest.raises(AttributeError):
        g.__dict_proxy  # noqa: B018
    assert callable(g.choice) and callable(g.normal)


def test_bot_cannot_reach_generator_internals_at_runtime():
    cls = load_strategy_class(bot_with("return getattr(np.random.default_rng(), '_' + 'rand')"))
    with pytest.raises(SandboxViolation):
        cls({}).on_tick({})


# ---------------------------------------------------------------- runtime guards


@pytest.mark.parametrize("name", ["_x", "__class__", "load", "lib", 3, None])
def test_safe_getattr_rejects(name):
    with pytest.raises(SandboxViolation):
        _safe_getattr(np, name)


def test_safe_getattr_default_and_plain_attribute():
    class Obj:
        a = 1

    assert _safe_getattr(Obj(), "a") == 1
    assert _safe_getattr(Obj(), "missing", 42) == 42
    with pytest.raises(AttributeError):
        _safe_getattr(Obj(), "missing")


@pytest.mark.parametrize("name,level", [("os", 0), ("sys", 0), ("math", 1), ("numpy.linalg", 1), ("numpyx", 0)])
def test_safe_import_rejects(name, level):
    with pytest.raises(SandboxViolation):
        _safe_import(name, level=level)


def test_safe_import_returns_sandbox_namespaces():
    import math

    assert _safe_import("math") is math
    assert _safe_import("numpy") is SAFE_NP
    # numpy's own lazy C-level imports are performed but the caller still only gets the safe namespace
    assert _safe_import("numpy._core._methods") is SAFE_NP


def test_strategy_name_bound_to_non_class_is_rejected():
    src = bot_with("return []") + "\nStrategy = 3\n"
    with pytest.raises(SandboxViolation, match="not a class"):
        load_strategy_class(src)


def test_bot_source_executes_with_restricted_builtins_only():
    cls = load_strategy_class(bot_with("return sorted([3, 1, 2]) + [abs(-4), round(2.6)]"))
    assert cls({}).on_tick({}) == [1, 2, 3, 4, 3]


# ---------------------------------------------------------------- time budget: swallowed timeouts are still counted


def test_bare_except_swallowing_timeout_is_still_a_timeout():
    """A bare `except:` catches BotTimeout (a BaseException). The call must still count as a timeout."""
    src = bot_with(
        "try:\n"
        "            x = 0\n"
        "            while True:\n"
        "                x += 1\n"
        "        except:\n"  # noqa: E722 - inside the bot source string
        "            return []"
    )
    s = load_strategy_class(src)({})
    t0 = time.perf_counter()
    with pytest.raises(BotTimeout):
        call_with_budget(s.on_tick, 0.05, {})
    assert time.perf_counter() - t0 < 1.0


def test_python_level_swallow_then_return_raises_after_call():
    calls = []

    def stubborn():
        try:
            while True:
                pass
        except BaseException:  # noqa: BLE001 - simulates a bot that eats every exception once
            calls.append("caught")
            return "finished anyway"

    with pytest.raises(BotTimeout, match="caught by the bot"):
        call_with_budget(stubborn, 0.03)
    assert calls == ["caught"]
    time.sleep(0.06)  # timer cleared: nothing fires afterwards


def test_budget_flag_reset_between_calls():
    def stubborn():
        try:
            while True:
                pass
        except BaseException:  # noqa: BLE001
            return 1

    with pytest.raises(BotTimeout):
        call_with_budget(stubborn, 0.02)
    assert call_with_budget(lambda: 2, 0.5) == 2  # a later fast call is not counted as a timeout


# ---------------------------------------------------------------- process-history independence (fresh interpreter)

COLD_PROBE = r'''
import sys
sys.path.insert(0, sys.argv[1])
from onemind.sandbox import load_strategy_class
METHODS = [("max", ()), ("min", ()), ("sum", ()), ("mean", ()), ("std", ()), ("var", ()), ("prod", ()), ("any", ()),
           ("all", ()), ("clip", (0, 3))]
src = """
class Strategy:
    def __init__(self, params):
        self.expr = params["expr"]
    def on_tick(self, obs):
        name, args = self.expr
        return getattr(np.array([1.0, 2.0, 4.0]), name)(*args)
"""
cls = load_strategy_class(src)
failed = []
for name, args in METHODS:
    try:
        cls({"expr": (name, args)}).on_tick({})
    except Exception as e:
        failed.append(f"ndarray.{name}: {type(e).__name__}: {e}")
print("\n".join(failed))
'''


def test_ndarray_methods_work_in_a_fresh_interpreter():
    """ENGINE BUG (onemind/sandbox.py, _safe_import): ndarray methods such as .max()/.min()/.mean()/.std() lazily
    import numpy._core._methods from C (npy_cache_import_runtime -> PyImport_Import), which resolves __import__ from
    the *calling frame's* builtins, i.e. the bot's restricted builtins. _safe_import rejects 'numpy._core._methods',
    so in a fresh process these methods raise SandboxViolation inside bot code until some non-sandboxed code has
    called the same method once (numpy then caches the import). Bot behaviour therefore depends on process history
    (e.g. P04 and P35 swallow the exception and stop trading in a cold worker). Must run in a fresh interpreter:
    the pytest process has usually warmed numpy's caches already."""
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-c", COLD_PROBE, str(root)], capture_output=True, text=True, cwd=root,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "", "ndarray methods blocked in a fresh interpreter:\n" + r.stdout


WARM_VS_COLD = r'''
import sys
from pathlib import Path
root = Path(sys.argv[1]); sys.path.insert(0, str(root))
import numpy as np
if sys.argv[2] == "warm":
    a = np.arange(5.0)
    a.max(); a.min(); a.mean(); a.std(); a.var(); a.prod(); a.any(); a.all(); a.clip(0, 1); np.percentile(a, 50)
from onemind.sandbox import load_strategy_class
src = """class Strategy:
    def __init__(self, params):
        self.x = []
    def on_tick(self, obs):
        self.x.append(float(len(self.x) % 7))
        a = np.array(self.x)
        try:
            return [a.max(), a.min(), a.mean(), a.std(), a.var(), a.prod(), bool(a.any()), bool(a.all()),
                    float(a.clip(1, 3).sum())]
        except Exception as e:
            return [str(e)]
"""
s = load_strategy_class(src)({})
print([s.on_tick({}) for _ in range(5)])
'''


def test_bot_behaviour_does_not_depend_on_numpy_warmup():
    """Regression for the post-lock sandbox import bug: the same bot gives the same output in a fresh process and in
    a process where numpy's lazy imports were already triggered outside the sandbox."""
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    outs = [subprocess.run([sys.executable, "-c", WARM_VS_COLD, str(root), mode], capture_output=True, text=True,
                           cwd=root, timeout=60) for mode in ("cold", "warm")]
    assert all(o.returncode == 0 for o in outs), [o.stderr for o in outs]
    assert outs[0].stdout == outs[1].stdout
    assert "not allowed" not in outs[0].stdout
