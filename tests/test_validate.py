"""Pre-registered validation: code extraction and the validate_source decision."""

from __future__ import annotations

import pytest

from onemind.validate import extract_code, validate_source

from .conftest import MOMENTUM, QUOTER


def test_extract_single_block():
    text = "Here is the bot:\n```python\nclass Strategy:\n    pass\n```\nDone."
    assert extract_code(text) == "class Strategy:\n    pass\n"


@pytest.mark.parametrize("fence", ["```python", "```py", "```Python", "```", "```python  "])
def test_extract_fence_variants(fence):
    assert extract_code(f"{fence}\nx = 1\n```") == "x = 1\n"


def test_extract_takes_longest_block():
    text = "```python\nbig = 1\nbigger = 2\n```\nusage:\n```python\ns = 1\n```"
    assert extract_code(text) == "big = 1\nbigger = 2\n"


@pytest.mark.parametrize("text", [None, "", "no code here", "```python x = 1```", "`x = 1`"])
def test_extract_none(text):
    assert extract_code(text) is None


def test_extract_is_verbatim():
    body = "class Strategy:\n\tdef on_tick(self, o):  # tabs and trailing spaces   \n\t\treturn []\n"
    assert extract_code(f"```python\n{body}```") == body


@pytest.mark.parametrize("src", [QUOTER, MOMENTUM])
def test_valid_bots_pass(src):
    v = validate_source(src)
    assert v.ok, v.error
    assert v.orders_submitted > 0


def test_silent_bot_passes():
    src = "class Strategy:\n    def __init__(self, p): pass\n    def on_tick(self, o): return []\n"
    v = validate_source(src)
    assert v.ok and v.orders_submitted == 0


@pytest.mark.parametrize(
    "src,fragment",
    [
        (None, "No Python code block"),
        ("class Strategy:\n    def on_tick(self, o) return []", "SyntaxError"),
        ("import os\nclass Strategy:\n    def on_tick(self, o): return []", "Sandbox rule violated"),
        ("x = 1 / 0\nclass Strategy:\n    def on_tick(self, o): return []", "Module code raised ZeroDivisionError"),
        ("class Strategy:\n    def __init__(self, p): raise ValueError('nope')\n    def on_tick(self, o): return []",
         "__init__ raised ValueError"),
        ("class Strategy:\n    def __init__(self): pass\n    def on_tick(self, o): return []", "__init__ raised TypeError"),
        ("class Strategy:\n    def __init__(self, p): self.n = 0\n    def on_tick(self, o):\n"
         "        self.n += 1\n        if self.n > 100:\n            return o['nope']\n        return []",
         "on_tick raised at step 100: KeyError"),
        ("class Strategy:\n    def __init__(self, p): pass\n    def on_tick(self, o): return [{'side': 'up'}]",
         "Every order returned was malformed"),
        ("class Strategy:\n    def __init__(self, p): pass\n    def on_tick(self, o): return 5", "Every order returned"),
    ],
)
def test_invalid_bots_fail_with_message(src, fragment):
    v = validate_source(src)
    assert not v.ok
    assert fragment in v.error, v.error


def test_slow_on_tick_fails_validation():
    from onemind.market import MarketConfig

    src = ("class Strategy:\n    def __init__(self, p): pass\n    def on_tick(self, o):\n"
           "        x = 0\n        while True:\n            x += 1\n")
    v = validate_source(src, MarketConfig(tick_budget_s=0.05))
    assert not v.ok and "time budget" in v.error


def test_slow_init_fails_validation():
    from onemind.market import MarketConfig

    src = ("class Strategy:\n    def __init__(self, p):\n        x = 0\n        while True:\n            x += 1\n"
           "    def on_tick(self, o): return []\n")
    v = validate_source(src, MarketConfig(init_budget_s=0.05))
    assert not v.ok and "__init__ exceeded" in v.error


def test_validation_is_deterministic():
    a, b = validate_source(QUOTER), validate_source(QUOTER)
    assert (a.ok, a.orders_submitted, a.invalid_orders) == (b.ok, b.orders_submitted, b.invalid_orders)
