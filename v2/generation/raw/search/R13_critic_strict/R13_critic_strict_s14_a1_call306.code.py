# Strategy: Volatility-shock reaction trader that learns online (via RLS with controls for book imbalance, signed flow, 5-step return and 240-step z-score) whether price moves made during short-vs-long realized-volatility surges and spread-widening episodes continue or reverse over the next 10 steps, and trades only that learned interaction component toward a volatility-normalized target position.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_cap = 300
        self.sv = None
        self.lv = None
        self.spread_ema = None
        self.spread_var = None

        self.horizon = 10
        self.nx = 7  # f1, f2, imb, flow, r5n, z240, const
        self.theta = np.zeros(self.nx)
        self.theta[0] = -0.15  # prior: mild fade of vol-shock moves
        self.theta[1] = -0.10
        self.P = np.eye(self.nx) * 5.0
        self.lam = 0.998
        self.xbuf = []  # (step, x vector)

        self.sig_ema = 0.0
        self.sig_var = 1e-4
        self.last_pos = None
        self.idle = 0

    # ---------- helpers ----------
    def _clip(self, v, lo, hi):
        return lo if v < lo else (hi if v > hi else v)

    def _rls_update(self, x, y):
        Px = self.P.dot(x)
        denom = self.lam + float(x.dot(Px))
        if denom <= 1e-12:
            return
        k = Px / denom
        err = y - float(self.theta.dot(x))
        err = self._clip(err, -6.0, 6.0)
        self.theta = self.theta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        # keep P bounded
        tr = float(np.trace(self.P))
        if tr > 500.0 or not np.isfinite(tr):
            self.P = np.eye(self.nx) * 5.0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid", mid - self.tick))
        best_ask = float(obs.get("best_ask", mid + self.tick))
        spread = float(obs.get("spread", best_ask - best_bid))
        pos = int(obs.get("position", 0))
        tv = obs.get("trade_volumes") or []

        if mid <= 0 or not math.isfinite(mid):
            return []

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # returns / vol
        prev = self.mids[-1] if self.mids else mid
        r1 = math.log(mid / prev) if prev > 0 else 0.0
        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids.pop(0)

        r2 = r1 * r1
        if self.sv is None:
            base = (self.tick / mid) ** 2
            self.sv = base
            self.lv = base
        self.sv = 0.8 * self.sv + 0.2 * r2
        self.lv = 0.99 * self.lv + 0.01 * r2
        floor = (0.25 * self.tick / mid) ** 2
        lv = max(self.lv, floor)
        sv = max(self.sv, floor)
        ratio = math.sqrt(sv / lv)

        # spread state
        if self.spread_ema is None:
            self.spread_ema = spread
            self.spread_var = (self.tick) ** 2
        ds = spread - self.spread_ema
        self.spread_ema += 0.05 * ds
        self.spread_var = 0.95 * self.spread_var + 0.05 * ds * ds
        spread_z = ds / math.sqrt(max(self.spread_var, 1e-8))
        spread_z = self._clip(spread_z, -4.0, 4.0)

        n = len(self.mids)
        sd1 = math.sqrt(lv)
        if n > 5:
            r5 = math.log(mid / self.mids[-6])
        else:
            r5 = 0.0
        r5n = self._clip(r5 / (sd1 * math.sqrt(5.0)), -5.0, 5.0)

        # shock features
        f1 = r5n * self._clip(ratio - 1.0, -1.0, 3.0)
        f2 = r5n * max(0.0, spread_z)

        # controls
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        recent = tv[-20:] if tv else []
        sabs = sum(abs(float(v)) for v in recent)
        flow = (sum(float(v) for v in recent) / sabs) if sabs > 0 else 0.0
        if n >= 30:
            w = np.asarray(self.mids[-240:], dtype=float)
            sdw = float(w.std())
            z240 = (mid - float(w.mean())) / sdw if sdw > 1e-9 else 0.0
            z240 = self._clip(z240, -4.0, 4.0)
        else:
            z240 = 0.0

        x = np.array([f1, f2, imb, flow, r5n, z240, 1.0], dtype=float)

        # train on matured sample
        self.xbuf.append((step, x, mid))
        while self.xbuf and step - self.xbuf[0][0] >= self.horizon:
            s0, x0, m0 = self.xbuf.pop(0)
            if step - s0 == self.horizon and m0 > 0:
                y = math.log(mid / m0) / (sd1 * math.sqrt(self.horizon))
                y = self._clip(y, -5.0, 5.0)
                self._rls_update(x0, y)

        # signal: only the shock-interaction component
        th0 = self._clip(float(self.theta[0]), -2.0, 2.0)
        th1 = self._clip(float(self.theta[1]), -2.0, 2.0)
        raw = th0 * f1 + th1 * f2
        self.sig_ema = 0.6 * self.sig_ema + 0.4 * raw
        self.sig_var = 0.99 * self.sig_var + 0.01 * self.sig_ema * self.sig_ema
        sig_sd = math.sqrt(max(self.sig_var, 1e-6))
        score = self._clip(self.sig_ema / sig_sd, -3.0, 3.0)

        # vol scaling: smaller in very turbulent regimes
        vscale = 1.0 / max(1.0, ratio)
        target = int(round(self._clip(score * 35.0 * vscale, -self.max_pos, self.max_pos)))

        orders = []
        diff = target - pos
        tick = self.tick
        mq = self.max_qty

        def rp(p):
            return round(round(p / tick) * tick, 2)

        if abs(diff) >= 20 or (diff != 0 and self.idle >= 2):
            q = min(mq, abs(diff)) if abs(diff) >= 20 else max(1, min(5, abs(diff)))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            rem = abs(diff) - q
            if rem > 0:
                q2 = min(mq, rem)
                if diff > 0:
                    orders.append({"side": "buy", "type": "limit", "price": rp(best_bid), "qty": int(q2)})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": rp(best_ask), "qty": int(q2)})
        elif diff != 0:
            q = min(mq, abs(diff))
            improve = tick if spread > 2.5 * tick else 0.0
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": rp(best_bid + improve), "qty": int(q)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": rp(best_ask - improve), "qty": int(q)})
            # light opposite-side quote to collect spread when near target
            if abs(diff) <= 5 and abs(pos) < self.max_pos - 5:
                if diff > 0:
                    orders.append({"side": "sell", "type": "limit", "price": rp(best_ask + tick), "qty": 1})
                else:
                    orders.append({"side": "buy", "type": "limit", "price": rp(best_bid - tick), "qty": 1})
        else:
            if self.idle >= 3:
                # nudge to stay active: lean in signal direction, or toward flat
                if score > 0.05 and pos < self.max_pos:
                    side = "buy"
                elif score < -0.05 and pos > -self.max_pos:
                    side = "sell"
                else:
                    side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": 1})
            else:
                q = 2
                if pos + q <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": rp(best_bid), "qty": q})
                if pos - q >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": rp(best_ask), "qty": q})

        return orders[: self.max_orders]
