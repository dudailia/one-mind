"""Sandbox: the static allow-list, the restricted runtime namespace, and the per-call time budget."""

from __future__ import annotations

import textwrap
import time

import pytest

from onemind.sandbox import BotTimeout, SandboxViolation, call_with_budget, check_source, load_strategy_class

STUB = """
class Strategy:
    def __init__(self, params):
        pass
    def on_tick(self, obs):
        {body}
"""


def bot_with(body: str) -> str:
    return STUB.format(body=body)


def with_prelude(prelude: str) -> str:
    return textwrap.dedent(prelude) + "\n" + bot_with("return []")


VALID = """
import math
import numpy as np

class Strategy:
    def __init__(self, params):
        self.tick = params["tick_size"]
        self.hist = []
    def _ema(self, xs, a=0.2):
        e = xs[0]
        for x in xs[1:]:
            e = a * x + (1 - a) * e
        return e
    def on_tick(self, obs):
        self.hist.append(obs["mid"])
        if len(self.hist) < 3:
            return []
        z = (self.hist[-1] - self._ema(self.hist)) / max(1e-9, float(np.std(self.hist)))
        if math.isfinite(z) and z > 1:
            return [{"side": "sell", "type": "limit", "price": obs["best_ask"], "qty": 1}]
        return [{"side": "buy", "type": "market", "qty": 1}]
"""


def test_accepts_plain_valid_strategy():
    cls = load_strategy_class(VALID)
    s = cls({"tick_size": 0.01})
    for m in (100.0, 100.01, 100.03, 100.02):
        out = s.on_tick({"mid": m, "best_ask": m + 0.01})
    assert isinstance(out, list)


def test_accepts_from_math_import_and_np_alias():
    load_strategy_class(with_prelude("from math import sqrt, log\nfrom numpy import mean\nimport numpy as np"))


def test_np_and_math_are_provided_without_import():
    cls = load_strategy_class(bot_with("return [math.sqrt(4.0), float(np.mean([1, 3]))]"))
    assert cls({}).on_tick({}) == [2.0, 2.0]


def test_print_is_silenced(capsys):
    cls = load_strategy_class(bot_with("print('hello'); return []"))
    assert cls({}).on_tick({}) == []
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "src",
    [
        with_prelude("import os"),
        with_prelude("import sys"),
        with_prelude("import subprocess"),
        with_prelude("import random"),
        with_prelude("import time"),
        with_prelude("import numpy.linalg"),
        with_prelude("import numpy as n"),
        with_prelude("import math as m"),
        with_prelude("from os import path"),
        with_prelude("from math import *"),
        with_prelude("from numpy import load"),
        with_prelude("from numpy import _core"),
        with_prelude("from . import x"),
        bot_with("import os; return []"),
        bot_with("return open('/etc/passwd').read()"),
        bot_with("exec('x = 1'); return []"),
        bot_with("return eval('1 + 1')"),
        bot_with("return compile('1', 'f', 'eval')"),
        bot_with("return __import__('os')"),
        bot_with("return getattr(self, '__class__')"),
        bot_with("return ().__class__.__bases__"),
        bot_with("return self.__dict__"),
        bot_with("return [].__class__.__mro__[1].__subclasses__()"),
        bot_with("return __builtins__"),
        bot_with("return globals()"),
        bot_with("return locals()"),
        bot_with("return vars(self)"),
        bot_with("setattr(self, 'x', 1); return []"),
        bot_with("return type(self)"),
        bot_with("return breakpoint()"),
        bot_with("return input()"),
        bot_with("return np.load('x.npy')"),
        bot_with("np.save('x.npy', np.zeros(3)); return []"),
        bot_with("return np.fromfile('x')"),
        bot_with("return np.ctypeslib"),
        bot_with("return np.lib"),
        bot_with("return np.testing"),
        bot_with("return np.f2py"),
        bot_with("return np.os"),
        bot_with("return np.sys"),
        bot_with("np.zeros(3).tofile('x'); return []"),
        bot_with("return '{0.__class__}'.format(self)"),
        bot_with("f = (lambda: 0); return f.__code__"),
        bot_with("g = (x for x in []); return g.gi_frame"),
        bot_with("global X; return []"),
        bot_with("x = 0\n        def f():\n            nonlocal x\n        return []"),
        "class Strategy:\n    def __init__(self, p): pass\n    def __getattr__(self, n): return 1\n    def on_tick(self, o): return []",
        "class Strategy:\n    def __init__(self, p): pass\n    async def on_tick(self, o): return []",
        "class Strategy:\n    def __init__(self, p): pass\n    def on_tick(self, o):\n        return []\n__name__",
    ],
)
def test_rejects_forbidden_constructs(src):
    with pytest.raises(SandboxViolation):
        check_source(src)


def test_requires_strategy_with_on_tick():
    with pytest.raises(SandboxViolation):
        check_source("class Strategy:\n    def step(self, o): return []")
    with pytest.raises(SandboxViolation):
        check_source("def on_tick(o): return []")


def test_syntax_error_propagates():
    with pytest.raises(SyntaxError):
        check_source("class Strategy:\n    def on_tick(self, o) return []")


def test_runtime_getattr_blocks_underscore_names():
    # A name assembled at runtime gets past the static check; the runtime getattr must stop it.
    cls = load_strategy_class(bot_with("n = '_' + '_cl' + 'ass_' + '_'; return getattr(self, n)"))
    with pytest.raises(SandboxViolation):
        cls({}).on_tick({})
    cls = load_strategy_class(bot_with("return getattr(np, 'l' + 'oad')"))
    with pytest.raises(SandboxViolation):
        cls({}).on_tick({})
    cls = load_strategy_class(bot_with("return getattr(np, 'mean')([2, 4])"))
    assert cls({}).on_tick({}) == 3.0


def test_runtime_has_no_dangerous_builtins():
    # Names that are not in the restricted builtins raise NameError at run time.
    for name in ("issubclass", "hash", "id", "dir"):
        cls = load_strategy_class(bot_with(f"return {name}"))
        with pytest.raises(NameError):
            cls({}).on_tick({})


def test_runtime_import_of_other_module_blocked():
    # __import__ cannot be named, but an `import` statement inside a function still resolves through
    # the restricted __import__; only math/numpy come back.
    cls = load_strategy_class(bot_with("import math as math; return math.pi"))
    assert cls({}).on_tick({}) == pytest.approx(3.14159, abs=1e-4)


def test_no_builtins_module_reachable_through_numpy_attributes():
    """CLAUDE.md: no `open`/`exec`/`eval`. numpy.ma.core binds the stdlib `builtins` module as a plain
    attribute, so `np.ma.core.builtins.open` reaches the real `open` without any banned name, dunder,
    or underscore attribute. The static check must reject it."""
    with pytest.raises(SandboxViolation):
        check_source(bot_with("return np.ma.core.builtins.open('/etc/hosts').read()"))


def test_no_private_numpy_internals():
    # np._core.numeric.builtins is the same escape via single-underscore internals.
    with pytest.raises(SandboxViolation):
        check_source(bot_with("return np._core.numeric.builtins.eval('1+1')"))


# ---------------------------------------------------------------- time budget


def test_call_with_budget_returns_value_when_fast():
    assert call_with_budget(lambda a, b: a + b, 1.0, 2, 3) == 5


def test_call_with_budget_times_out_slow_bot():
    cls = load_strategy_class(bot_with("x = 0\n        while True:\n            x += 1"))
    s = cls({})
    t0 = time.perf_counter()
    with pytest.raises(BotTimeout):
        call_with_budget(s.on_tick, 0.05, {})
    assert time.perf_counter() - t0 < 1.0


def test_call_with_budget_clears_timer_after_return():
    call_with_budget(lambda: None, 0.05)
    time.sleep(0.1)  # a leftover timer would raise BotTimeout here


def test_timeout_cannot_be_swallowed_by_bot_try_except():
    """Generated code often wraps on_tick in `try: ... except Exception: return []`. BotTimeout
    subclasses Exception and the timer is one-shot, so such a bot swallows the timeout, runs past its
    budget, and returns normally: the timeout is neither enforced nor counted."""
    src = bot_with(
        "try:\n"
        "            x = 0\n"
        "            while True:\n"
        "                x += 1\n"
        "        except Exception:\n"
        "            return []"
    )
    s = load_strategy_class(src)({})
    with pytest.raises(BotTimeout):
        call_with_budget(s.on_tick, 0.05, {})
