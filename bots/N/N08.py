import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Online linear predictor of the next mid change in ticks.
        self.nf = 5  # bias, book imbalance, microprice dev, trade flow, last return
        self.theta = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.995

        self.prev_mid = None
        self.prev_x = None
        self.prev_pred = 0.0
        self.hit = 0.5            # EWMA directional hit rate of the predictor
        self.var = 1.0            # EWMA variance of mid changes, in ticks^2
        self.n = 0
        self.warmup = 60

    # ---------- helpers ----------
    def floor_tick(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 10)

    def ceil_tick(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 10)

    @staticmethod
    def finite(v):
        try:
            return v is not None and math.isfinite(float(v))
        except Exception:
            return False

    def features(self, obs, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bv = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        av = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bv - av) / (bv + av) if (bv + av) > 0 else 0.0

        micro_dev = 0.0
        if bids and asks:
            b0p, b0q = float(bids[0][0]), float(bids[0][1])
            a0p, a0q = float(asks[0][0]), float(asks[0][1])
            if b0q + a0q > 0:
                micro = (b0p * a0q + a0p * b0q) / (b0q + a0q)
                micro_dev = (micro - mid) / self.tick
        micro_dev = max(-5.0, min(5.0, micro_dev))

        vols = obs.get("trade_volumes") or []
        recent = [float(v) for v in vols[-15:]]
        tot = sum(abs(v) for v in recent)
        flow = sum(recent) / tot if tot > 0 else 0.0

        last_ret = 0.0
        if self.prev_mid is not None:
            last_ret = (mid - self.prev_mid) / self.tick
        last_ret = max(-5.0, min(5.0, last_ret))

        return np.array([1.0, imb, micro_dev, flow, last_ret])

    def learn(self, y):
        x = self.prev_x
        if x is None:
            return
        y = max(-10.0, min(10.0, y))
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        if denom <= 1e-12:
            return
        k = Px / denom
        err = y - float(x @ self.theta)
        self.theta = self.theta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if not math.isfinite(tr) or tr > 1e6 or not np.all(np.isfinite(self.theta)):
            self.P = np.eye(self.nf) * 10.0
            if not np.all(np.isfinite(self.theta)):
                self.theta = np.zeros(self.nf)

        if abs(self.prev_pred) > 0.05 and abs(y) > 1e-9:
            h = 1.0 if (self.prev_pred > 0) == (y > 0) else 0.0
            self.hit = 0.98 * self.hit + 0.02 * h

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self.run(obs)
        except Exception:
            return []

    def run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        if not (self.finite(bb) and self.finite(ba)) or float(ba) <= float(bb):
            return self.flatten_only(obs, pos)
        bb, ba = float(bb), float(ba)
        mid = float(mid) if self.finite(mid) else 0.5 * (bb + ba)
        spread = ba - bb
        spread_t = max(1.0, round(spread / tick))

        # Update learning and volatility with the realized move.
        if self.prev_mid is not None:
            y = (mid - self.prev_mid) / tick
            self.learn(y)
            self.var = 0.97 * self.var + 0.03 * min(y * y, 100.0)
        sigma = math.sqrt(max(self.var, 0.01))

        x = self.features(obs, mid)
        pred = float(x @ self.theta)
        if not math.isfinite(pred):
            pred = 0.0
        pred = max(-3.0, min(3.0, pred))

        self.n += 1
        trusted = self.n > self.warmup and self.hit > 0.52
        weight = 0.0
        if self.n > self.warmup:
            weight = max(0.0, min(1.0, (self.hit - 0.48) * 10.0))
        alpha_ticks = pred * weight

        self.prev_mid = mid
        self.prev_x = x
        self.prev_pred = pred

        orders = []
        inv = pos / float(self.max_pos)

        # Emergency inventory reduction near the limit.
        if abs(pos) >= int(0.9 * self.max_pos):
            q = min(self.max_qty, abs(pos) - int(0.7 * self.max_pos))
            if q > 0:
                orders.append({"side": "sell" if pos > 0 else "buy",
                               "type": "market", "qty": int(q)})
                pos += -q if pos > 0 else q
                inv = pos / float(self.max_pos)

        # Aggressive take when the predicted move clearly beats half the spread.
        cost = 0.5 * spread_t + 0.5
        if trusted and abs(alpha_ticks) > cost and len(orders) < self.max_orders:
            side = "buy" if alpha_ticks > 0 else "sell"
            room = (self.max_pos - pos) if side == "buy" else (self.max_pos + pos)
            q = min(self.max_qty // 2, max(0, room - int(0.3 * self.max_pos)))
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": int(q)})
                pos += q if side == "buy" else -q
                inv = pos / float(self.max_pos)

        # Passive quoting around a skewed reservation price.
        skew_ticks = inv * (2.0 + 1.5 * sigma)
        res = mid + (alpha_ticks - skew_ticks) * tick
        half = max(1.0, 0.5 * spread_t * 0.8, 0.7 * sigma) * tick
        if self.n <= self.warmup:
            half = max(half, 0.5 * spread)

        bid_px = self.floor_tick(res - half)
        ask_px = self.ceil_tick(res + half)
        bid_px = min(bid_px, self.floor_tick(ba - tick))
        ask_px = max(ask_px, self.ceil_tick(bb + tick))
        # Do not jump far ahead of the touch; at most one tick improvement.
        bid_px = min(bid_px, self.floor_tick(bb + tick))
        ask_px = max(ask_px, self.ceil_tick(ba - tick))
        if ask_px <= bid_px:
            ask_px = round(bid_px + tick, 10)

        buy_room = max(0, self.max_pos - pos)
        sell_room = max(0, self.max_pos + pos)

        base = self.max_qty
        buy_q1 = int(round(base * max(0.0, min(1.0, 1.0 - inv))))
        sell_q1 = int(round(base * max(0.0, min(1.0, 1.0 + inv))))
        buy_q1 = min(buy_q1, self.max_qty, buy_room)
        sell_q1 = min(sell_q1, self.max_qty, sell_room)

        slots = self.max_orders - len(orders)
        layers = [(0, 1.0), (2, 1.0), (4, 0.6)]
        for depth, frac in layers:
            if slots < 2:
                break
            bq = min(self.max_qty, int(round(buy_q1 * frac)), buy_room)
            sq = min(self.max_qty, int(round(sell_q1 * frac)), sell_room)
            bp = round(bid_px - depth * tick, 10)
            sp = round(ask_px + depth * tick, 10)
            if bq > 0 and bp > 0:
                orders.append({"side": "buy", "type": "limit", "price": bp, "qty": int(bq)})
                buy_room -= bq
                slots -= 1
            if sq > 0 and sp > 0:
                orders.append({"side": "sell", "type": "limit", "price": sp, "qty": int(sq)})
                sell_room -= sq
                slots -= 1

        return orders[: self.max_orders]

    def flatten_only(self, obs, pos):
        # One-sided or broken book: only reduce risk.
        if pos == 0:
            return []
        q = min(self.max_qty, abs(pos))
        side = "sell" if pos > 0 else "buy"
        book = obs.get("bids") if side == "sell" else obs.get("asks")
        if book:
            return [{"side": side, "type": "market", "qty": int(q)}]
        return []
