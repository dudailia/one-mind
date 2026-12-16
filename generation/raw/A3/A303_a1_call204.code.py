import math
import numpy as np


class Strategy:
    """
    Self-calibrating flow/price divergence market maker.

    The strategy compares how far price moves with how much signed volume
    traded. It estimates a running price-impact coefficient (lambda) and treats
    the "impact residual" (price change not explained by flow) as a signal.
    Positive residual means price moved more than flow justified (quote-driven
    move). Negative residual means flow was absorbed by hidden opposing
    interest.

    That residual, plus book-shape features (depth fragility, distance-weighted
    imbalance, microprice offset, and short and slow displacement), feeds an
    online recursive-least-squares forecaster of the H-step-ahead mid change.

    The forecast is never trusted blindly. A separate out-of-sample calibration
    tracks how well past predictions matched realised outcomes. It shrinks the
    signal toward zero (pure inventory-controlled market making) whenever the
    model is not predictive.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.dec = max(0, int(round(-math.log10(self.tick)))) + 1

        # forecaster
        self.H = 5
        self.d = 7
        self.w = np.zeros(self.d)
        self.P = np.eye(self.d) * 5.0
        self.forget = 0.997
        self.hist = []
        self.n_upd = 0

        # calibration of out-of-sample predictions
        self.c_xy = 0.0
        self.c_xx = 1e-6

        # running statistics
        self.prev_mid = None
        self.prev_trades = []
        self.s_ema = None
        self.vol_ema = None
        self.mid_fast = None
        self.mid_slow = None
        self.cov_mf = 0.0
        self.var_f = 1e-6
        self.res_ema = 0.0
        self.res_var = 1e-6
        self.flow_ema = 0.0
        self.flow_var = 1e-6
        self.shock = 0.0

    # ------------------------------------------------------------------ utils
    def _fin(self, v):
        try:
            v = float(v)
        except Exception:
            return None
        return v if math.isfinite(v) else None

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, self.dec)

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.dec)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.dec)

    @staticmethod
    def _count_new(prev, cur):
        n = len(cur)
        if not prev:
            return n
        lp = len(prev)
        for k in range(0, n + 1):
            m = n - k
            if m == 0:
                return n
            if m <= lp and cur[:m] == prev[lp - m:]:
                return k
        return n

    @staticmethod
    def _clip(v, lo, hi):
        return lo if v < lo else (hi if v > hi else v)

    # --------------------------------------------------------------- main api
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = self._fin(bids[0][0]) if bids else self._fin(obs.get("best_bid"))
        ba = self._fin(asks[0][0]) if asks else self._fin(obs.get("best_ask"))
        if bb is None or ba is None or ba <= bb:
            return []

        mid = 0.5 * (bb + ba)
        s = ba - bb
        pos = int(obs.get("position", 0) or 0)

        # ---------------------------------------------------- running stats
        if self.s_ema is None:
            self.s_ema = max(s, tick)
            self.vol_ema = tick
            self.mid_fast = mid
            self.mid_slow = mid
        self.s_ema += 0.05 * (max(s, tick) - self.s_ema)
        s_ref = max(self.s_ema, tick)

        dm = 0.0 if self.prev_mid is None else mid - self.prev_mid
        self.prev_mid = mid
        self.vol_ema += 0.05 * (abs(dm) - self.vol_ema)
        vol = max(self.vol_ema, 0.25 * tick)
        self.shock = max(0.0, self.shock * 0.85)
        if abs(dm) > 4.0 * vol + tick:
            self.shock = 1.0

        # new trades and signed flow
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        m = min(len(tp), len(tv))
        cur = list(zip(list(tp)[-m:], list(tv)[-m:])) if m > 0 else []
        k_new = self._count_new(self.prev_trades, cur)
        self.prev_trades = cur
        flow = 0.0
        for i in range(len(cur) - k_new, len(cur)):
            v = self._fin(cur[i][1])
            if v is not None:
                flow += v

        # impact coefficient and impact residual
        a = 0.03
        self.cov_mf += a * (dm * flow - self.cov_mf)
        self.var_f += a * (flow * flow - self.var_f)
        lam = self.cov_mf / (self.var_f + 1e-9)
        lam = max(lam, 0.0)
        res = dm - lam * flow
        self.res_ema += 0.2 * (res - self.res_ema)
        self.res_var += 0.03 * (res * res - self.res_var)
        self.flow_ema += 0.2 * (flow - self.flow_ema)
        self.flow_var += 0.03 * (flow * flow - self.flow_var)

        self.mid_fast += 0.3 * (mid - self.mid_fast)
        self.mid_slow += 0.02 * (mid - self.mid_slow)

        # ---------------------------------------------------------- features
        bq1 = self._fin(bids[0][1]) if bids else 0.0
        aq1 = self._fin(asks[0][1]) if asks else 0.0
        bq1 = bq1 or 0.0
        aq1 = aq1 or 0.0
        if bq1 + aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid
        f1 = (micro - mid) / s_ref

        B = 0.0
        A = 0.0
        btot = 0.0
        atot = 0.0
        for lvl in bids[:5]:
            p = self._fin(lvl[0])
            q = self._fin(lvl[1])
            if p is None or q is None:
                continue
            B += q * math.exp(-(mid - p) / (2.0 * s_ref))
            btot += q
        for lvl in asks[:5]:
            p = self._fin(lvl[0])
            q = self._fin(lvl[1])
            if p is None or q is None:
                continue
            A += q * math.exp(-(p - mid) / (2.0 * s_ref))
            atot += q
        f2 = (B - A) / (B + A) if (B + A) > 0 else 0.0
        # fragility asymmetry: share of depth sitting at touch
        bfrac = bq1 / btot if btot > 0 else 0.5
        afrac = aq1 / atot if atot > 0 else 0.5
        f3 = bfrac - afrac
        f4 = self.res_ema / (math.sqrt(self.res_var) + 1e-9)
        f5 = self.flow_ema / (math.sqrt(self.flow_var) + 1e-9)
        f6 = (mid - self.mid_slow) / (5.0 * vol + 1e-9)
        f7 = (mid - self.mid_fast) / s_ref

        x = np.array([f1, f2, f3, f4, f5, f6, f7], dtype=float)
        x = np.clip(x, -3.0, 3.0)

        # ---------------------------------------------- online learning step
        self.hist.append((x, mid))
        if len(self.hist) > self.H:
            x0, m0 = self.hist.pop(0)
            y = self._clip((mid - m0) / s_ref, -5.0, 5.0)
            p0 = float(self.w @ x0)
            ac = 0.01
            self.c_xy += ac * (p0 * y - self.c_xy)
            self.c_xx += ac * (p0 * p0 - self.c_xx)
            Px = self.P @ x0
            denom = self.forget + float(x0 @ Px)
            if denom > 1e-9:
                kg = Px / denom
                self.w = self.w + kg * (y - p0)
                self.P = (self.P - np.outer(kg, Px)) / self.forget
                tr = float(np.trace(self.P))
                if not math.isfinite(tr) or tr > 1e4:
                    self.P = np.eye(self.d) * 5.0
                self.w = np.clip(self.w, -5.0, 5.0)
                if not np.all(np.isfinite(self.w)):
                    self.w = np.zeros(self.d)
            self.n_upd += 1

        pred = float(self.w @ x)
        beta = self._clip(self.c_xy / (self.c_xx + 1e-9), 0.0, 1.2)
        warm = min(1.0, self.n_upd / 150.0)
        signal = self._clip(beta * warm * pred, -3.0, 3.0)
        sig_px = signal * s_ref

        # -------------------------------------------------- reservation price
        q = pos / float(self.max_pos)
        inv_k = 1.2 + 0.8 * abs(q)
        reservation = mid + sig_px - q * inv_k * (s_ref + 2.0 * vol)

        half = max(0.45 * s_ref, 0.5 * tick) * (1.0 + 1.5 * self.shock)

        buy_room = max(0, self.max_pos - pos)
        sell_room = max(0, self.max_pos + pos)
        orders = []

        # ------------------------------------------------ aggressive taking
        take_th = 0.5 * s + max(0.5 * s_ref, tick)
        if reservation - ba > take_th and buy_room > 0 and q < 0.7:
            qty = int(min(self.max_qty, buy_room,
                          max(1, round(3 * (reservation - ba) / s_ref))))
            if qty > 0:
                orders.append({"side": "buy", "type": "market", "qty": qty})
                buy_room -= qty
        elif bb - reservation > take_th and sell_room > 0 and q > -0.7:
            qty = int(min(self.max_qty, sell_room,
                          max(1, round(3 * (bb - reservation) / s_ref))))
            if qty > 0:
                orders.append({"side": "sell", "type": "market", "qty": qty})
                sell_room -= qty

        # ------------------------------------------------- passive quoting
        bid_px = min(self._floor(reservation - half), self._rnd(ba - tick))
        ask_px = max(self._ceil(reservation + half), self._rnd(bb + tick))
        if ask_px <= bid_px:
            ask_px = self._rnd(bid_px + tick)

        base = self.max_qty
        bq_main = int(round(base * self._clip(0.7 - 0.6 * q, 0.0, 1.0)))
        aq_main = int(round(base * self._clip(0.7 + 0.6 * q, 0.0, 1.0)))
        step_out = max(tick, self._rnd(max(s_ref, 2 * vol)))

        layers = [(0.0, 1.0), (step_out, 0.6), (2.5 * step_out, 0.4)]
        for off, frac in layers:
            if len(orders) >= self.max_orders - 1:
                break
            qb = int(min(self.max_qty, buy_room, round(bq_main * frac)))
            if qb > 0 and bid_px - off > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rnd(bid_px - off), "qty": qb})
                buy_room -= qb
            qa = int(min(self.max_qty, sell_room, round(aq_main * frac)))
            if qa > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rnd(ask_px + off), "qty": qa})
                sell_room -= qa

        # ---------------------------------- emergency inventory relief
        if abs(q) > 0.9 and len(orders) < self.max_orders:
            qty = int(min(self.max_qty, max(1, abs(pos) - int(0.8 * self.max_pos))))
            if pos > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rnd(bb), "qty": qty})
            else:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rnd(ba), "qty": qty})

        return orders[: self.max_orders]
