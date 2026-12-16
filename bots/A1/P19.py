import math
import numpy as np


class Strategy:
    """
    The small-town value investor.

    He reads the annual report, estimates what the business is worth, and
    calls his broker only now and then. He buys when the market offers the
    stock well below his estimate of value, with a margin of safety. He
    sells when Mr. Market gets excited and pays well above it. He never
    shorts. Between calls he leaves a good-till-cancelled limit order with
    his broker at his price, and he never chases.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # "Reading the annual reports": a long, slowly built record of prices.
        self.sample_every = 5           # jot down a price every few steps
        self.records = []               # the ledger of observed prices
        self.max_records = 600          # many years of history
        self.warmup_records = 40        # don't act until he's done his homework

        # How often he picks up the telephone.
        self.call_every = 40
        self.last_call = -10**9

        # Standing order he left with the broker: (side, price, qty) or None.
        self.standing = None

        # Discipline.
        self.min_margin = 0.03          # minimum margin of safety
        self.sell_premium_min = 0.04    # minimum premium before selling
        self.lot = 10                   # round lots, like the old days

        self.last_mid = None

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _intrinsic_value(self):
        arr = np.asarray(self.records, dtype=float)
        # A blend of the long-run median and a slow average: conservative and stable.
        med = float(np.median(arr))
        n = len(arr)
        w = np.linspace(0.5, 1.0, n)
        avg = float(np.sum(arr * w) / np.sum(w))
        value = 0.6 * med + 0.4 * avg
        disp = float(np.std(arr)) / value if value > 0 else 0.0
        return value, disp

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        # Determine a usable reference price.
        if not self._valid(mid):
            if self._valid(best_bid) and self._valid(best_ask):
                mid = 0.5 * (best_bid + best_ask)
            else:
                tp = obs.get("trade_prices") or []
                mid = float(tp[-1]) if tp and self._valid(float(tp[-1])) else self.last_mid
        if not self._valid(mid):
            return []
        self.last_mid = mid

        # Keep the ledger: prefer actual trade prices (what people really paid).
        if step % self.sample_every == 0:
            tp = obs.get("trade_prices") or []
            recent = [float(p) for p in tp[-10:] if self._valid(float(p))]
            ref = float(np.median(recent)) if recent else mid
            self.records.append(ref)
            if len(self.records) > self.max_records:
                self.records = self.records[-self.max_records:]

        if len(self.records) < self.warmup_records:
            return []  # still reading the reports

        # Time to call the broker?
        if step - self.last_call >= self.call_every:
            self.last_call = step
            self.standing = self._review(mid, pos)

        if self.standing is None:
            return []

        side, price, qty = self.standing

        # Respect position limits; never go short, never exceed the cap.
        if side == "buy":
            qty = min(qty, self.max_pos - pos, self.max_qty)
        else:
            qty = min(qty, pos, self.max_qty)
        if qty <= 0:
            self.standing = None
            return []

        return [{"side": side, "type": "limit", "price": round(price, 2), "qty": int(qty)}]

    def _review(self, mid, pos):
        """The phone call: look at price vs. value and leave one order."""
        value, disp = self._intrinsic_value()
        if not self._valid(value):
            return None

        margin = max(self.min_margin, 1.0 * disp)
        premium = max(self.sell_premium_min, 1.2 * disp)

        buy_price = value * (1.0 - margin)
        sell_price = value * (1.0 + premium)

        # Target holding: the deeper the discount, the more he owns.
        discount = (value - mid) / value
        if discount >= margin:
            depth = min(1.0, (discount - margin) / max(margin, 1e-6) + 0.3)
            target = int(round(depth * self.max_pos / self.lot)) * self.lot
            target = max(self.lot, min(self.max_pos, target))
        elif mid >= sell_price:
            target = 0
        elif mid >= value * (1.0 + 0.5 * premium):
            # Fairly valued to rich: trim gently, keep the core.
            target = min(pos, (pos // 2 // self.lot) * self.lot)
        else:
            target = pos  # fair value: do nothing, which he does best

        if target > pos:
            qty = min(self.lot, target - pos)
            price = self._round_down(min(buy_price, mid))
            if price <= 0:
                return None
            return ("buy", price, qty)
        if target < pos and pos > 0:
            qty = min(self.lot, pos - target)
            floor_price = value * (1.0 + 0.5 * premium)
            price = self._round_up(max(floor_price, mid))
            return ("sell", price, qty)
        return None
