# Strategy: Decomposes each change in the bid-ask spread into bid-side vs ask-side aggression/retreat (weighting spread-tightening moves more heavily), smooths this signed spread-flow over a few hundred steps scaled by spread tightness, and trend-follows it by stepping the position toward a target in small increments with a small dither so it trades continuously.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bid = None
        self.prev_ask = None
        self.prev_spread = None

        self.spread_fast = None
        self.spread_slow = None

        self.sig = 0.0          # slow EMA of signed spread-flow
        self.sig_var = 1e-6     # EMA of sig^2 for normalisation
        self.n = 0

        self.a_fast = 1.0 / 20.0
        self.a_slow = 1.0 / 500.0
        self.a_sig = 1.0 / 400.0
        self.a_var = 1.0 / 800.0

        self.step_size = 3       # max shares moved per step toward target
        self.quant = 5           # target granularity (hysteresis)
        self.cur_target = 0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", 0))
        if bid is None or ask is None:
            return []
        bid = float(bid)
        ask = float(ask)
        if not (math.isfinite(bid) and math.isfinite(ask)) or ask <= 0 or bid <= 0:
            return []
        spread = max(ask - bid, self.tick)

        # --- spread regime tracking ---
        if self.spread_fast is None:
            self.spread_fast = spread
            self.spread_slow = spread
        else:
            self.spread_fast += self.a_fast * (spread - self.spread_fast)
            self.spread_slow += self.a_slow * (spread - self.spread_slow)

        # --- signed spread-change decomposition ---
        term = 0.0
        if self.prev_bid is not None:
            d_bid = bid - self.prev_bid
            d_ask = ask - self.prev_ask
            d_spr = spread - self.prev_spread
            norm = max(self.spread_slow, self.tick)
            # Tightening: who stepped in? (aggression, more informative)
            bid_aggr = max(d_bid, 0.0)
            ask_aggr = max(-d_ask, 0.0)
            # Widening: who pulled back? (retreat, less informative)
            bid_retreat = max(-d_bid, 0.0)
            ask_retreat = max(d_ask, 0.0)
            w_tight = 1.5 if d_spr < 0 else 1.0
            w_wide = 0.6 if d_spr > 0 else 1.0
            term = (w_tight * (bid_aggr - ask_aggr) +
                    w_wide * (ask_retreat - bid_retreat)) / norm
            # clip outliers (book gaps / resets)
            term = max(-5.0, min(5.0, term))

        self.prev_bid = bid
        self.prev_ask = ask
        self.prev_spread = spread
        self.n += 1

        self.sig += self.a_sig * (term - self.sig)
        self.sig_var += self.a_var * (self.sig * self.sig - self.sig_var)

        # --- target position ---
        target = 0
        if self.n > 60:
            z = self.sig / math.sqrt(max(self.sig_var, 1e-12))
            # tighter-than-usual spread -> more conviction in the flow
            tight = self.spread_slow / max(self.spread_fast, self.tick)
            conv = max(0.5, min(2.0, tight))
            raw = self.max_pos * math.tanh(0.7 * z * conv)
            q = int(round(raw / self.quant)) * self.quant
            # hysteresis: only move target if change is meaningful
            if abs(q - self.cur_target) >= self.quant:
                self.cur_target = q
            target = self.cur_target
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- small dither to keep trading continuously ---
        flip = (step // 2) % 2
        if target > 0:
            d = -flip
        elif target < 0:
            d = flip
        else:
            d = flip if (step // 4) % 2 == 0 else -flip
        eff = max(-self.max_pos, min(self.max_pos, target + d))

        delta = eff - pos
        if delta == 0:
            return []
        qty = min(abs(delta), self.step_size, self.max_qty)
        if qty <= 0:
            return []

        orders = []
        if delta > 0:
            asks = obs.get("asks") or []
            if asks:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._round(ask), "qty": int(qty)})
            else:
                orders.append({"side": "buy", "type": "market", "qty": int(qty)})
        else:
            bids = obs.get("bids") or []
            if bids:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._round(bid), "qty": int(qty)})
            else:
                orders.append({"side": "sell", "type": "market", "qty": int(qty)})
        return orders[: self.max_orders]
