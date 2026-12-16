# Strategy: Online recursive-least-squares forecaster that learns, with exponential forgetting, how lagged volatility-normalized returns at several horizons, tape-VWAP deviation, deep-book (levels 2-5) depth asymmetry and spread shocks predict the next mid return, then converts the standardized forecast into a tanh-scaled target inventory executed passively at the touch, with market orders only on strong high-conviction gaps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.n = 7
        self.lam = 0.995
        self.w = np.zeros(self.n)
        self.P = np.eye(self.n) * 5.0
        self.prev_x = None
        self.prev_mid = None
        self.rv = None
        self.rets = []
        self.spread_ewma = None
        self.pvar = 1e-4
        self.last_pos = 0
        self.still = 0
        self.warmup = 40
        self.flip = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _reset_rls(self):
        self.w = np.zeros(self.n)
        self.P = np.eye(self.n) * 5.0

    def _features(self, obs, mid):
        s = math.sqrt(self.rv) if self.rv else 1e-4
        s = max(s, 1e-6)
        r = self.rets
        f1 = r[-1] / s if r else 0.0
        f5 = sum(r[-5:]) / (s * math.sqrt(5)) if r else 0.0
        f20 = sum(r[-20:]) / (s * math.sqrt(20)) if r else 0.0

        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        dev = 0.0
        if prices and len(prices) == len(vols):
            tv = 0.0
            pv = 0.0
            for p, v in zip(prices, vols):
                a = abs(v)
                if a > 0 and p > 0:
                    tv += a
                    pv += a * p
            if tv > 0:
                vwap = pv / tv
                if vwap > 0:
                    dev = math.log(mid / vwap) / (s * math.sqrt(20))

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(q for _, q in bids[1:5])
        aq = sum(q for _, q in asks[1:5])
        deep = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        spread = float(obs.get("spread", 0.0) or 0.0)
        if self.spread_ewma is None:
            self.spread_ewma = max(spread, self.tick)
        sz = (spread - self.spread_ewma) / max(self.spread_ewma, self.tick)
        self.spread_ewma = 0.95 * self.spread_ewma + 0.05 * max(spread, self.tick)
        # interact spread shock with last return direction (wide spread after move)
        sz_dir = sz * (1.0 if f1 > 0 else (-1.0 if f1 < 0 else 0.0))

        x = np.array([f1, f5, f20, dev, deep, sz_dir, 1.0])
        x = np.clip(x, -4.0, 4.0)
        x[~np.isfinite(x)] = 0.0
        return x

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        mid = float(obs.get("mid", 0.0) or 0.0)
        if not (mid > 0 and math.isfinite(mid)):
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.prev_mid:
                mid = self.prev_mid
            else:
                return []
        if bb <= 0:
            bb = mid - self.tick
        if ba <= 0 or ba <= bb:
            ba = bb + self.tick
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", 0))

        # --- learning update ---
        if self.prev_mid and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
            if self.rv is None:
                self.rv = max(r * r, 1e-8)
            y = r / max(math.sqrt(self.rv), 1e-6)
            y = max(-5.0, min(5.0, y))
            self.rv = max(0.97 * self.rv + 0.03 * r * r, 1e-10)
            if self.prev_x is not None:
                x0 = self.prev_x
                Px = self.P @ x0
                den = self.lam + float(x0 @ Px)
                if den > 1e-9:
                    k = Px / den
                    err = y - float(self.w @ x0)
                    self.w = self.w + k * err
                    self.P = (self.P - np.outer(k, Px)) / self.lam
                if (not np.all(np.isfinite(self.w))) or np.trace(self.P) > 1e4:
                    self._reset_rls()
            self.rets.append(r)
            if len(self.rets) > 60:
                self.rets.pop(0)
        self.prev_mid = mid

        x = self._features(obs, mid)
        self.prev_x = x
        pred = float(self.w @ x)
        if not math.isfinite(pred):
            self._reset_rls()
            pred = 0.0
        self.pvar = 0.98 * self.pvar + 0.02 * pred * pred
        z = pred / math.sqrt(max(self.pvar, 1e-8))
        z = max(-4.0, min(4.0, z))

        if step < self.warmup:
            target = 0
        else:
            target = int(round(self.max_pos * math.tanh(0.6 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- idle tracking ---
        if pos == self.last_pos:
            self.still += 1
        else:
            self.still = 0
        self.last_pos = pos

        orders = []
        gap = target - pos
        spread_ticks = int(round((ba - bb) / self.tick))
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        if abs(gap) >= 25 and abs(z) > 1.3 and step >= self.warmup:
            side = "buy" if gap > 0 else "sell"
            rem = min(abs(gap), 2 * self.max_qty)
            while rem > 0 and len(orders) < 2:
                q = min(self.max_qty, rem)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                rem -= q
        else:
            improve = spread_ticks > 2
            if gap > 0:
                q = min(self.max_qty, gap, room_buy)
                px = bb + self.tick if improve else bb
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(px), "qty": int(q)})
                qs = min(2, room_sell)
                if qs > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(ba + self.tick), "qty": int(qs)})
            elif gap < 0:
                q = min(self.max_qty, -gap, room_sell)
                px = ba - self.tick if improve else ba
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(px), "qty": int(q)})
                qb = min(2, room_buy)
                if qb > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(bb - self.tick), "qty": int(qb)})
            else:
                qb = min(3, room_buy)
                qs = min(3, room_sell)
                if qb > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(bb), "qty": int(qb)})
                if qs > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(ba), "qty": int(qs)})

        # --- activity guarantee: nudge with a small market order if idle ---
        if self.still >= 2 and not any(o["type"] == "market" for o in orders):
            if gap != 0:
                d = 1 if gap > 0 else -1
            elif z > 0.05:
                d = 1
            elif z < -0.05:
                d = -1
            else:
                d = self.flip
                self.flip = -self.flip
            if d > 0 and pos >= self.max_pos:
                d = -1
            if d < 0 and pos <= -self.max_pos:
                d = 1
            q = max(1, min(3, abs(gap) if gap != 0 else 2))
            orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": int(q)})

        return orders[: self.max_orders]
