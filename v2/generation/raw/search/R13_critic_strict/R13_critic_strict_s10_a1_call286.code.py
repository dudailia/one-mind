# Strategy: Fades the dislocation between the mid price and the volume-weighted price of recent tape prints, scaled down when the spread is wide and residualized online by recursive least squares against book imbalance, signed flow, the 5-step return and the 240-step z-score, then steers to a volatility-aware target with passive limits and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.last_pos = 0
        self.idle = 0

        # EWMA of 1-step mid change variance
        self.var1 = None
        # spread EWMA
        self.spread_ema = None

        # RLS for residualizing the raw signal against common factors
        self.nf = 5  # [1, imb, flow, ret5, z240]
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 100.0
        self.lam = 0.995

        # residual scale
        self.res_var = 1.0
        self.sig_smooth = 0.0
        self.target = 0.0

    def _clip_qty(self, side, qty, pos):
        qty = int(min(qty, self.max_qty))
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        return max(qty, 0)

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", mid) or mid)
        best_ask = float(obs.get("best_ask", mid) or mid)
        spread = float(obs.get("spread", best_ask - best_bid) or 0.0)
        pos = int(obs.get("position", 0))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []

        if mid <= 0:
            return []

        # position-change bookkeeping
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # volatility
        if self.mids:
            d = mid - self.mids[-1]
            if self.var1 is None:
                self.var1 = max(d * d, self.tick * self.tick)
            else:
                self.var1 = 0.97 * self.var1 + 0.03 * d * d
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        sp = max(spread, self.tick)
        if self.spread_ema is None:
            self.spread_ema = sp
        else:
            self.spread_ema = 0.98 * self.spread_ema + 0.02 * sp

        sig1 = math.sqrt(self.var1) if self.var1 else self.tick
        sig1 = max(sig1, 0.5 * self.tick)

        # ---- common factors ----
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        n_tr = min(len(tp), len(tv))
        flow = 0.0
        if n_tr > 0:
            v = np.array(tv[-n_tr:], dtype=float)
            last = v[-10:]
            den = np.sum(np.abs(last))
            flow = float(np.sum(last) / den) if den > 0 else 0.0

        if len(self.mids) > 5:
            ret5 = (mid - self.mids[-6]) / (sig1 * math.sqrt(5.0))
        else:
            ret5 = 0.0
        ret5 = max(-5.0, min(5.0, ret5))

        if len(self.mids) >= 30:
            win = np.array(self.mids[-240:], dtype=float)
            sd = float(np.std(win))
            z240 = (mid - float(np.mean(win))) / sd if sd > 1e-9 else 0.0
        else:
            z240 = 0.0
        z240 = max(-5.0, min(5.0, z240))

        # ---- raw signal: mid vs volume-weighted tape price ----
        raw = 0.0
        if n_tr >= 5:
            p = np.array(tp[-n_tr:], dtype=float)[-30:]
            w = np.abs(np.array(tv[-n_tr:], dtype=float))[-30:]
            # recency weighting
            rec = np.linspace(0.5, 1.0, len(w))
            ww = w * rec
            if np.sum(ww) > 0:
                vwap = float(np.sum(p * ww) / np.sum(ww))
                scale = sig1 * math.sqrt(10.0)
                raw = (mid - vwap) / max(scale, self.tick)
        raw = max(-6.0, min(6.0, raw))

        # ---- RLS residualization ----
        x = np.array([1.0, imb, flow, ret5, z240])
        pred = float(self.w @ x)
        resid = raw - pred
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        if denom > 1e-12:
            k = Px / denom
            self.w = self.w + k * resid
            self.P = (self.P - np.outer(k, Px)) / self.lam
            # keep P bounded
            tr = float(np.trace(self.P))
            if tr > 1e4 or not np.isfinite(tr):
                self.P = np.eye(self.nf) * 100.0
        if not np.all(np.isfinite(self.w)):
            self.w = np.zeros(self.nf)
            self.P = np.eye(self.nf) * 100.0

        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        rz = resid / math.sqrt(max(self.res_var, 1e-6))
        rz = max(-4.0, min(4.0, rz))
        self.sig_smooth = 0.6 * self.sig_smooth + 0.4 * rz

        # spread conditioning: shrink exposure when liquidity is thin
        spread_ratio = sp / max(self.spread_ema, self.tick)
        liq = 1.0 / (1.0 + max(0.0, spread_ratio - 1.0))

        warm = len(self.mids) >= 30
        if warm:
            tgt = -math.tanh(self.sig_smooth / 1.5) * self.max_pos * 0.85 * liq
        else:
            tgt = 0.0
        self.target = 0.7 * self.target + 0.3 * tgt
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target))))

        gap = target - pos
        orders = []

        if abs(gap) >= 20:
            side = "buy" if gap > 0 else "sell"
            q = self._clip_qty(side, min(abs(gap) // 2, self.max_qty), pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
        elif abs(gap) >= 3:
            side = "buy" if gap > 0 else "sell"
            q = self._clip_qty(side, abs(gap), pos)
            if q > 0:
                if side == "buy":
                    px = best_bid + (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = min(px, best_ask - self.tick) if spread > self.tick else best_bid
                else:
                    px = best_ask - (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = max(px, best_bid + self.tick) if spread > self.tick else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": q})
            # nudge with a small market order if we've been stuck
            if self.idle >= 2:
                q2 = self._clip_qty(side, min(3, abs(gap)), pos)
                if q2 > 0:
                    orders.append({"side": side, "type": "market", "qty": q2})
        else:
            # near target: keep active with small tactical trades
            if self.idle >= 2:
                if gap != 0:
                    side = "buy" if gap > 0 else "sell"
                    qd = abs(gap)
                else:
                    side = "sell" if self.sig_smooth > 0 else "buy"
                    if pos >= self.max_pos:
                        side = "sell"
                    elif pos <= -self.max_pos:
                        side = "buy"
                    qd = 2
                q = self._clip_qty(side, qd, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
            else:
                # passive two-sided quotes around target to harvest spread
                qb = self._clip_qty("buy", 2, pos)
                qa = self._clip_qty("sell", 2, pos)
                if qb > 0 and best_bid > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(best_bid, 2), "qty": qb})
                if qa > 0 and best_ask > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(best_ask, 2), "qty": qa})

        return orders[: self.max_orders]
