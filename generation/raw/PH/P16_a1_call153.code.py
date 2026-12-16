import math


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fair = None          # smoothed fair value
        self.var = None           # EWMA of squared mid changes
        self.last_mid = None
        self.halt = 0             # steps left in gap-risk mode

        self.fair_alpha = 0.05
        self.var_alpha = 0.02
        self.gap_mult = 4.0       # move, in sigmas, that counts as a gap
        self.stress_mult = 2.5    # deviation from fair that cuts size
        self.fade = 0.5           # fraction of deviation from fair we fade
        self.skew_per_share = 0.0004
        self.flow_coef = 0.0002
        self.base_qty = 5
        self.halt_len = 25

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _sigma(self):
        if self.var is None:
            return self.tick
        return max(math.sqrt(max(self.var, 0.0)), self.tick)

    def _decide(self, obs):
        mid = float(obs.get("mid", 0.0))
        if not math.isfinite(mid) or mid <= 0:
            return []

        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        best_bid = float(best_bid) if best_bid is not None else None
        best_ask = float(best_ask) if best_ask is not None else None

        tps = [float(x) for x in (obs.get("trade_prices") or []) if math.isfinite(float(x))]
        tvs = [float(x) for x in (obs.get("trade_volumes") or [])]
        last_trade = tps[-1] if tps else mid

        # Fair value: smoothed toward recent trades.
        if self.fair is None:
            self.fair = mid
        self.fair += self.fair_alpha * (last_trade - self.fair)

        # Volatility of mid changes and gap detection.
        gap = False
        if self.last_mid is not None:
            r = mid - self.last_mid
            sigma_prev = self._sigma()
            if abs(r) > max(self.gap_mult * sigma_prev, 5 * self.tick):
                gap = True
            if self.var is None:
                self.var = r * r
            else:
                self.var += self.var_alpha * (r * r - self.var)
        self.last_mid = mid

        if gap:
            self.halt = self.halt_len
        elif self.halt > 0:
            self.halt -= 1

        sigma = self._sigma()
        dev = mid - self.fair
        stressed = abs(dev) > self.stress_mult * sigma

        # Gap-risk mode: stop quoting, flatten inventory with market orders.
        if self.halt > 0:
            if pos == 0:
                return []
            q = min(abs(pos), self.max_qty)
            side = "sell" if pos > 0 else "buy"
            return [{"side": side, "type": "market", "qty": int(q)}]

        # Premium-seller logic: fade the move away from fair, skew against inventory,
        # and tilt away from recent net order flow.
        net_flow = sum(tvs[-10:]) if tvs else 0.0
        flow_tilt = max(-3 * self.tick, min(3 * self.tick, -self.flow_coef * net_flow))
        center = self.fair - self.fade * dev - self.skew_per_share * pos + flow_tilt

        half = max(2 * self.tick, 1.0 * sigma)
        if stressed:
            half *= 2.0

        bid = self._rnd(center - half)
        ask = self._rnd(center + half)

        # Avoid crossing the visible book (stay passive).
        if best_ask is not None and bid >= best_ask:
            bid = self._rnd(best_ask - self.tick)
        if best_bid is not None and ask <= best_bid:
            ask = self._rnd(best_bid + self.tick)
        if bid <= 0 or ask <= bid:
            return []

        # Size: shrink with inventory and stress, respect position capacity.
        scale = max(0.0, 1.0 - abs(pos) / float(self.max_pos))
        if stressed:
            scale *= 0.5
        qty = int(min(self.max_qty, round(self.base_qty * scale)))

        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        orders = []
        if qty > 0 and buy_cap > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit",
                           "price": float(bid), "qty": int(min(qty, buy_cap))})
        if qty > 0 and sell_cap > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit",
                           "price": float(ask), "qty": int(min(qty, sell_cap))})
        return orders
