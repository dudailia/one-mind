import math
import numpy as np


class Strategy:
    """
    Self-calibrating, flow-aware market maker for FLSH.

    1. Trade-tape diffing: each step's 50-trade window is aligned against the
       previous one to recover only the new prints. This gives true per-step
       signed flow rather than a smeared rolling sum.
    2. Online fair-value learner: recursive least squares with forgetting
       regresses the next mid change on microstructure features (L1
       micro-price tilt, depth-weighted book imbalance, decayed flow pressure,
       fresh net flow, last move). The forecast is trusted only in proportion
       to its measured out-of-sample skill.
    3. Own-fill markout feedback: our fills are inferred from position and
       cash changes, then scored H steps later. Each side's quote width
       widens when that side is being picked off and tightens when its fills
       are profitable.
    4. Reactive toxicity guard: under strongly one-sided flow, the side about
       to be run over is pulled back.
    5. Inventory-skewed, multi-layer quoting, plus opportunistic crossing
       only when the learned edge clearly beats the touch.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.dec = max(0, int(round(-math.log10(self.tick)))) if self.tick > 0 else 2

        self.prev_trades = None
        self.last_mid = None
        self.last_pos = 0
        self.last_cash = None

        # RLS state
        self.nf = 6
        self.P = np.eye(self.nf) * 10.0
        self.w = np.zeros(self.nf)
        self.forget = 0.995
        self.prev_x = None
        self.mse = 0.0
        self.vary = 1e-12
        self.n = 0

        # flow state
        self.fl = 0.0
        self.gl = 1e-9
        self.gscale = None

        # volatility
        self.vol = None

        # markouts
        self.pending = []
        self.mk_buy = 0.0
        self.mk_sell = 0.0
        self.H = 8

    # ------------------------------------------------------------------ utils
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, self.dec)

    def _new_trades(self, cur):
        prev = self.prev_trades
        if prev is None:
            return []
        n = len(cur)
        lp = len(prev)
        for s in range(0, n + 1):
            m = n - s
            if m == 0:
                return cur
            if m <= lp and cur[:m] == prev[lp - m:]:
                return cur[m:]
        return cur

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            try:
                self.last_pos = int(obs.get("position", self.last_pos))
                self.last_cash = float(obs.get("cash", 0.0))
                m = float(obs.get("mid", float("nan")))
                if math.isfinite(m):
                    self.last_mid = m
            except Exception:
                pass
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = float(obs.get("best_bid", float("nan")))
        ba = float(obs.get("best_ask", float("nan")))
        mid = float(obs.get("mid", float("nan")))
        if not math.isfinite(mid):
            if math.isfinite(bb) and math.isfinite(ba):
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        if not math.isfinite(bb):
            bb = mid - tick
        if not math.isfinite(ba):
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = max(ba - bb, tick)

        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        # ---------------------------------------------------- trade tape diff
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        m = min(len(tp), len(tv))
        cur = list(zip(tp[len(tp) - m:], tv[len(tv) - m:]))
        new = self._new_trades(cur)
        self.prev_trades = cur
        net = 0.0
        gross = 0.0
        for _, v in new:
            fv = float(v)
            net += fv
            gross += abs(fv)
        if self.gscale is None:
            self.gscale = max(gross, 1.0)
        else:
            self.gscale = 0.98 * self.gscale + 0.02 * gross
        gs = max(self.gscale, 1e-6)
        self.fl = 0.8 * self.fl + net
        self.gl = 0.8 * self.gl + gross
        pressure = self.fl / (self.gl + 1e-9)

        # ------------------------------------------------------- vol / move
        dm = (mid - self.last_mid) if self.last_mid is not None else 0.0
        if self.vol is None:
            self.vol = max(abs(dm), tick)
        else:
            self.vol = 0.97 * self.vol + 0.03 * abs(dm)
        v = max(self.vol, 0.5 * tick)

        # ------------------------------------------------------- RLS update
        if self.prev_x is not None:
            x = self.prev_x
            y = dm
            err = y - float(self.w @ x)
            self.mse = 0.99 * self.mse + 0.01 * err * err
            self.vary = 0.99 * self.vary + 0.01 * y * y
            self.n += 1
            Px = self.P @ x
            denom = self.forget + float(x @ Px)
            if denom > 1e-12:
                k = Px / denom
                self.w = self.w + k * err
                self.P = (self.P - np.outer(k, Px)) / self.forget
            if (not np.all(np.isfinite(self.w))) or (not np.all(np.isfinite(self.P))) \
                    or np.trace(self.P) > 1e6:
                self.P = np.eye(self.nf) * 10.0
                self.w = np.zeros(self.nf)

        # ---------------------------------------------------------- features
        try:
            bq1 = float(bids[0][1]) if bids else 0.0
            aq1 = float(asks[0][1]) if asks else 0.0
        except Exception:
            bq1 = aq1 = 0.0
        if bq1 + aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid
        imb1 = (micro - mid) / spread

        B = 0.0
        A = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                B += float(lvl[1]) / (1.0 + i)
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                A += float(lvl[1]) / (1.0 + i)
            except Exception:
                pass
        dimb = (B - A) / (B + A) if (B + A) > 0 else 0.0

        netn = max(-3.0, min(3.0, net / gs)) / 3.0
        dmn = max(-4.0, min(4.0, dm / v)) / 4.0
        x = np.array([0.2, imb1, dimb, pressure, netn, dmn], dtype=float)

        pred = float(self.w @ x)
        lim = max(spread, 3.0 * v)
        pred = max(-lim, min(lim, pred))
        if self.n > 30 and self.vary > 0:
            skill = 1.0 - self.mse / self.vary
        else:
            skill = 0.0
        conf = max(0.0, min(1.0, skill * 4.0)) * min(1.0, self.n / 200.0)
        fair = mid + conf * pred + (1.0 - conf) * 0.5 * (micro - mid)
        self.prev_x = x

        # ------------------------------------------------ fills & markouts
        if self.last_cash is not None:
            delta = pos - self.last_pos
            if delta != 0:
                dcash = cash - self.last_cash
                px = -dcash / delta
                ref = self.last_mid if self.last_mid is not None else mid
                if (not math.isfinite(px)) or abs(px - ref) > 10 * spread + 20 * v:
                    px = ref
                self.pending.append((step, 1 if delta > 0 else -1, px))
        if self.pending:
            keep = []
            for (s0, sg, px) in self.pending:
                if step - s0 >= self.H:
                    mo = sg * (mid - px) / tick
                    mo = max(-20.0, min(20.0, mo))
                    if sg > 0:
                        self.mk_buy = 0.9 * self.mk_buy + 0.1 * mo
                    else:
                        self.mk_sell = 0.9 * self.mk_sell + 0.1 * mo
                else:
                    keep.append((s0, sg, px))
            self.pending = keep[-200:]

        # ----------------------------------------------------------- quoting
        mp = max(self.max_pos, 1)
        inv = pos / mp
        risk_unit = max(spread, 3.0 * v)
        res = fair - inv * 1.2 * risk_unit

        hw = max(tick, 0.4 * spread, 1.5 * v)
        hw_b = max(tick, hw + max(-0.5, min(6.0, -self.mk_buy * 0.5)) * tick)
        hw_s = max(tick, hw + max(-0.5, min(6.0, -self.mk_sell * 0.5)) * tick)
        hw_b += max(0.0, -pressure - 0.5) * 4.0 * tick
        hw_s += max(0.0, pressure - 0.5) * 4.0 * tick

        bid1 = math.floor((res - hw_b) / tick + 1e-9) * tick
        bid1 = min(bid1, ba - tick)
        ask1 = math.ceil((res + hw_s) / tick - 1e-9) * tick
        ask1 = max(ask1, bb + tick)

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        orders = []

        # opportunistic crossing
        thr = max(tick, 0.3 * spread) + 0.5 * v
        edge_b = res - ba
        edge_s = bb - res
        if conf > 0.15 and edge_b > thr and buy_cap > 0:
            q = min(self.max_q, buy_cap,
                    max(1, int(self.max_q * min(1.0, edge_b / (3.0 * thr)))))
            orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": int(q)})
            buy_cap -= q
            ask1 = max(ask1, ba + tick)
        elif conf > 0.15 and edge_s > thr and sell_cap > 0:
            q = min(self.max_q, sell_cap,
                    max(1, int(self.max_q * min(1.0, edge_s / (3.0 * thr)))))
            orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": int(q)})
            sell_cap -= q
            bid1 = min(bid1, bb - tick)

        # inventory relief when near the limit and the forecast is not against us
        if pos > 0.85 * self.max_pos and fair <= mid + 0.25 * spread and sell_cap > 0:
            q = min(5, sell_cap, max(1, pos - int(0.7 * self.max_pos)))
            orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": int(q)})
            sell_cap -= q
            bid1 = min(bid1, bb - tick)
        elif pos < -0.85 * self.max_pos and fair >= mid - 0.25 * spread and buy_cap > 0:
            q = min(5, buy_cap, max(1, -pos - int(0.7 * self.max_pos)))
            orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": int(q)})
            buy_cap -= q
            ask1 = max(ask1, ba + tick)

        if ask1 <= bid1:
            ask1 = bid1 + tick

        # passive layers
        gap2 = max(2 * tick, spread)
        gap3 = max(5 * tick, 2.5 * spread)
        if buy_cap > 0:
            q1 = min(buy_cap, max(1, int(round(self.max_q * (1.0 - max(0.0, inv))))))
            layers = [(bid1, q1),
                      (bid1 - gap2, int(q1 * 0.7)),
                      (bid1 - gap3, int(q1 * 0.5))]
            for p, q in layers:
                q = min(q, buy_cap, self.max_q)
                if q >= 1 and p > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(p), "qty": int(q)})
                    buy_cap -= q
        if sell_cap > 0:
            q1 = min(sell_cap, max(1, int(round(self.max_q * (1.0 - max(0.0, -inv))))))
            layers = [(ask1, q1),
                      (ask1 + gap2, int(q1 * 0.7)),
                      (ask1 + gap3, int(q1 * 0.5))]
            for p, q in layers:
                q = min(q, sell_cap, self.max_q)
                if q >= 1 and p > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(p), "qty": int(q)})
                    sell_cap -= q

        # ----------------------------------------------------- bookkeeping
        self.last_mid = mid
        self.last_pos = pos
        self.last_cash = cash

        return orders[:self.max_orders]
