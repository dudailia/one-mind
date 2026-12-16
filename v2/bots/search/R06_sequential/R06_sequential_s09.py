# Strategy: Slow time-series momentum that sets a target inventory from regression-slope trend strength on the mid over two long windows (120 and 300 steps), normalized by random-walk noise, and works toward it mostly with passive touch quotes plus small forced market trades to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hist_len = 320
        self.mids = []
        self.last_pos = None
        self.idle = 0
        self.target = 0
        self.toggle = 1
        self.windows = (120, 300)
        self.min_obs = 40

    def _trend_signal(self):
        n_all = len(self.mids)
        if n_all < self.min_obs:
            return 0.0
        arr = np.asarray(self.mids, dtype=float)
        sigs = []
        weights = []
        for w in self.windows:
            n = min(w, n_all)
            if n < self.min_obs:
                continue
            y = arr[-n:]
            x = np.arange(n, dtype=float)
            xm = x - x.mean()
            denom = float(np.dot(xm, xm))
            if denom <= 0:
                continue
            slope = float(np.dot(xm, y - y.mean())) / denom
            d = np.diff(y)
            sd = float(np.std(d)) if d.size > 1 else 0.0
            if not math.isfinite(sd) or sd <= 1e-9:
                continue
            fitted_move = slope * (n - 1)
            noise_move = sd * math.sqrt(n)
            s = fitted_move / noise_move
            if math.isfinite(s):
                sigs.append(s)
                weights.append(float(n) / w)
        if not sigs:
            return 0.0
        return float(np.dot(sigs, weights) / sum(weights))

    def _clamp(self, side, qty, pos_after):
        qty = int(min(self.max_qty, max(0, qty)))
        if side == "buy":
            qty = min(qty, self.max_pos - pos_after)
        else:
            qty = min(qty, self.max_pos + pos_after)
        return max(0, int(qty))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        tick = self.tick
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        if mid is None or not math.isfinite(float(mid)):
            return []
        mid = float(mid)

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is None or not math.isfinite(float(best_bid)):
            best_bid = bids[0][0] if bids else mid - tick
        if best_ask is None or not math.isfinite(float(best_ask)):
            best_ask = asks[0][0] if asks else mid + tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        if best_ask <= best_bid:
            best_bid = mid - tick
            best_ask = mid + tick

        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        # activity tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # target inventory with hysteresis
        sig = self._trend_signal()
        raw = self.max_pos * math.tanh(sig / 1.2)
        raw = 5 * round(raw / 5.0)
        if abs(raw - self.target) >= 10 or (raw == 0 and abs(self.target) <= 10):
            self.target = int(max(-self.max_pos, min(self.max_pos, raw)))
        target = self.target

        orders = []
        gap = target - pos
        pos_pending = pos  # conservative tracking for market orders

        # large gap: aggress
        if abs(gap) >= 25:
            side = "buy" if gap > 0 else "sell"
            q = self._clamp(side, min(abs(gap) // 2, self.max_qty), pos_pending)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
                pos_pending += q if side == "buy" else -q
                gap = target - pos_pending
        elif self.idle >= 2:
            # forced small trade to stay active
            if gap != 0:
                side = "buy" if gap > 0 else "sell"
                q = min(3, abs(gap))
            else:
                side = "buy" if self.toggle > 0 else "sell"
                self.toggle = -self.toggle
                q = 1
            q = self._clamp(side, q, pos_pending)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
                pos_pending += q if side == "buy" else -q
                gap = target - pos_pending

        spread_ticks = int(round((best_ask - best_bid) / tick))

        # passive quote toward target
        if gap != 0:
            side = "buy" if gap > 0 else "sell"
            q = self._clamp(side, max(2, min(abs(gap), self.max_qty)), pos_pending)
            if q > 0:
                if side == "buy":
                    px = best_bid + tick if spread_ticks > 2 else best_bid
                else:
                    px = best_ask - tick if spread_ticks > 2 else best_ask
                orders.append({"side": side, "type": "limit", "price": round(px, 2), "qty": q})

        # small two-sided liquidity quotes around target to keep inventory moving
        buy_q = self._clamp("buy", 2 if gap >= 0 else 1, pos)
        sell_q = self._clamp("sell", 2 if gap <= 0 else 1, pos)
        if gap <= 0 and buy_q > 0:
            orders.append({"side": "buy", "type": "limit",
                           "price": round(best_bid - tick, 2), "qty": buy_q})
        if gap >= 0 and sell_q > 0:
            orders.append({"side": "sell", "type": "limit",
                           "price": round(best_ask + tick, 2), "qty": sell_q})

        return orders[: self.max_orders]
