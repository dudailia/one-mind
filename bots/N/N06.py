import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        p = params or {}
        self.tick = float(p.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(p.get("max_position", 100))
        self.max_qty = max(1, int(p.get("max_order_qty", 10)))
        self.max_orders = max(1, int(p.get("max_orders_per_tick", 10)))
        d = -math.log10(self.tick)
        self.dec = max(0, int(math.ceil(d - 1e-9)))

        # Online exponentially-weighted ridge regression (next mid change ~ features)
        self.nf = 5
        self.A = np.zeros((self.nf, self.nf))
        self.bvec = np.zeros(self.nf)
        self.eye = np.eye(self.nf)
        self.lam = 0.997
        self.ridge = 3.0
        self.beta = np.zeros(self.nf)
        self.nupd = 0
        self.warm = 40
        self.full = 300

        self.prev_x = None
        self.prev_mid = None
        self.var = self.tick ** 2
        self.ema_f = None
        self.ema_s = None

        self.prev_eq = None
        self.pnl_ema = 0.0

        self.depth_w = [1.0, 0.6, 0.4, 0.25, 0.15]

    # ---------- helpers ----------
    def _fl(self, px):
        return round(math.floor(px / self.tick + 1e-7) * self.tick, self.dec)

    def _ce(self, px):
        return round(math.ceil(px / self.tick - 1e-7) * self.tick, self.dec)

    @staticmethod
    def _ok(v):
        return v is not None and isinstance(v, (int, float)) and math.isfinite(v)

    def on_tick(self, obs: dict) -> list:
        try:
            out = self._tick(obs)
            return out if isinstance(out, list) else []
        except Exception:
            return []

    # ---------- main logic ----------
    def _tick(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not (self._ok(bb) and self._ok(ba)):
            return []
        bb = float(bb)
        ba = float(ba)
        if bb <= 0 or ba <= bb or not bids or not asks:
            return []

        mid = (bb + ba) / 2.0
        spread = ba - bb
        pos = int(obs.get("position", 0) or 0)
        cash = obs.get("cash", 0.0)
        cash = float(cash) if self._ok(cash) else 0.0

        # ----- volatility & regression update with realised move -----
        sigma = math.sqrt(self.var)
        if self.prev_mid is not None:
            y = mid - self.prev_mid
            lim = 8.0 * sigma + tick
            yc = max(-lim, min(lim, y))
            self.var = 0.97 * self.var + 0.03 * (yc * yc)
            if self.prev_x is not None:
                x = self.prev_x
                self.A = self.lam * self.A + np.outer(x, x)
                self.bvec = self.lam * self.bvec + x * yc
                self.nupd += 1
                if self.nupd >= 10:
                    try:
                        b = np.linalg.solve(self.A + self.ridge * self.eye, self.bvec)
                        if np.all(np.isfinite(b)):
                            self.beta = b
                    except Exception:
                        pass
        sigma = math.sqrt(self.var)
        self.prev_mid = mid

        # ----- EMAs for momentum -----
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += 0.3 * (mid - self.ema_f)
            self.ema_s += 0.05 * (mid - self.ema_s)

        # ----- adaptive widening based on recent PnL -----
        eq = cash + pos * mid
        if self.prev_eq is not None:
            dE = eq - self.prev_eq
            self.pnl_ema = 0.98 * self.pnl_ema + 0.02 * dE
        self.prev_eq = eq
        norm = self.max_qty * (sigma + tick)
        widen = 1.0 + min(1.0, max(0.0, -self.pnl_ema / norm)) if norm > 0 else 1.0

        # ----- features -----
        bq = 0.0
        aq = 0.0
        for i in range(min(5, len(bids))):
            bq += self.depth_w[i] * float(bids[i][1])
        for i in range(min(5, len(asks))):
            aq += self.depth_w[i] * float(asks[i][1])
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        b1q = float(bids[0][1])
        a1q = float(asks[0][1])
        if b1q + a1q > 0:
            micro = (bb * a1q + ba * b1q) / (b1q + a1q)
        else:
            micro = mid
        mdev = (micro - mid) / max(spread, tick)

        vols = obs.get("trade_volumes") or []
        vols = vols[-20:]
        flow = 0.0
        if vols:
            n = len(vols)
            num = 0.0
            den = 0.0
            for i, v in enumerate(vols):
                w = (i + 1.0) / n
                v = float(v)
                num += w * v
                den += w * abs(v)
            flow = num / den if den > 0 else 0.0

        mom = (self.ema_f - self.ema_s) / (sigma + tick)
        mom = max(-3.0, min(3.0, mom)) / 3.0

        x = np.array([1.0, imb, mdev, flow, mom])
        self.prev_x = x

        # ----- prediction -----
        pred = 0.0
        if self.nupd >= self.warm:
            pred = float(np.dot(self.beta, x))
            conf = min(1.0, self.nupd / float(self.full))
            pred *= conf
            cap = spread + 2.0 * sigma
            pred = max(-cap, min(cap, pred))
            if not math.isfinite(pred):
                pred = 0.0
        confident = self.nupd >= self.full

        # ----- reservation price with inventory skew -----
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew = 1.5 * inv * (spread / 2.0 + 2.0 * sigma + tick)
        res = mid + pred - skew

        improve = tick if spread > 2.5 * tick else 0.0
        half = max(spread / 2.0 - improve, tick / 2.0, 0.6 * sigma) * widen

        orders = []
        pend_buy = 0
        pend_sell = 0
        cap_buy = self.max_pos - pos
        cap_sell = self.max_pos + pos

        # ----- aggressive taking on strong, confident signal -----
        take_th = spread / 2.0 + max(tick, 0.5 * sigma)
        if confident and pred > take_th and cap_buy > 0:
            q = min(self.max_qty, cap_buy, max(1, int(self.max_qty * min(1.0, (pred - take_th) / (take_th + 1e-12) + 0.3))))
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                pend_buy += q
        elif confident and -pred > take_th and cap_sell > 0:
            q = min(self.max_qty, cap_sell, max(1, int(self.max_qty * min(1.0, (-pred - take_th) / (take_th + 1e-12) + 0.3))))
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                pend_sell += q

        # ----- emergency inventory reduction -----
        if not orders and abs(pos) >= 0.9 * self.max_pos:
            if pos > 0 and pred < -0.25 * spread:
                q = min(self.max_qty, pos)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                pend_sell += q
            elif pos < 0 and pred > 0.25 * spread:
                q = min(self.max_qty, -pos)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                pend_buy += q

        # ----- passive layered quotes -----
        bid0 = min(res - half, ba - tick)
        ask0 = max(res + half, bb + tick)
        bid_p = self._fl(bid0)
        ask_p = self._ce(ask0)
        if bid_p >= ask_p:
            if inv > 0:
                bid_p = round(ask_p - tick, self.dec)
            else:
                ask_p = round(bid_p + tick, self.dec)
        if bid_p >= ba:
            bid_p = round(ba - tick, self.dec)
        if ask_p <= bb:
            ask_p = round(bb + tick, self.dec)

        spacing = tick * max(1, int(round(max(sigma, spread) / (2.0 * tick))))
        buy_scale = max(0.0, min(1.0, 1.0 - inv))
        sell_scale = max(0.0, min(1.0, 1.0 + inv))
        base_buy = int(round(self.max_qty * buy_scale))
        base_sell = int(round(self.max_qty * sell_scale))
        if base_buy == 0 and buy_scale > 0.05:
            base_buy = 1
        if base_sell == 0 and sell_scale > 0.05:
            base_sell = 1

        slots = self.max_orders - len(orders)
        levels = max(0, min(4, slots // 2))
        for i in range(levels):
            if len(orders) >= self.max_orders:
                break
            rb = cap_buy - pend_buy
            if base_buy > 0 and rb > 0:
                q = min(base_buy, rb, self.max_qty)
                px = round(bid_p - i * spacing, self.dec)
                if q > 0 and px > 0:
                    orders.append({"side": "buy", "type": "limit", "price": float(px), "qty": int(q)})
                    pend_buy += q
            if len(orders) >= self.max_orders:
                break
            rs = cap_sell - pend_sell
            if base_sell > 0 and rs > 0:
                q = min(base_sell, rs, self.max_qty)
                px = round(ask_p + i * spacing, self.dec)
                if q > 0 and px > 0:
                    orders.append({"side": "sell", "type": "limit", "price": float(px), "qty": int(q)})
                    pend_sell += q

        return orders[: self.max_orders]
