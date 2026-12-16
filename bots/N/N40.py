import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))
        self.decimals = max(0, int(round(-math.log10(self.tick)))) + 2

        self.prev_mid = None
        self.var = None
        self.ema_fast = None
        self.ema_slow = None

        # Online recursive least squares predictor for the next mid change (in sigma units)
        self.n_feat = 6
        self.theta = np.array([0.6, 0.15, 0.15, 0.0, 0.0, 0.0])
        self.P = np.eye(self.n_feat) * 0.1
        self.lam = 0.995
        self.prev_x = None
        self.prev_sigma = None
        self.n_updates = 0

    # ------------------------------------------------------------------ helpers
    def _px(self, ticks):
        return round(ticks * self.tick, self.decimals)

    @staticmethod
    def _finite(v):
        try:
            return v is not None and math.isfinite(float(v))
        except Exception:
            return False

    def _reset_rls(self):
        self.theta = np.array([0.6, 0.15, 0.15, 0.0, 0.0, 0.0])
        self.P = np.eye(self.n_feat) * 0.1

    def _rls_update(self, x, y):
        Px = self.P.dot(x)
        denom = self.lam + float(x.dot(Px))
        if not math.isfinite(denom) or denom <= 1e-12:
            return
        k = Px / denom
        err = y - float(x.dot(self.theta))
        self.theta = self.theta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if (not math.isfinite(tr)) or tr > 50.0 or (not np.all(np.isfinite(self.theta))):
            self._reset_rls()
        self.theta = np.clip(self.theta, -3.0, 3.0)
        self.n_updates += 1

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._act(obs)
        except Exception:
            return []

    def _act(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        if not self._finite(best_bid) and bids:
            best_bid = bids[0][0]
        if not self._finite(best_ask) and asks:
            best_ask = asks[0][0]
        if not self._finite(mid):
            if self._finite(best_bid) and self._finite(best_ask):
                mid = 0.5 * (float(best_bid) + float(best_ask))
            else:
                return []
        mid = float(mid)
        if not self._finite(best_bid):
            best_bid = mid - tick
        if not self._finite(best_ask):
            best_ask = mid + tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        if best_ask <= best_bid:
            best_bid = mid - tick
            best_ask = mid + tick
        spread = max(tick, best_ask - best_bid)

        pos = obs.get("position", 0)
        pos = int(pos) if self._finite(pos) else 0

        # ---------------- volatility
        if self.prev_mid is None:
            d = 0.0
            self.var = (2.0 * tick) ** 2
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            d = mid - self.prev_mid
            self.var = 0.97 * self.var + 0.03 * d * d
            self.ema_fast += 0.2 * (mid - self.ema_fast)
            self.ema_slow += 0.03 * (mid - self.ema_slow)
        sigma = max(0.5 * tick, math.sqrt(max(self.var, 0.0)))

        # ---------------- features
        def lvl_qty(levels, i):
            try:
                return max(0.0, float(levels[i][1]))
            except Exception:
                return 0.0

        bq1 = lvl_qty(bids, 0)
        aq1 = lvl_qty(asks, 0)
        if bq1 + aq1 > 0:
            micro = (best_bid * aq1 + best_ask * bq1) / (bq1 + aq1)
        else:
            micro = mid

        w = (1.0, 0.5, 0.25)
        bqw = sum(w[i] * lvl_qty(bids, i) for i in range(min(3, len(bids))))
        aqw = sum(w[i] * lvl_qty(asks, i) for i in range(min(3, len(asks))))
        imb = (bqw - aqw) / (bqw + aqw) if (bqw + aqw) > 0 else 0.0

        tv = obs.get("trade_volumes") or []
        tv = list(tv)[-20:]
        flow = 0.0
        if tv:
            s = 0.0
            sa = 0.0
            n = len(tv)
            for i, v in enumerate(tv):
                try:
                    fv = float(v)
                except Exception:
                    continue
                if not math.isfinite(fv):
                    continue
                wt = 0.85 ** (n - 1 - i)
                s += wt * fv
                sa += wt * abs(fv)
            if sa > 0:
                flow = s / sa

        def clip(v, lo, hi):
            return lo if v < lo else hi if v > hi else v

        x = np.array([
            clip((micro - mid) / sigma, -5.0, 5.0),
            clip(imb, -1.0, 1.0),
            clip(flow, -1.0, 1.0),
            clip((self.ema_fast - self.ema_slow) / sigma, -5.0, 5.0),
            clip(d / sigma, -5.0, 5.0),
            1.0,
        ])

        # ---------------- learn from last step
        if self.prev_x is not None and self.prev_sigma:
            y = clip(d / self.prev_sigma, -5.0, 5.0)
            self._rls_update(self.prev_x, y)

        self.prev_x = x
        self.prev_sigma = sigma
        self.prev_mid = mid

        pred = clip(float(x.dot(self.theta)), -1.5, 1.5)
        fair = mid + pred * sigma

        # ---------------- inventory skew
        q = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        k_inv = max(2.0 * tick, 1.0 * spread + 1.5 * sigma)
        res = fair - q * k_inv

        half = max(tick, 0.35 * spread, 0.6 * sigma)

        bid_t = int(math.floor((res - half) / tick + 1e-9))
        ask_t = int(math.ceil((res + half) / tick - 1e-9))
        bb_t = int(round(best_bid / tick))
        ba_t = int(round(best_ask / tick))
        bid_t = min(bid_t, ba_t - 1)
        ask_t = max(ask_t, bb_t + 1)
        if ask_t <= bid_t:
            ask_t = bid_t + 1
        bid_t = max(bid_t, 1)
        ask_t = max(ask_t, 2)

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        orders = []

        # ---------------- opportunistic taking / inventory relief
        if buy_cap > 0 and fair - best_ask > 0.5 * spread + 0.5 * tick and q < 0.5:
            qty = min(5, buy_cap, self.max_qty)
            if qty > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._px(ba_t), "qty": int(qty)})
                buy_cap -= qty
        elif sell_cap > 0 and best_bid - fair > 0.5 * spread + 0.5 * tick and q > -0.5:
            qty = min(5, sell_cap, self.max_qty)
            if qty > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._px(bb_t), "qty": int(qty)})
                sell_cap -= qty

        if q > 0.85 and spread <= 4 * tick and fair <= best_bid + spread and sell_cap > 0 and not orders:
            qty = min(self.max_qty, pos - int(0.7 * self.max_pos), sell_cap)
            if qty > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._px(bb_t), "qty": int(qty)})
                sell_cap -= qty
        elif q < -0.85 and spread <= 4 * tick and fair >= best_ask - spread and buy_cap > 0 and not orders:
            qty = min(self.max_qty, -pos - int(0.7 * self.max_pos), buy_cap)
            if qty > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._px(ba_t), "qty": int(qty)})
                buy_cap -= qty

        # ---------------- passive layered quotes
        fb = clip(1.0 - 1.5 * max(q, 0.0), 0.0, 1.0)
        fs = clip(1.0 - 1.5 * max(-q, 0.0), 0.0, 1.0)
        spacing = max(1, int(round(max(tick, 0.75 * sigma) / tick)))
        level_w = (1.0, 0.8, 0.6, 0.5)

        slots = self.max_orders - len(orders)
        levels = min(4, max(0, slots // 2))
        for i in range(levels):
            if len(orders) >= self.max_orders:
                break
            if buy_cap > 0 and fb > 0:
                pt = bid_t - i * spacing
                qty = min(self.max_qty, buy_cap, int(round(self.max_qty * fb * level_w[i])))
                if qty > 0 and pt > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._px(pt), "qty": int(qty)})
                    buy_cap -= qty
            if len(orders) >= self.max_orders:
                break
            if sell_cap > 0 and fs > 0:
                pt = ask_t + i * spacing
                qty = min(self.max_qty, sell_cap, int(round(self.max_qty * fs * level_w[i])))
                if qty > 0 and pt > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._px(pt), "qty": int(qty)})
                    sell_cap -= qty

        return orders[: self.max_orders]
