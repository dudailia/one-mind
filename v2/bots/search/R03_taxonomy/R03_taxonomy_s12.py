# Strategy: Three-timescale voting (fast flow/price deviation, medium EMA crossover, slow trend) sets a volatility-normalized target position, reached with aggressive orders, while skewed passive quotes and an idle guard keep the book position changing constantly.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Three very different lookbacks
        self.n_fast = 8
        self.n_med = 60
        self.n_slow = 400
        self.a_fast = 2.0 / (self.n_fast + 1)
        self.a_med = 2.0 / (self.n_med + 1)
        self.a_slow = 2.0 / (self.n_slow + 1)

        self.ema_fast = None
        self.ema_med = None
        self.ema_slow = None
        self.var = None
        self.last_mid = None

        self.last_position = 0
        self.idle_steps = 0
        self.score_smooth = 0.0

    # ------------------------------------------------------------------
    def _num(self, x, default):
        try:
            v = float(x)
            if math.isnan(v) or math.isinf(v):
                return default
            return v
        except Exception:
            return default

    def _round_tick(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_stats(self, mid):
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_med = mid
            self.ema_slow = mid
            self.var = (mid * 0.0005) ** 2
            self.last_mid = mid
            return
        d = mid - self.last_mid
        self.last_mid = mid
        self.var = 0.97 * self.var + 0.03 * d * d
        self.ema_fast += self.a_fast * (mid - self.ema_fast)
        self.ema_med += self.a_med * (mid - self.ema_med)
        self.ema_slow += self.a_slow * (mid - self.ema_slow)

    def _votes(self, mid, obs, step):
        sigma = math.sqrt(max(self.var, 1e-12))
        sigma = max(sigma, self.tick * 0.5)

        # Fast vote: price deviation from fast EMA + recent signed trade flow
        dev = (mid - self.ema_fast) / (sigma * math.sqrt(self.n_fast))
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if len(vols) > 0:
            v = np.asarray(vols[-20:], dtype=float)
            tot = float(np.sum(np.abs(v)))
            if tot > 0:
                flow = float(np.sum(v)) / tot
        # book imbalance at top levels
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        v_fast = 0.4 * math.tanh(dev) + 0.35 * flow + 0.25 * imb

        # Medium vote: fast vs medium EMA crossover
        x_med = (self.ema_fast - self.ema_med) / (sigma * math.sqrt(self.n_med) * 0.5)
        v_med = math.tanh(x_med)

        # Slow vote: medium vs slow EMA trend
        x_slow = (self.ema_med - self.ema_slow) / (sigma * math.sqrt(self.n_slow) * 0.35)
        v_slow = math.tanh(x_slow)

        # Warm-up weighting: longer horizons gain influence as data accumulates
        w_fast = 1.0
        w_med = min(1.0, step / float(self.n_med))
        w_slow = min(1.0, step / float(self.n_slow))
        return v_fast, v_med, v_slow, w_fast, w_med, w_slow

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = self._num(obs.get("mid"), None)
        best_bid = self._num(obs.get("best_bid"), None)
        best_ask = self._num(obs.get("best_ask"), None)
        position = int(obs.get("position", 0))

        if mid is None or mid <= 0:
            if best_bid is not None and best_ask is not None:
                mid = 0.5 * (best_bid + best_ask)
            else:
                tp = obs.get("trade_prices") or []
                if tp:
                    mid = float(tp[-1])
                else:
                    return []
        if best_bid is None or best_bid <= 0:
            best_bid = mid - self.tick
        if best_ask is None or best_ask <= 0:
            best_ask = mid + self.tick
        if best_ask <= best_bid:
            best_ask = best_bid + self.tick

        # idle tracking
        if position != self.last_position:
            self.idle_steps = 0
        else:
            self.idle_steps += 1
        self.last_position = position

        self._update_stats(mid)
        vf, vm, vs, wf, wm, ws = self._votes(mid, obs, step)

        wsum = wf + wm + ws
        score = (wf * vf + wm * vm + ws * vs) / wsum
        # Agreement bonus / disagreement penalty (the "vote")
        signs = [np.sign(vf), np.sign(vm) if wm > 0.2 else 0, np.sign(vs) if ws > 0.2 else 0]
        nz = [s for s in signs if s != 0]
        if len(nz) == 3 and abs(sum(nz)) == 3:
            score *= 1.5
        elif len(nz) >= 2 and abs(sum(nz)) <= 1:
            score *= 0.6
        score = max(-1.0, min(1.0, score))
        self.score_smooth = 0.6 * self.score_smooth + 0.4 * score

        target = int(round(self.score_smooth * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        diff = target - position

        # Aggressive leg toward target
        if abs(diff) >= 3:
            qty_left = min(abs(diff), 2 * self.max_qty)
            side = "buy" if diff > 0 else "sell"
            while qty_left > 0 and len(orders) < 2:
                q = min(self.max_qty, qty_left)
                if abs(diff) >= 12:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                else:
                    px = best_ask if side == "buy" else best_bid
                    orders.append({"side": side, "type": "limit",
                                   "price": self._round_tick(px), "qty": int(q)})
                qty_left -= q
            position_after = position + (min(abs(diff), 2 * self.max_qty) * (1 if diff > 0 else -1))
        else:
            position_after = position

        # Idle guard: force a small trade if position has been flat for 2+ steps
        if self.idle_steps >= 2 and abs(diff) < 3:
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
            else:
                d = vf if abs(vf) > 1e-9 else (1.0 if step % 2 == 0 else -1.0)
                side = "buy" if d > 0 else "sell"
                if position >= self.max_pos:
                    side = "sell"
                elif position <= -self.max_pos:
                    side = "buy"
            q = max(1, min(3, abs(diff) if diff != 0 else 2))
            orders.append({"side": side, "type": "market", "qty": int(q)})
            position_after += q if side == "buy" else -q

        # Passive quoting layer, skewed by the vote and inventory gap
        spread = best_ask - best_bid
        skew = self.score_smooth
        base = 3
        bid_q = int(max(1, min(self.max_qty, round(base * (1 + skew)))))
        ask_q = int(max(1, min(self.max_qty, round(base * (1 - skew)))))
        if spread > 2 * self.tick + 1e-9:
            bid_px = best_bid + self.tick
            ask_px = best_ask - self.tick
        else:
            bid_px = best_bid
            ask_px = best_ask
        if position_after + bid_q <= self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit",
                           "price": self._round_tick(bid_px), "qty": bid_q})
        if position_after - ask_q >= -self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit",
                           "price": self._round_tick(ask_px), "qty": ask_q})

        # Second, deeper quote on the side favored by the vote
        if len(orders) < self.max_orders:
            if skew > 0.15 and position_after + bid_q + 2 <= self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._round_tick(best_bid - self.tick), "qty": 2})
            elif skew < -0.15 and position_after - ask_q - 2 >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._round_tick(best_ask + self.tick), "qty": 2})

        return orders[: self.max_orders]
