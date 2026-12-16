# Strategy: Trades toward a target position set by smoothed EMA-trend, trade-flow and book-imbalance signals, so its core position turns over every 10-50 steps, while passive quotes around that target keep the position changing often.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Signal state
        self.ema_f = None
        self.ema_s = None
        self.last_mid = None
        self.var = None
        self.imb_ema = 0.0
        self.a_f = 2.0 / (10 + 1)
        self.a_s = 2.0 / (40 + 1)

        # Position / activity state
        self.target = 0
        self.last_pos = 0
        self.idle = 0
        self.hold_sign = 0
        self.hold_age = 0
        self.band = 5
        self.quant = 10

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is None or not math.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - self.tick
        if best_ask is None or not math.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + self.tick
        spread = best_ask - best_bid

        # ---- activity bookkeeping ----
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        sgn = (pos > 0) - (pos < 0)
        if sgn == 0 or sgn != self.hold_sign:
            self.hold_sign = sgn
            self.hold_age = 0
        else:
            self.hold_age += 1

        # ---- signal updates ----
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
            self.last_mid = mid
            self.var = (self.tick * 2.0) ** 2
        r = mid - self.last_mid
        self.last_mid = mid
        self.var = 0.95 * self.var + 0.05 * r * r
        self.ema_f += self.a_f * (mid - self.ema_f)
        self.ema_s += self.a_s * (mid - self.ema_s)
        sd = math.sqrt(max(self.var, 1e-12))
        trend_z = (self.ema_f - self.ema_s) / (sd * math.sqrt(15.0) + 1e-9)

        tv = obs.get("trade_volumes") or []
        tv = tv[-30:]
        if len(tv) > 0:
            arr = np.asarray(tv, dtype=float)
            flow = float(arr.sum() / (np.abs(arr).sum() + 1e-9))
        else:
            flow = 0.0

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bv = sum(float(q) for _, q in bids[:5])
        av = sum(float(q) for _, q in asks[:5])
        imb = (bv - av) / (bv + av) if (bv + av) > 0 else 0.0
        self.imb_ema += 0.1 * (imb - self.imb_ema)

        s = 0.55 * math.tanh(trend_z) + 0.25 * flow + 0.20 * self.imb_ema
        if step < 20:
            s *= step / 20.0

        # ---- target position with hysteresis and time stop ----
        raw = max(-1.0, min(1.0, 1.3 * s)) * self.max_pos
        q = int(round(raw / self.quant)) * self.quant
        q = max(-self.max_pos, min(self.max_pos, q))
        if abs(q - self.target) >= self.quant or (q == 0 and abs(s) < 0.05):
            self.target = q
        if self.hold_age > 50 and abs(s) < 0.5:
            self.target = int(self.target / 2 / self.quant) * self.quant

        target = self.target
        diff = target - pos
        orders = []
        mkt_side = None

        # ---- aggressive moves toward target ----
        if abs(diff) >= 15:
            qty = min(self.max_qty, abs(diff))
            mkt_side = "buy" if diff > 0 else "sell"
            orders.append({"side": mkt_side, "type": "market", "qty": int(qty)})
        elif self.idle >= 2:
            if diff != 0:
                qty = max(2, min(5, abs(diff)))
                mkt_side = "buy" if diff > 0 else "sell"
            else:
                qty = 2
                if s > 0:
                    mkt_side = "buy" if pos < self.max_pos else "sell"
                else:
                    mkt_side = "sell" if pos > -self.max_pos else "buy"
            orders.append({"side": mkt_side, "type": "market", "qty": int(qty)})

        # Expected position after the market order (approx.)
        exp_pos = pos
        if mkt_side == "buy":
            exp_pos = min(self.max_pos, pos + orders[-1]["qty"])
        elif mkt_side == "sell":
            exp_pos = max(-self.max_pos, pos - orders[-1]["qty"])

        # ---- passive quotes around the target ----
        improve = self.tick if spread >= 3 * self.tick - 1e-9 else 0.0
        bid_px = self._rp(best_bid + improve)
        ask_px = self._rp(best_ask - improve)
        if ask_px <= bid_px:
            bid_px = self._rp(best_bid)
            ask_px = self._rp(best_ask)

        buy_qty = target + self.band - exp_pos
        buy_qty = max(0, min(self.max_qty, buy_qty, self.max_pos - exp_pos))
        sell_qty = exp_pos - (target - self.band)
        sell_qty = max(0, min(self.max_qty, sell_qty, self.max_pos + exp_pos))

        if buy_qty > 0 and mkt_side != "sell" and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": int(buy_qty)})
        if sell_qty > 0 and mkt_side != "buy" and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(sell_qty)})

        return orders
