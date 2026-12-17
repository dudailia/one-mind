# Strategy: Trades a flow-absorption signal (aggressive signed trade flow that fails to move price is faded, flow that moves price more than expected is followed) blended with a deep-book-versus-top-of-book imbalance divergence, steering inventory toward a signal-driven target with one-sided passive quotes and escalating to market orders when stale.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.sig_ema = 0.0
        self.alpha = 0.25
        self.last_pos = None
        self.stale = 0
        self.vol_ema = None
        self.prev_mid = None

    # ---------- helpers ----------
    def _rp(self, p):
        t = self.tick
        return round(round(p / t) * t, 2)

    def _absorption(self, prices, vols):
        n = min(len(prices), len(vols))
        if n < 8:
            return 0.0
        p = np.asarray(prices[-n:], dtype=float)
        v = np.asarray(vols[-n:], dtype=float)
        absv = np.abs(v).sum()
        if absv <= 0:
            return 0.0
        flow = v.sum() / absv  # in [-1, 1]
        dp = np.diff(p)
        sd = dp.std() if dp.size > 1 else 0.0
        sd = max(sd, self.tick)
        move = (p[-1] - p[0]) / (sd * math.sqrt(max(n - 1, 1)))
        expected = math.tanh(move)
        # Flow not confirmed by price -> the other side is absorbing -> fade the flow.
        # Price moving more than flow suggests -> thin book / informed move -> follow price.
        return float(expected - flow)

    def _book_divergence(self, bids, asks):
        def qty(levels, a, b):
            s = 0.0
            for lv in levels[a:b]:
                try:
                    s += float(lv[1])
                except Exception:
                    pass
            return s

        if not bids or not asks:
            return 0.0
        tb, ta = qty(bids, 0, 1), qty(asks, 0, 1)
        db, da = qty(bids, 1, 5), qty(asks, 1, 5)
        top = (tb - ta) / (tb + ta) if (tb + ta) > 0 else 0.0
        deep = (db - da) / (db + da) if (db + da) > 0 else 0.0
        # Resting deep liquidity reveals patient interest; top-level pressure is
        # often transient and gets consumed, so lean against it.
        return float(deep - 0.5 * top)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        if mid is None or not np.isfinite(mid):
            if best_bid and best_ask:
                mid = 0.5 * (best_bid + best_ask)
            else:
                return []
        if best_bid is None or not np.isfinite(best_bid):
            best_bid = mid - self.tick
        if best_ask is None or not np.isfinite(best_ask):
            best_ask = mid + self.tick
        spread = best_ask - best_bid

        # staleness tracking
        if self.last_pos is None or pos != self.last_pos:
            self.stale = 0
        else:
            self.stale += 1
        self.last_pos = pos

        # volatility tracking (for sizing confidence)
        if self.prev_mid is not None:
            r = abs(mid - self.prev_mid)
            self.vol_ema = r if self.vol_ema is None else 0.95 * self.vol_ema + 0.05 * r
        self.prev_mid = mid

        a_sig = self._absorption(obs.get("trade_prices") or [], obs.get("trade_volumes") or [])
        b_sig = self._book_divergence(bids, asks)
        raw = 0.6 * a_sig + 0.4 * b_sig
        self.sig_ema = (1 - self.alpha) * self.sig_ema + self.alpha * raw

        target = int(round(max(-1.0, min(1.0, 1.4 * self.sig_ema)) * self.max_pos))
        diff = target - pos

        orders = []
        if diff == 0:
            if self.stale >= 2:
                # Keep active: probe in the direction of the fresh (unsmoothed) signal.
                q = 3
                side = "buy" if raw >= 0 else "sell"
                if side == "buy" and pos + q > self.max_pos:
                    side = "sell"
                if side == "sell" and pos - q < -self.max_pos:
                    side = "buy"
                orders.append({"side": side, "type": "market", "qty": q})
            return orders

        side = "buy" if diff > 0 else "sell"
        need = abs(diff)
        urgent = need > 40 or self.stale >= 2

        if urgent:
            q = min(self.max_qty, need)
            orders.append({"side": side, "type": "market", "qty": q})
            need -= q

        # One-sided passive ladder on the favored side only.
        improve = spread > 2.5 * self.tick
        levels = [0, 1, 2]
        for k in levels:
            if need <= 0 or len(orders) >= self.max_orders:
                break
            q = min(self.max_qty, need)
            if side == "buy":
                base = best_bid + (self.tick if (improve and k == 0) else 0.0)
                px = self._rp(min(base - k * self.tick, best_ask - self.tick))
            else:
                base = best_ask - (self.tick if (improve and k == 0) else 0.0)
                px = self._rp(max(base + k * self.tick, best_bid + self.tick))
            if px <= 0:
                break
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            need -= q

        return orders
