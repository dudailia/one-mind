import math
import numpy as np


class Strategy:
    """
    Short-horizon statistical mean reversion.
    Fade stretches from the recent average, size by the deviation,
    work orders passively, pay the spread only when the edge covers it,
    and cut when the move looks like information rather than noise.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Signal
        self.lookback = 60
        self.warmup = 25
        self.entry_z = 0.9
        self.exit_z = 0.2
        self.full_z = 2.6
        self.cross_z = 1.8
        self.flow_weight = 0.25

        # Risk
        self.soft_cap = int(0.8 * self.max_pos)
        self.stop_sigmas = 3.0
        self.max_hold = 150
        self.cooldown_len = 30

        # State
        self.mids = []
        self.target = 0
        self.cooldown = 0
        self.hold_steps = 0
        self.last_sign = 0
        self.base_equity = None
        self.entry_sd = None

    # ---------- helpers ----------

    def _round(self, price, side):
        n = price / self.tick
        n = math.floor(n + 1e-6) if side == "buy" else math.ceil(n - 1e-6)
        return round(max(n, 1) * self.tick, 2)

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": self._round(price, side), "qty": int(qty)}

    def _market(self, side, qty):
        return {"side": side, "type": "market", "qty": int(qty)}

    def _slices(self, qty, limit):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < limit:
            q = min(qty, self.max_qty)
            out.append(q)
            qty -= q
        return out

    def _stats(self):
        x = np.asarray(self.mids[-self.lookback:], dtype=float)
        n = len(x)
        w = np.exp(-np.arange(n)[::-1] / (self.lookback / 2.5))
        w /= w.sum()
        mean = float(np.dot(w, x))
        sd = math.sqrt(max(float(np.dot(w, (x - mean) ** 2)), 0.0))
        sd = max(sd, 1.5 * self.tick)

        # Net move over total path: near 0 is chop, near 1 is a trend.
        y = x[-30:]
        path = float(np.sum(np.abs(np.diff(y))))
        eff = abs(float(y[-1] - y[0])) / path if path > 0 else 0.0
        return mean, sd, eff

    def _flow(self, obs):
        v = np.asarray(list(obs.get("trade_volumes") or [])[-20:], dtype=float)
        if len(v) < 5:
            return 0.0
        total = float(np.sum(np.abs(v)))
        return float(np.sum(v)) / total if total > 0 else 0.0

    def _desired(self, z, eff, pos):
        a = abs(z)
        if a >= self.entry_z:
            frac = min(a / self.full_z, 1.0)
            # Trust the fade less when the tape is one-directional.
            trend_cut = 1.0 - min(max((eff - 0.45) / 0.45, 0.0), 0.8)
            size = int(round(self.soft_cap * frac * trend_cut))
            want = -size if z > 0 else size
            # While the stretch persists, hold inventory rather than churn it.
            if want * pos > 0 and abs(want) < abs(pos) and eff < 0.6:
                want = pos
            return want
        # Reverted to the mean, or through it: the trade is done.
        if a <= self.exit_z or z * pos > 0:
            return 0
        # Between the bands: keep what we have, add nothing.
        return pos

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if mid is None or bid is None or ask is None:
            return []
        mid, bid, ask = float(mid), float(bid), float(ask)
        if not (math.isfinite(mid) and math.isfinite(bid) and math.isfinite(ask)):
            return []
        if bid <= 0 or ask <= bid:
            return []

        pos = int(obs.get("position", 0))
        equity = float(obs.get("cash", 0.0)) + pos * mid
        spread = ask - bid

        self.mids.append(mid)
        if len(self.mids) > 4 * self.lookback:
            self.mids = self.mids[-2 * self.lookback:]

        if len(self.mids) < self.warmup:
            return []

        mean, sd, eff = self._stats()

        # Per-trade bookkeeping
        sign = (pos > 0) - (pos < 0)
        if sign == 0:
            self.hold_steps = 0
            self.base_equity = equity
            self.entry_sd = None
        elif sign != self.last_sign or self.entry_sd is None:
            self.hold_steps = 0
            self.base_equity = equity
            self.entry_sd = sd
        else:
            self.hold_steps += 1
        self.last_sign = sign

        # Risk exits: loss stop and time stop
        if sign != 0:
            risk_unit = max(self.entry_sd, spread, 2 * self.tick)
            loss_limit = self.stop_sigmas * risk_unit * 0.5 * self.max_pos
            stopped = equity - self.base_equity < -loss_limit
            stale = self.hold_steps > self.max_hold
            if stopped or stale:
                self.cooldown = self.cooldown_len

        if self.cooldown > 0:
            self.cooldown -= 1
            self.target = 0
            if pos == 0:
                return []
            side = "sell" if pos > 0 else "buy"
            return [self._market(side, q)
                    for q in self._slices(min(abs(pos), 3 * self.max_qty),
                                          self.max_orders)]

        # Signal: a stretch driven by one-sided flow is liquidity demand,
        # so aligned flow strengthens the fade.
        z = (mid - mean) / sd
        flow = self._flow(obs)
        if z * flow > 0:
            z_adj = z * (1.0 + self.flow_weight * abs(flow))
        else:
            z_adj = z

        self.target = self._desired(z_adj, eff, pos)
        self.target = max(-self.soft_cap, min(self.soft_cap, self.target))
        diff = self.target - pos

        # Flat with no signal: rest small orders out at the entry bands.
        if pos == 0 and diff == 0:
            q = min(self.max_qty, max(1, self.max_pos // 20))
            band = max(self.entry_z * sd, 0.5 * spread + self.tick)
            buy_px = min(mean - band, bid)
            sell_px = max(mean + band, ask)
            return [self._limit("buy", buy_px, q),
                    self._limit("sell", sell_px, q)]

        orders = []
        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            reducing = pos * diff < 0
            need = abs(diff)

            # Pay the spread only when expected reversion clearly covers it.
            edge = 0.5 * abs(mid - mean) - 0.5 * spread
            if (not reducing and abs(z_adj) >= self.cross_z
                    and edge > self.tick and eff < 0.75):
                q = min(need, self.max_qty)
                orders.append(self._market(side, q))
                need -= q
            elif reducing and z * pos > 0 and abs(z) > 0.8:
                # Overshot through the mean: take the profit now.
                q = min(need, 2 * self.max_qty)
                for s in self._slices(q, self.max_orders):
                    orders.append(self._market(side, s))
                need -= q

            # Work the rest passively, improving the touch when there is room.
            improve = self.tick if spread >= 2 * self.tick - 1e-9 else 0.0
            if side == "buy":
                top = min(bid + improve, ask - self.tick)
            else:
                top = max(ask - improve, bid + self.tick)

            step = max(self.tick, 0.25 * sd)
            room = min(4, self.max_orders - len(orders))
            for i, q in enumerate(self._slices(need, room)):
                # Exits stay at the touch; entries scale into the stretch.
                offset = 0.0 if reducing else i * step
                px = top - offset if side == "buy" else top + offset
                orders.append(self._limit(side, px, q))

        elif pos != 0:
            # Holding: leave a profit-taking order at the average.
            q = min(abs(pos), self.max_qty)
            if pos > 0:
                orders.append(self._limit("sell", max(mean, ask), q))
            else:
                orders.append(self._limit("buy", min(mean, bid), q))

        return orders[:self.max_orders]
