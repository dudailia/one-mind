import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.dec = max(0, int(round(-math.log10(self.tick)))) + 1

        self.prev_mid = None
        self.var = None
        self.spread_ema = None
        self.last_dmid = 0.0

        # Online recursive least squares for short-horizon mid prediction.
        self.nf = 4
        self.w_prior = np.array([0.5, 0.15, 0.15, 0.0])
        self.w = self.w_prior.copy()
        self.P = np.eye(self.nf) * 1e4
        self.lam = 0.997
        self.prev_x = None
        self.n_updates = 0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, self.dec)

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.dec)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.dec)

    def _reset_model(self):
        self.w = self.w_prior.copy()
        self.P = np.eye(self.nf) * 1e4
        self.n_updates = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0) or 0)

        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)

        def ok(v):
            return v is not None and isinstance(v, (int, float)) and math.isfinite(v) and v > 0

        if not ok(bb) and bids:
            bb = float(bids[0][0])
        if not ok(ba) and asks:
            ba = float(asks[0][0])
        if not ok(mid):
            if ok(bb) and ok(ba):
                mid = 0.5 * (bb + ba)
            elif ok(bb):
                mid = bb
            elif ok(ba):
                mid = ba
            else:
                return []
        mid = float(mid)
        if not ok(bb):
            bb = mid - tick
        if not ok(ba):
            ba = mid + tick
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            ba = bb + tick
        spread = max(ba - bb, tick)

        # --- volatility and spread estimates ---
        if self.prev_mid is None:
            dmid = 0.0
        else:
            dmid = mid - self.prev_mid
        if self.var is None:
            self.var = (2.0 * tick) ** 2
        else:
            self.var = 0.97 * self.var + 0.03 * dmid * dmid
        sigma = max(math.sqrt(max(self.var, 0.0)), tick * 0.5)
        if self.spread_ema is None:
            self.spread_ema = spread
        else:
            self.spread_ema = 0.95 * self.spread_ema + 0.05 * spread

        # --- features ---
        bq0 = float(bids[0][1]) if bids else 0.0
        aq0 = float(asks[0][1]) if asks else 0.0
        if bq0 + aq0 > 0:
            micro = (bb * aq0 + ba * bq0) / (bq0 + aq0)
        else:
            micro = mid
        sb = 0.0
        sa = 0.0
        for i, lvl in enumerate(bids[:5]):
            sb += float(lvl[1]) / (1.0 + i)
        for i, lvl in enumerate(asks[:5]):
            sa += float(lvl[1]) / (1.0 + i)
        depth_imb = (sb - sa) / (sb + sa) if (sb + sa) > 0 else 0.0

        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if vols:
            recent = vols[-20:]
            n = len(recent)
            num = 0.0
            den = 0.0
            for j, v in enumerate(recent):
                wgt = 0.9 ** (n - 1 - j)
                num += wgt * float(v)
                den += wgt * abs(float(v))
            if den > 0:
                flow = num / den

        x = np.array([
            micro - mid,
            depth_imb * self.spread_ema,
            flow * sigma,
            self.last_dmid,
        ])

        # --- online model update (target: mid change since last step) ---
        if self.prev_x is not None and self.prev_mid is not None:
            y = max(-5.0 * sigma, min(5.0 * sigma, dmid))
            px = self.P @ self.prev_x
            denom = self.lam + float(self.prev_x @ px)
            if denom > 1e-12:
                k = px / denom
                err = y - float(self.w @ self.prev_x)
                self.w = self.w + k * err
                self.P = (self.P - np.outer(k, px)) / self.lam
                self.n_updates += 1
            if (not np.all(np.isfinite(self.w))) or (not np.all(np.isfinite(self.P))) \
                    or np.max(np.abs(self.P)) > 1e8:
                self._reset_model()

        trust = min(1.0, self.n_updates / 300.0)
        w_eff = trust * self.w + (1.0 - trust) * self.w_prior
        pred = float(w_eff @ x)
        cap = max(2.0 * sigma, spread)
        pred = max(-cap, min(cap, pred))
        fair = mid + pred

        self.prev_x = x
        self.prev_mid = mid
        self.last_dmid = dmid

        # --- reservation price with inventory skew ---
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew_unit = max(self.spread_ema, 2.0 * sigma, 2.0 * tick)
        r = fair - 1.2 * inv * skew_unit

        half = max(tick, 0.5 * self.spread_ema, 0.75 * sigma)

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        n_left = self.max_orders

        # --- inventory emergency reduction / strong-signal taking ---
        take_thr = max(tick, 0.6 * spread)
        if pos > 0.85 * self.max_pos and pred <= 0 and n_left > 0 and sell_cap > 0:
            q = min(self.max_qty, pos - int(0.6 * self.max_pos), sell_cap)
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_cap -= q
                n_left -= 1
        elif pos < -0.85 * self.max_pos and pred >= 0 and n_left > 0 and buy_cap > 0:
            q = min(self.max_qty, -pos - int(0.6 * self.max_pos), buy_cap)
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_cap -= q
                n_left -= 1
        elif self.n_updates > 300 and n_left > 0:
            if r - ba > take_thr and buy_cap > 0 and pos < 0.5 * self.max_pos:
                q = min(self.max_qty, buy_cap, 5)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_cap -= q
                n_left -= 1
            elif bb - r > take_thr and sell_cap > 0 and pos > -0.5 * self.max_pos:
                q = min(self.max_qty, sell_cap, 5)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_cap -= q
                n_left -= 1

        # --- passive quotes ---
        levels = max(0, min(3, n_left // 2))
        if levels == 0:
            return orders

        bid0 = self._floor(r - half)
        bid0 = min(bid0, self._round(ba - tick))
        ask0 = self._ceil(r + half)
        ask0 = max(ask0, self._round(bb + tick))
        if ask0 <= bid0:
            ask0 = self._round(bid0 + tick)

        step = max(tick, self._round(max(sigma, 0.5 * self.spread_ema)))

        buy_scale = 1.0 - max(0.0, inv) * 0.8
        sell_scale = 1.0 + min(0.0, inv) * 0.8
        buy_total = int(min(buy_cap, levels * self.max_qty) * max(0.0, buy_scale))
        sell_total = int(min(sell_cap, levels * self.max_qty) * max(0.0, sell_scale))

        for i in range(levels):
            if buy_total <= 0:
                break
            p = self._round(bid0 - i * step)
            if p <= 0:
                break
            q = min(self.max_qty, buy_total)
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": float(p), "qty": int(q)})
                buy_total -= q

        for i in range(levels):
            if sell_total <= 0:
                break
            p = self._round(ask0 + i * step)
            if p <= 0:
                break
            q = min(self.max_qty, sell_total)
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": float(p), "qty": int(q)})
                sell_total -= q

        return orders[: self.max_orders]
