# Strategy: Slow volume-weighted anchor reversion that holds a target inventory against the volatility-normalised gap between the mid and a long-horizon (~300-step) trade VWAP, the exchange's own reference price. It strengthens the target as price nears the 5% band edge, scales it down when spreads widen, and executes with a mix of touch-priced limits and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # long-horizon trade VWAP anchor (approximates exchange reference price)
        self.alpha_anchor = 1.0 - math.exp(-math.log(2.0) / 150.0)
        self.pv = 0.0
        self.v = 0.0
        self.mid_anchor = None

        # volatility of one-step mid returns (slow)
        self.alpha_vol = 1.0 / 200.0
        self.var1 = None
        self.prev_mid = None

        # spread regime
        self.spread_ema = None

        # tape tracking
        self.prev_prices = []
        self.prev_vols = []

        # smoothed signal
        self.sig = 0.0
        self.last_pos = None
        self.since_change = 0
        self.flip = 1

    def _new_trades(self, prices, vols):
        pp, pv = self.prev_prices, self.prev_vols
        n, m = len(prices), len(pp)
        if m == 0:
            return list(range(n))
        best = 0
        kmax = min(n, m)
        for k in range(kmax, 0, -1):
            if pp[m - k:] == prices[:k] and pv[m - k:] == vols[:k]:
                best = k
                break
        return list(range(best, n))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        prices = [float(p) for p in (obs.get("trade_prices") or [])]
        vols = [float(q) for q in (obs.get("trade_volumes") or [])]

        if mid <= 0 or not math.isfinite(mid):
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        spread = ba - bb if (ba > 0 and bb > 0 and ba > bb) else self.tick

        # --- update volatility ---
        if self.prev_mid is not None and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
            if self.var1 is None:
                self.var1 = max(r * r, 1e-8)
            else:
                self.var1 += self.alpha_vol * (r * r - self.var1)
        self.prev_mid = mid

        # --- spread regime ---
        if self.spread_ema is None:
            self.spread_ema = spread
        else:
            self.spread_ema += 0.02 * (spread - self.spread_ema)

        # --- update VWAP anchor with new prints ---
        idx = self._new_trades(prices, vols)
        decay_steps = 1.0 - self.alpha_anchor
        self.pv *= decay_steps
        self.v *= decay_steps
        for i in idx:
            q = abs(vols[i]) if i < len(vols) else 0.0
            if q > 0 and prices[i] > 0:
                self.pv += prices[i] * q
                self.v += q
        self.prev_prices = prices
        self.prev_vols = vols

        if self.mid_anchor is None:
            self.mid_anchor = mid
        else:
            self.mid_anchor += self.alpha_anchor * (mid - self.mid_anchor)

        if self.v > 1e-9:
            vw = self.pv / self.v
            w = min(1.0, self.v / 50.0)
            anchor = w * vw + (1.0 - w) * self.mid_anchor
        else:
            anchor = self.mid_anchor

        # --- signal: normalised gap from anchor over ~horizon ---
        var1 = self.var1 if self.var1 is not None else 1e-6
        horizon_sd = math.sqrt(max(var1, 1e-10) * 120.0)
        gap = math.log(mid / anchor) if anchor > 0 else 0.0
        z = gap / max(horizon_sd, 1e-5)
        z = max(-6.0, min(6.0, z))

        # band proximity booster: near 5% edge, reversion pressure rises
        band_frac = min(1.0, abs(gap) / 0.05)
        boost = 1.0 + 1.5 * band_frac * band_frac

        raw = -math.tanh(0.55 * z) * boost
        self.sig += 0.25 * (raw - self.sig)

        # scale down in wide-spread regime (costly to trade)
        sp_ratio = spread / max(self.spread_ema, self.tick)
        liq_scale = 1.0 / (1.0 + max(0.0, sp_ratio - 1.0))

        warm = min(1.0, obs.get("step", 0) / 60.0)
        target = self.sig * self.max_pos * liq_scale * (0.3 + 0.7 * warm)
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        # --- activity tracking ---
        if self.last_pos is None or pos != self.last_pos:
            self.since_change = 0
        else:
            self.since_change += 1
        self.last_pos = pos

        orders = []
        diff = target - pos

        def lim(side, price, qty):
            qty = int(min(qty, self.max_qty))
            if qty > 0 and len(orders) < self.max_orders:
                orders.append({"side": side, "type": "limit",
                               "price": round(round(price / self.tick) * self.tick, 2),
                               "qty": qty})

        def mkt(side, qty):
            qty = int(min(qty, self.max_qty))
            if qty > 0 and len(orders) < self.max_orders:
                orders.append({"side": side, "type": "market", "qty": qty})

        if abs(diff) >= 1:
            side = "buy" if diff > 0 else "sell"
            ad = abs(diff)
            # aggressive share grows with gap size and staleness
            urgency = min(1.0, ad / 25.0 + 0.2 * self.since_change)
            n_mkt = int(math.ceil(min(ad, self.max_qty) * urgency))
            n_mkt = max(1, n_mkt) if self.since_change >= 2 or ad >= 4 else n_mkt
            if n_mkt > 0:
                mkt(side, n_mkt)
            rest = ad - n_mkt
            if rest > 0:
                px = bb if side == "buy" else ba
                if px > 0:
                    lim(side, px, min(rest, self.max_qty))
        else:
            # at target: keep inventory cycling with small trades around target
            if self.since_change >= 2:
                side = "buy" if self.flip > 0 else "sell"
                if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                    mkt(side, 1)
                self.flip = -self.flip
            else:
                # passive one-lot quotes on both sides
                if bb > 0 and pos < self.max_pos:
                    lim("buy", bb, 1)
                if ba > 0 and pos > -self.max_pos:
                    lim("sell", ba, 1)

        return orders
