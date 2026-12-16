import math
import numpy as np


class Strategy:
    """
    1970s NYSE floor specialist, one stock, one post.

    The book is mine to keep orderly. I quote both sides every step, because
    continuity is the obligation. When sellers flood in, I stand on the bid.
    When buyers rush, I lean on the offer. I narrow a wide spread when I can,
    and I earn the turn for being the one who is always there. My own inventory
    tilts my quotes so I work back toward flat, but I do not walk away from the
    post. Only when I am pinned near the limit do I take the street's price to
    get some room back.

    "When nobody else will take the other side, I have to."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Lookbacks and lean parameters.
        self.flow_window = 12
        self.vol_window = 30
        self.flow_threshold = 0.30  # Flow imbalance that counts as a "rush".
        self.inv_skew_ticks = 3.0   # Ticks of skew at full inventory.
        self.hard_limit = 0.92      # Fraction of max position that counts as pinned.

        self.last_mid = None
        self.ewma_flow = 0.0

    # ------------------------------------------------------------------ helpers
    def _rp(self, p):
        """Round a price to the tick grid."""
        t = self.tick
        return round(round(p / t) * t, 2)

    def _num(self, x):
        try:
            v = float(x)
            if math.isnan(v) or math.isinf(v):
                return None
            return v
        except Exception:
            return None

    # --------------------------------------------------------------- main hook
    def on_tick(self, obs: dict) -> list:
        try:
            return self._quote(obs)
        except Exception:
            return []

    def _quote(self, obs):
        t = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        tps = list(obs.get("trade_prices") or [])
        tvs = list(obs.get("trade_volumes") or [])

        bb = self._num(obs.get("best_bid"))
        ba = self._num(obs.get("best_ask"))
        mid = self._num(obs.get("mid"))

        if bids and bb is None:
            bb = self._num(bids[0][0])
        if asks and ba is None:
            ba = self._num(asks[0][0])

        if mid is None:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif tps:
                mid = self._num(tps[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
        if mid is None or mid <= 0:
            return []

        # If one side of the book is empty, I am the market on that side.
        if bb is None or bb <= 0:
            bb = mid - 2 * t
        if ba is None or ba <= 0:
            ba = mid + 2 * t
        if ba <= bb:
            bb, ba = mid - t, mid + t
        spread = ba - bb
        spread_ticks = max(1, int(round(spread / t)))

        # Read the tape: who is pressing?
        flow = 0.0
        if tvs:
            w = tvs[-self.flow_window:]
            arr = np.array([self._num(v) or 0.0 for v in w], dtype=float)
            # Weight recent prints more heavily.
            wts = np.linspace(0.5, 1.5, len(arr))
            denom = float(np.sum(np.abs(arr) * wts))
            if denom > 0:
                flow = float(np.sum(arr * wts)) / denom
        self.ewma_flow = 0.6 * self.ewma_flow + 0.4 * flow
        flow_sig = self.ewma_flow  # Above 0 means buyers rushing, below 0 means sellers flooding.

        # Read the book depth on each side.
        bq = sum(float(q) for _, q in bids[:5]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:5]) if asks else 0.0
        book_imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Volatility, in ticks.
        vol_ticks = 1.0
        if len(tps) >= 5:
            p = np.array([self._num(x) or mid for x in tps[-self.vol_window:]], dtype=float)
            d = np.diff(p)
            if len(d) > 1:
                vol_ticks = max(1.0, float(np.std(d)) / t)

        self.last_mid = mid
        inv = pos / float(self.max_pos)

        orders = []

        # Pinned near the limit: take the street's price to get room back.
        if abs(inv) >= self.hard_limit and spread_ticks <= 3:
            q = min(self.max_qty, max(1, abs(pos) - int(0.8 * self.max_pos)))
            orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": int(q)})

        # Base quotes: improve a wide spread by a tick, otherwise join the touch.
        if spread_ticks >= 3:
            bid = bb + t
            ask = ba - t
        else:
            bid = bb
            ask = ba

        # Lean against the imbalance and stand in front of the rush.
        lean_bid = 0
        lean_ask = 0
        if flow_sig < -self.flow_threshold and inv < 0.7:
            # Sellers flooding: I stand on the bid.
            lean_bid = 1
        if flow_sig > self.flow_threshold and inv > -0.7:
            # Buyers rushing: I lean on the offer.
            lean_ask = 1
        # A thin side of the book also gets support from me.
        if book_imb < -0.5 and inv < 0.5:
            lean_bid = max(lean_bid, 1)
        if book_imb > 0.5 and inv > -0.5:
            lean_ask = max(lean_ask, 1)
        if spread_ticks >= 2:
            bid += lean_bid * t
            ask -= lean_ask * t

        # Inventory skew: if I'm long, shade both quotes down, and up if short.
        skew = int(round(self.inv_skew_ticks * inv))
        bid -= skew * t
        ask -= skew * t

        # Stay passive and keep at least one tick between my quotes.
        bid = min(bid, ba - t)
        ask = max(ask, bb + t)
        if ask - bid < t - 1e-9:
            c = 0.5 * (bid + ask)
            bid = c - 0.5 * t
            ask = c + 0.5 * t
            bid = math.floor(bid / t + 1e-9) * t
            ask = math.ceil(ask / t - 1e-9) * t
            if ask <= bid:
                ask = bid + t
        bid = self._rp(bid)
        ask = self._rp(ask)

        # Capacity on each side.
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # Ladder depth. The side absorbing the rush gets more levels, and the
        # rungs spread further apart when the tape is volatile.
        slots = self.max_orders - len(orders)
        base_levels = max(1, slots // 2)
        nb = base_levels
        ns = base_levels
        if lean_bid and not lean_ask:
            nb = min(slots - 1, base_levels + 1)
            ns = slots - nb
        elif lean_ask and not lean_bid:
            ns = min(slots - 1, base_levels + 1)
            nb = slots - ns
        # Reduce the side that would add to a heavy position.
        if inv > 0.6:
            nb = max(1, nb - 1)
        if inv < -0.6:
            ns = max(1, ns - 1)
        nb = max(0, min(nb, slots))
        ns = max(0, min(ns, slots - nb))

        step_ticks = max(1, int(round(min(4.0, 0.5 * vol_ticks))))

        def ladder(side, top, n, cap, size_mult):
            out = []
            remaining = cap
            for i in range(n):
                if remaining <= 0:
                    break
                px = top - i * step_ticks * t if side == "buy" else top + i * step_ticks * t
                if px <= 0:
                    break
                # Full size at the touch, tapering deeper, scaled by lean.
                sz = self.max_qty * size_mult * (1.0 if i == 0 else max(0.4, 1.0 - 0.15 * i))
                sz = int(max(1, min(self.max_qty, round(sz), remaining)))
                out.append({"side": side, "type": "limit", "price": self._rp(px), "qty": sz})
                remaining -= sz
            return out

        # Size multipliers: stand bigger where I'm leaning, smaller where inventory warns.
        bm = 1.0
        sm = 1.0
        if inv > 0:
            bm *= max(0.3, 1.0 - inv)
        else:
            sm *= max(0.3, 1.0 + inv)
        if lean_bid:
            bm = min(1.0, bm + 0.3)
        if lean_ask:
            sm = min(1.0, sm + 0.3)

        # Reserve capacity already used by any market unwind.
        if orders and orders[0]["side"] == "sell":
            sell_cap = max(0, sell_cap - orders[0]["qty"])
        elif orders and orders[0]["side"] == "buy":
            buy_cap = max(0, buy_cap - orders[0]["qty"])

        # Continuity: I keep a quote on both sides unless the limit forbids it.
        orders += ladder("buy", bid, max(1, nb) if buy_cap > 0 else 0, buy_cap, bm)
        orders += ladder("sell", ask, max(1, ns) if sell_cap > 0 else 0, sell_cap, sm)

        return orders[: self.max_orders]
