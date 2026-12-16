# Strategy: Trades toward a target position set by a smoothed, distance-weighted imbalance of all five depth levels on both sides of the book, with liquidity "center of mass" skew as a second depth feature and drawdown-based risk scaling.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.level_w = np.array([1.0, 0.75, 0.55, 0.35, 0.2])
        self.sig_ema = 0.0
        self.alpha = 0.35
        self.last_pos = 0
        self.idle = 0
        self.peak_eq = None
        self.risk_scale = 1.0
        self.gain = 1.6

    def _side_feats(self, levels, mid, is_bid):
        qty = np.zeros(5)
        dist = np.zeros(5)
        n = min(5, len(levels))
        for i in range(n):
            p, q = levels[i]
            qty[i] = max(float(q), 0.0)
            dist[i] = abs(float(p) - mid) / self.tick
        weighted = float(np.sum(qty * self.level_w))
        tot = float(np.sum(qty[:n])) if n > 0 else 0.0
        if tot > 0:
            com = float(np.sum(qty[:n] * dist[:n]) / tot)
        else:
            com = 0.0
        return weighted, com, tot

    def _signal(self, obs, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bw, bcom, btot = self._side_feats(bids, mid, True)
        aw, acom, atot = self._side_feats(asks, mid, False)
        imb = (bw - aw) / (bw + aw) if (bw + aw) > 0 else 0.0
        # liquidity concentrated close to mid on bid side (small bcom) supports price; same for asks
        if bcom + acom > 0:
            com_skew = (acom - bcom) / (acom + bcom)
        else:
            com_skew = 0.0
        # total-depth imbalance (all levels equal weight)
        tot_imb = (btot - atot) / (btot + atot) if (btot + atot) > 0 else 0.0
        raw = 0.6 * imb + 0.25 * tot_imb + 0.15 * com_skew
        return max(-1.0, min(1.0, raw))

    def _update_risk(self, obs, mid):
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        eq = cash + pos * mid
        if self.peak_eq is None:
            self.peak_eq = eq
        self.peak_eq = max(self.peak_eq, eq)
        dd = self.peak_eq - eq
        ref = max(1.0, mid * self.max_pos * 0.01)  # ~1% of max notional
        if dd > 3 * ref:
            self.risk_scale = max(0.3, self.risk_scale * 0.97)
        else:
            self.risk_scale = min(1.0, self.risk_scale + 0.01)

    def on_tick(self, obs: dict) -> list:
        try:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            if not bids or not asks:
                return []
            best_bid = float(obs.get("best_bid", bids[0][0]))
            best_ask = float(obs.get("best_ask", asks[0][0]))
            mid = obs.get("mid")
            if mid is None or not math.isfinite(float(mid)):
                mid = 0.5 * (best_bid + best_ask)
            mid = float(mid)
            if mid <= 0:
                return []
            pos = int(obs.get("position", 0))

            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            self._update_risk(obs, mid)
            raw = self._signal(obs, mid)
            self.sig_ema = (1 - self.alpha) * self.sig_ema + self.alpha * raw
            sig = 0.5 * self.sig_ema + 0.5 * raw

            target = int(round(max(-1.0, min(1.0, sig * self.gain)) * self.max_pos * self.risk_scale))
            target = max(-self.max_pos, min(self.max_pos, target))
            diff = target - pos
            orders = []
            spread = best_ask - best_bid

            def mkt(side, q):
                q = int(min(self.max_qty, max(0, q)))
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})

            def lim(side, price, q):
                q = int(min(self.max_qty, max(0, q)))
                if q > 0:
                    orders.append({"side": side, "type": "limit",
                                   "price": round(price, 2), "qty": q})

            if abs(diff) >= 4 or (abs(diff) >= 1 and self.idle >= 1):
                side = "buy" if diff > 0 else "sell"
                remaining = abs(diff)
                n = 0
                while remaining > 0 and n < 3:
                    q = min(self.max_qty, remaining)
                    mkt(side, q)
                    remaining -= q
                    n += 1
            elif abs(diff) >= 1:
                if diff > 0:
                    px = best_bid + self.tick if spread > 1.5 * self.tick else best_bid
                    lim("buy", px, abs(diff))
                else:
                    px = best_ask - self.tick if spread > 1.5 * self.tick else best_ask
                    lim("sell", px, abs(diff))
            else:
                # At target: avoid idling; nudge in direction of instantaneous depth signal
                if self.idle >= 1:
                    if raw > 0 and pos < self.max_pos:
                        mkt("buy", 2)
                    elif raw < 0 and pos > -self.max_pos:
                        mkt("sell", 2)
                    elif pos > 0:
                        mkt("sell", 2)
                    elif pos < 0:
                        mkt("buy", 2)
                    else:
                        mkt("buy" if np.random.rand() < 0.5 else "sell", 1)
                else:
                    # passive two-sided quoting skewed by the book signal
                    if pos < self.max_pos and raw >= 0:
                        lim("buy", best_bid, 3)
                    if pos > -self.max_pos and raw <= 0:
                        lim("sell", best_ask, 3)

            return orders[: self.max_orders]
        except Exception:
            return []
