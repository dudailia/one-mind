# Strategy: Hidden-liquidity absorption trader that detects iceberg-style absorption (new prints at the prior touch that exceed the displayed size while that quote still holds), builds a decaying bid-vs-ask absorption imbalance, strips trend/return/flow exposure with online RLS, learns online how the residual predicts 10-step returns, and steers inventory toward the forecast with skewed passive quotes plus capped marketable orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = None
        self.prev_bid = None
        self.prev_ask = None
        self.prev_bid_qty = 0.0
        self.prev_ask_qty = 0.0

        self.mids = []
        self.ema_f = None
        self.ema_s = None
        self.sigma = None

        # absorption accumulators
        self.abs_s = 0.0
        self.abs_v = 1e-6
        self.flow_s = 0.0
        self.flow_v = 1e-6

        # residualisation RLS (features: const, trend, r8, flow)
        self.nf = 4
        self.beta = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 100.0
        self.lam = 0.998

        self.res_var = 1e-4
        self.rz_hist = []

        # predictive scalar regression with prior
        self.w0 = 0.3
        self.sxy = 0.0
        self.sxx = 0.0
        self.horizon = 10

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _new_trades(self, prev, cur):
        if prev is None:
            return []
        n = len(cur)
        m = len(prev)
        for k in range(0, m + 1):
            ov = m - k
            if ov > n:
                continue
            if cur[:ov] == prev[k:]:
                return cur[ov:]
        return cur

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        cur = [(round(float(p), 4), int(round(float(v)))) for p, v in zip(tp, tv)]

        if mid <= 0 or not math.isfinite(mid):
            return []

        # ---- price stats ----
        if self.mids:
            d = abs(mid - self.mids[-1])
            if self.sigma is None:
                self.sigma = max(d, self.tick)
            else:
                self.sigma = 0.97 * self.sigma + 0.03 * d
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        sig = max(self.sigma if self.sigma is not None else self.tick, 0.25 * self.tick)

        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += 0.1 * (mid - self.ema_f)
            self.ema_s += 0.02 * (mid - self.ema_s)

        # ---- absorption detection on new prints ----
        new = self._new_trades(self.prev_trades, cur)
        sell_at_bid = 0.0
        buy_at_ask = 0.0
        tot = 0.0
        signed = 0.0
        if self.prev_bid is not None:
            for p, v in new:
                tot += abs(v)
                signed += v
                if v < 0 and p >= self.prev_bid - 1e-9:
                    sell_at_bid += -v
                elif v > 0 and p <= self.prev_ask + 1e-9:
                    buy_at_ask += v
            bid_held = best_bid >= self.prev_bid - 1e-9
            ask_held = best_ask <= self.prev_ask + 1e-9
            hid_b = max(0.0, sell_at_bid - self.prev_bid_qty) if bid_held else 0.0
            hid_a = max(0.0, buy_at_ask - self.prev_ask_qty) if ask_held else 0.0
            absb = sell_at_bid if bid_held else 0.0
            absa = buy_at_ask if ask_held else 0.0
            raw_step = (hid_b - hid_a) + 0.35 * (absb - absa)
        else:
            raw_step = 0.0

        self.abs_s = 0.93 * self.abs_s + raw_step
        self.abs_v = 0.93 * self.abs_v + tot
        self.flow_s = 0.9 * self.flow_s + signed
        self.flow_v = 0.9 * self.flow_v + tot
        raw = self.abs_s / (self.abs_v + 1.0)
        flow = self.flow_s / (self.flow_v + 1.0)

        # ---- residualise against trend / returns / flow ----
        trend = (self.ema_f - self.ema_s) / (sig * 4.0)
        if len(self.mids) > 8:
            r8 = (mid - self.mids[-9]) / (sig * math.sqrt(8.0))
        else:
            r8 = 0.0
        x = np.array([1.0, max(-5, min(5, trend)), max(-5, min(5, r8)), flow])
        pred = float(self.beta @ x)
        resid = raw - pred
        Px = self.P @ x
        g = Px / (self.lam + float(x @ Px))
        self.beta = self.beta + g * resid
        self.P = (self.P - np.outer(g, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or np.trace(self.P) > 1e6:
            self.P = np.eye(self.nf) * 100.0
            self.beta = np.zeros(self.nf)

        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        rz = resid / math.sqrt(self.res_var + 1e-12)
        rz = max(-4.0, min(4.0, rz))
        self.rz_hist.append(rz)
        if len(self.rz_hist) > 50:
            self.rz_hist = self.rz_hist[-50:]

        # ---- online learning of predictive power ----
        H = self.horizon
        if len(self.rz_hist) > H and len(self.mids) > H:
            xo = self.rz_hist[-1 - H]
            y = (mid - self.mids[-1 - H]) / (sig * math.sqrt(H))
            y = max(-4.0, min(4.0, y))
            self.sxy = 0.995 * self.sxy + xo * y
            self.sxx = 0.995 * self.sxx + xo * xo
        w = (self.sxy + 25.0 * self.w0) / (self.sxx + 25.0)
        mult = max(-2.0, min(2.0, w / self.w0))

        # ---- target inventory ----
        step = int(obs.get("step", 0))
        if step < 30:
            target = 0.0
        else:
            target = self.max_pos * math.tanh(0.7 * rz * mult)
        target = int(round(target))

        # save book state for next step
        self.prev_trades = cur
        self.prev_bid = best_bid
        self.prev_ask = best_ask
        self.prev_bid_qty = float(bids[0][1]) if bids else 0.0
        self.prev_ask_qty = float(asks[0][1]) if asks else 0.0

        # ---- orders ----
        orders = []
        if not bids or not asks or best_ask <= best_bid:
            return orders
        delta = target - pos
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # marketable (price-capped) move toward target
        if abs(delta) >= 4:
            q = min(self.max_qty, abs(delta) // 2 + 1)
            if delta > 0 and room_buy > 0:
                q = min(q, room_buy)
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rt(best_ask), "qty": int(q)})
                room_buy -= q
            elif delta < 0 and room_sell > 0:
                q = min(q, room_sell)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rt(best_bid), "qty": int(q)})
                room_sell -= q

        # skewed passive quotes keep inventory moving
        skew = delta / 12.0
        bq = int(max(1, min(self.max_qty, round(4 + skew))))
        aq = int(max(1, min(self.max_qty, round(4 - skew))))
        spread = best_ask - best_bid
        if spread > 2.5 * self.tick:
            bpx = self._rt(best_bid + self.tick)
            apx = self._rt(best_ask - self.tick)
        else:
            bpx = self._rt(best_bid)
            apx = self._rt(best_ask)
        if apx <= bpx:
            bpx = self._rt(best_bid)
            apx = self._rt(best_ask)
        bq = min(bq, room_buy)
        aq = min(aq, room_sell)
        if bq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bpx, "qty": int(bq)})
        if aq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": apx, "qty": int(aq)})
        return orders
