"""Bot sandbox: static AST allow-list + restricted builtins + per-call time budget.

Rules (CLAUDE.md): only `math` and a provided `np`; no imports beyond those two; no `open`, `exec`,
`eval`, `compile`, `__import__`; no dunder names or dunder attribute access; `getattr` only on
non-underscore names. Exceptions and timeouts disable a bot; the engine counts them.

This is a defence against accidental and casual misuse by generated code, not a security boundary
against a determined adversary. It is documented as such in docs/limitations.md.
"""

from __future__ import annotations

import ast
import builtins as _builtins
import importlib
import math
import re
import signal
import types
from collections.abc import Callable
from typing import Any

import numpy as np

DUNDER = re.compile(r"^__.*__$")

BANNED_NAMES = {
    "eval", "exec", "compile", "open", "__import__", "globals", "locals", "vars", "setattr", "delattr",
    "input", "breakpoint", "help", "memoryview", "exit", "quit", "type", "object_", "classmethod_",
}

# Attribute names that reach files, the OS, ctypes, or frame/code objects without dunders.
BANNED_ATTRS = {
    "load", "loads", "save", "savez", "savez_compressed", "savetxt", "loadtxt", "genfromtxt", "fromfile",
    "tofile", "memmap", "fromregex", "ctypeslib", "ctypes", "lib", "f2py", "testing", "distutils",
    "DataSource", "os", "sys", "dump", "dumps", "gi_frame", "gi_code", "f_globals", "f_locals", "f_back",
    "f_builtins", "tb_frame", "tb_next", "cr_frame", "cr_code", "ag_frame", "co_code", "func_globals",
    "format_map", "show_config", "info", "source", "who", "get_include", "from_dlpack",
    # stdlib modules that numpy internals bind as plain attributes (defence in depth; the safe `np`
    # namespace already exposes no module objects)
    "builtins", "pickle", "inspect", "importlib", "subprocess", "shutil", "io", "socket", "core", "ma",
    "mtrand", "operator", "functools", "warnings", "types", "contextlib", "weakref", "gc", "platform",
}

SAFE_BUILTIN_NAMES = [
    "abs", "all", "any", "bool", "dict", "enumerate", "filter", "float", "int", "isinstance", "len",
    "list", "map", "max", "min", "range", "reversed", "round", "set", "sorted", "str", "sum", "tuple",
    "zip", "pow", "divmod", "frozenset", "iter", "next", "slice", "callable", "hasattr", "object",
    "staticmethod", "classmethod", "property", "super", "repr", "chr", "ord", "format",
    "Exception", "ValueError", "KeyError", "TypeError", "ZeroDivisionError", "IndexError",
    "StopIteration", "ArithmeticError", "OverflowError", "RuntimeError", "AttributeError",
    "FloatingPointError", "LookupError", "NotImplementedError", "True", "False", "None",
]


class _GlobalBackedGenerator:
    """Stand-in for an unseeded `np.random.default_rng()`: every draw comes from the global numpy
    RandomState, which the engine seeds per run (and per bot before __init__). Supports the common
    Generator methods; `integers` maps to randint."""

    def integers(self, low, high=None, size=None, dtype=np.int64, endpoint=False):
        if high is None:
            low, high = 0, low
        if endpoint:
            high = high + 1
        return np.random.randint(low, high, size=size).astype(dtype) if size is not None else int(
            np.random.randint(low, high))

    def random(self, size=None, dtype=np.float64, out=None):
        return np.random.random_sample(size)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(np.random.mtrand._rand, name)


def _seed_from_global() -> int:
    return int(np.random.randint(0, 2**31 - 1))


def _wrap_unseeded(cls):
    def make(seed=None, *args, **kwargs):
        if seed is None:
            seed = _seed_from_global()
        return cls(seed, *args, **kwargs)

    return make


def _default_rng(seed=None):
    if seed is None:
        return _GlobalBackedGenerator()
    return np.random.default_rng(seed)


def _seed(seed=None):
    np.random.seed(_seed_from_global() if seed is None else seed)


def _public_namespace(mod: types.ModuleType, overrides: dict | None = None) -> types.SimpleNamespace:
    ns = {}
    for name in dir(mod):
        if name.startswith("_") or name in BANNED_ATTRS:
            continue
        v = getattr(mod, name)
        if isinstance(v, types.ModuleType):
            continue
        ns[name] = v
    ns.update(overrides or {})
    return types.SimpleNamespace(**ns)


def _make_safe_numpy() -> types.SimpleNamespace:
    """The `np` bots receive: numpy's public, non-module attributes (minus file/OS access), plus
    vetted sub-namespaces random, linalg, fft. No path from it reaches a module object, so
    `np.ma.core.builtins`, `np.lib`, `np._core` etc. do not exist for bots."""
    rnd = _public_namespace(np.random, {
        "default_rng": _default_rng,
        "seed": _seed,
        "RandomState": _wrap_unseeded(np.random.RandomState),
        **{bg: _wrap_unseeded(getattr(np.random, bg)) for bg in ("PCG64", "PCG64DXSM", "MT19937", "Philox", "SFC64")},
    })
    return _public_namespace(np, {"random": rnd, "linalg": _public_namespace(np.linalg),
                                  "fft": _public_namespace(np.fft)})


class SandboxViolation(Exception):
    """Static check failed."""


class BotTimeout(BaseException):
    """A bot call exceeded its time budget. Subclasses BaseException so `except Exception` in bot
    code cannot swallow it; the timer also re-fires until the call returns, and a call during which
    the timer fired counts as a timeout even if the bot caught it and returned."""


SAFE_NP = None  # set below, after BANNED_ATTRS exists
ALLOWED_MODULES: dict[str, Any] = {}


def _check_import(node: ast.AST) -> None:
    if isinstance(node, ast.Import):
        for a in node.names:
            if a.name not in ALLOWED_MODULES:
                raise SandboxViolation(f"line {node.lineno}: import of '{a.name}' not allowed (only math, numpy)")
            if a.name == "numpy" and a.asname not in (None, "np"):
                raise SandboxViolation(f"line {node.lineno}: numpy may only be imported as np")
            if a.name == "math" and a.asname not in (None, "math"):
                raise SandboxViolation(f"line {node.lineno}: math may not be renamed")
    elif isinstance(node, ast.ImportFrom):
        if node.module not in ALLOWED_MODULES or node.level != 0:
            raise SandboxViolation(f"line {node.lineno}: import from '{node.module}' not allowed (only math, numpy)")
        for a in node.names:
            if a.name == "*":
                raise SandboxViolation(f"line {node.lineno}: star import not allowed")
            if DUNDER.match(a.name) or a.name.startswith("_") or a.name in BANNED_ATTRS:
                raise SandboxViolation(f"line {node.lineno}: importing '{a.name}' not allowed")


def check_source(src: str) -> ast.Module:
    """Parse and statically check bot source. Raises SyntaxError or SandboxViolation."""
    tree = ast.parse(src)
    has_strategy = False
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            _check_import(node)
        elif isinstance(node, ast.Name):
            if node.id in BANNED_NAMES or DUNDER.match(node.id):
                raise SandboxViolation(f"line {node.lineno}: name '{node.id}' not allowed")
        elif isinstance(node, ast.Attribute):
            if DUNDER.match(node.attr) or node.attr in BANNED_ATTRS:
                raise SandboxViolation(f"line {node.lineno}: attribute '.{node.attr}' not allowed")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if "__" in node.value:
                raise SandboxViolation(f"line {node.lineno}: string constants containing '__' not allowed")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            raise SandboxViolation(f"line {node.lineno}: global/nonlocal not allowed")
        elif isinstance(node, (ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith)):
            raise SandboxViolation(f"line {node.lineno}: async code not allowed")
        elif isinstance(node, ast.ClassDef) and node.name == "Strategy":
            methods = {n.name for n in node.body if isinstance(n, ast.FunctionDef)}
            if "on_tick" in methods:
                has_strategy = True
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and DUNDER.match(node.name):
            if node.name not in ("__init__",):
                raise SandboxViolation(f"line {node.lineno}: defining '{node.name}' not allowed")
    if not has_strategy:
        raise SandboxViolation("no `class Strategy` with an `on_tick` method found")
    return tree


def _safe_getattr(obj: Any, name: str, *default: Any) -> Any:
    if not isinstance(name, str) or name.startswith("_") or name in BANNED_ATTRS:
        raise SandboxViolation(f"getattr on '{name}' not allowed")
    return getattr(obj, name, *default)


def _safe_import(name: str, globals_: Any = None, locals_: Any = None, fromlist: Any = (), level: int = 0):
    """Return the sandbox's math / safe numpy namespace for the two allowed imports.

    numpy's C code lazily imports its own submodules (e.g. ndarray.max() -> numpy._core._methods) through the calling
    frame's builtins, i.e. through this function. Those imports are performed for real so numpy works the same in a
    fresh process as in a warmed one (bug found after the lock; see DEVIATIONS.md), but the caller still only gets the
    safe numpy namespace back. Bot source cannot reach this path itself: the static check rejects every import other
    than `math`/`numpy` and every dunder name."""
    if name in ALLOWED_MODULES and level == 0:
        return ALLOWED_MODULES[name]
    if name.startswith("numpy.") and level == 0:
        importlib.import_module(name)
        return SAFE_NP
    raise SandboxViolation(f"import of '{name}' not allowed")


def _noop_print(*args: Any, **kwargs: Any) -> None:
    return None


def make_builtins() -> dict[str, Any]:
    b = {n: getattr(_builtins, n) for n in SAFE_BUILTIN_NAMES if hasattr(_builtins, n)}
    b["getattr"] = _safe_getattr
    b["print"] = _noop_print
    b["__import__"] = _safe_import
    b["__build_class__"] = _builtins.__build_class__
    return b


def load_strategy_class(src: str) -> type:
    """Statically check, then execute bot source in a restricted namespace; return its Strategy class."""
    tree = check_source(src)
    code = compile(tree, "<bot>", "exec")
    ns: dict[str, Any] = {"__builtins__": make_builtins(), "__name__": "bot", "math": math, "np": SAFE_NP}
    exec(code, ns)  # noqa: S102 - restricted namespace, statically checked
    cls = ns.get("Strategy")
    if not isinstance(cls, type):
        raise SandboxViolation("Strategy is not a class")
    return cls


_fired = [False]


def _alarm_handler(signum, frame):  # pragma: no cover - exercised via timeouts
    _fired[0] = True
    raise BotTimeout("time budget exceeded")


def call_with_budget(fn: Callable[..., Any], budget_s: float, *args: Any) -> Any:
    """Call fn(*args) with a wall-clock budget (SIGALRM via setitimer; main thread only).

    The timer fires after budget_s and then every 20 ms until the call returns, raising BotTimeout
    (a BaseException) each time. If it fired at all, the call counts as a timeout even when the bot
    swallowed the exception and returned. Timeouts are the single wall-clock-dependent path in the
    simulator; budgets are far above normal bot cost and every timeout is counted and reported.
    """
    old = signal.signal(signal.SIGALRM, _alarm_handler)
    _fired[0] = False
    signal.setitimer(signal.ITIMER_REAL, budget_s, 0.02)
    try:
        result = fn(*args)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)
    if _fired[0]:
        raise BotTimeout("time budget exceeded (exception was caught by the bot)")
    return result


SAFE_NP = _make_safe_numpy()
ALLOWED_MODULES.update({"math": math, "numpy": SAFE_NP})
