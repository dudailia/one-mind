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
import math
import re
import signal
from collections.abc import Callable
from typing import Any

import numpy as np

DUNDER = re.compile(r"^__.*__$")

ALLOWED_MODULES = {"math": math, "numpy": np}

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


class SandboxViolation(Exception):
    """Static check failed."""


class BotTimeout(Exception):
    """A bot call exceeded its time budget."""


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
    if name in ALLOWED_MODULES and level == 0:
        return ALLOWED_MODULES[name]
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
    ns: dict[str, Any] = {"__builtins__": make_builtins(), "__name__": "bot", "math": math, "np": np}
    exec(code, ns)  # noqa: S102 - restricted namespace, statically checked
    cls = ns.get("Strategy")
    if not isinstance(cls, type):
        raise SandboxViolation("Strategy is not a class")
    return cls


def _alarm_handler(signum, frame):  # pragma: no cover - exercised via timeouts
    raise BotTimeout("time budget exceeded")


def call_with_budget(fn: Callable[..., Any], budget_s: float, *args: Any) -> Any:
    """Call fn(*args) with a wall-clock budget (SIGALRM via setitimer; main thread only).

    Timeouts are the single wall-clock-dependent path in the simulator. Budgets are set far above
    normal bot cost (see onemind.market defaults), and every timeout is counted and reported, so a
    run can be checked for whether this path fired.
    """
    old = signal.signal(signal.SIGALRM, _alarm_handler)
    signal.setitimer(signal.ITIMER_REAL, budget_s)
    try:
        return fn(*args)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)
