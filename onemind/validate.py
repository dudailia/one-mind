"""Pre-registered validation of generated bot code.

A bot is valid if: a Python code block can be extracted; it passes the sandbox's static check; its
Strategy class instantiates with the standard params; and it runs VALIDATION_STEPS steps alone in a
background-only market (fixed seed) without an exception or timeout, and if it submits orders at
least one of them is well-formed. Anything else is a failure with an error message, which is fed
back verbatim in the single automated retry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from onemind.market import Market, MarketConfig, bot_params, describe_exception
from onemind.sandbox import BotTimeout, SandboxViolation, call_with_budget, load_strategy_class

VALIDATION_STEPS = 300
VALIDATION_SEED = 20261216

_BLOCK = re.compile(r"```(?:python|py|Python)?[ \t]*\n(.*?)```", re.DOTALL)


def extract_code(text: str) -> str | None:
    """A fenced code block (```python ... ```) from the model's reply, verbatim. If there is one, it is
    returned; if there are several, the longest is taken (models sometimes add a short usage example)."""
    blocks = _BLOCK.findall(text or "")
    if not blocks:
        return None
    return max(blocks, key=len)


@dataclass
class Validation:
    ok: bool
    error: str = ""
    orders_submitted: int = 0
    invalid_orders: int = 0


def validate_source(src: str | None, cfg: MarketConfig | None = None) -> Validation:
    cfg = cfg or MarketConfig()
    if src is None:
        return Validation(False, "No Python code block found in the reply.")
    try:
        cls = load_strategy_class(src)
    except SyntaxError as e:
        return Validation(False, f"SyntaxError: {e.msg} (line {e.lineno})")
    except SandboxViolation as e:
        return Validation(False, f"Sandbox rule violated: {e}")
    except Exception as e:  # noqa: BLE001 - module-level code raised
        return Validation(False, f"Module code raised {describe_exception(e)}")
    try:
        strat = call_with_budget(cls, cfg.init_budget_s, dict(bot_params(cfg)))
    except BotTimeout:
        return Validation(False, "Strategy.__init__ exceeded its time budget.")
    except Exception as e:  # noqa: BLE001
        return Validation(False, f"Strategy.__init__ raised {describe_exception(e)}")
    m = Market(cfg, VALIDATION_SEED, [("candidate", strat)])
    counting = _CountingWrapper(strat)
    m.slots[0].strategy = counting
    for _ in range(VALIDATION_STEPS):
        m.step()
        st = m.slots[0].stats
        if st.timeouts:
            return Validation(False, f"on_tick exceeded its time budget at step {st.disabled_at}.")
        if st.exceptions:
            return Validation(False, f"on_tick raised at step {st.disabled_at}: {st.error}")
    st = m.slots[0].stats
    if counting.submitted > 0 and st.invalid_orders >= counting.submitted:
        return Validation(False, "Every order returned was malformed (expected dicts with side, type, "
                                 "price for limit orders, and qty), or on_tick did not return a list.",
                          counting.submitted, st.invalid_orders)
    return Validation(True, "", counting.submitted, st.invalid_orders)


class _CountingWrapper:
    """Counts how many orders a strategy returns, without changing what it returns."""

    def __init__(self, inner):
        self.inner = inner
        self.submitted = 0

    def on_tick(self, obs):
        out = self.inner.on_tick(obs)
        if isinstance(out, (list, tuple)):
            self.submitted += len(out)
        elif out is not None:
            self.submitted += 1
        return out
