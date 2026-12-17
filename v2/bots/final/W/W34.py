# Strategy: Roll-autocovariance regime flow trader that measures the serial covariance of consecutive trade-price changes (bid-ask-bounce noise versus informed continuation) from reconstructed new prints, rides decayed signed print flow when price changes are serially uncorrelated and fades it when bounce dominates, and blends this with an online RLS model of the same features against 8-step forward returns before stepping toward a target position.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_tp = []
        self.prev_tv = []
        self.print_p = []
        self.print_v = []

        self.flow_ema = 0.0
        self.absflow_ema = 1e-9
        self.vol_ema = None
        self.last_mid = None

        self.horizon = 8
        self.nf = 3
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.995
        self.n_upd = 0
        self.feat_hist = []
        self.mid_hist = []

        self.last_pos = 0
        self.idle = 0

    # ---------- helpers ----------
    def _new_prints(self, tp, tv):
        prev_p, prev_v = self.prev_tp, self.prev_tv
        if not prev_p:
            return list(zip(tp, tv))
        if tp == prev_p and tv == prev_v:
            return []
        m = min(len(prev_p), len(tp))
        for k in range(m, 0, -1):
            if prev_p[-k:] == tp[:k] and prev_v[-k:] == tv[:k]:
                return list(zip(tp[k:], tv[k:]))
        return list(zip(tp, tv))

    def _roll_regime(self):
        p = self.print_p[-61:]
        if len(p) < 12:
            return 0.0, 0.0
        dp = np.diff(np.asarray(p, dtype=float))
        if len(dp) < 6:
            return 0.0, 0.0
        x = dp[1:]
        y = dp[:-1]
        var = float(np.mean(dp * dp)) - float(np.mean(dp)) ** 2
        if var <= 1e-12:
            return 0.0, 0.0
        cov = float(np.mean(x * y)) - float(np.mean(x)) * float(np.mean(y))
        rho = cov / var
        # rho ~ -0.5 => pure bounce (fade), rho >= 0 => informed (ride)
        g = (rho + 0.25) / 0.25
        g = max(-1.0, min(1.0, g))
        return g, rho

    def _rls_update(self, x, y):
        Px = self.P.dot(x)
        denom = self.lam + float(x.dot(Px))
        k = Px / denom
        err = y - float(self.w.dot(x))
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if tr > 1e4 or not np.isfinite(tr):
            self.P = np.eye(self.nf) * 10.0
        self.w = np.clip(self.w, -5.0, 5.0)
        self.n_upd += 1

    # ---------- main ----------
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
        if mid <= 0 or bb <= 0 or ba <= 0 or ba <= bb:
            return []

        tp = [float(p) for p in obs.get("trade_prices", [])]
        tv = [float(v) for v in obs.get("trade_volumes", [])]
        n = min(len(tp), len(tv))
        tp, tv = tp[:n], tv[:n]

        new = self._new_prints(tp, tv)
        self.prev_tp, self.prev_tv = tp, tv
        step_flow = 0.0
        step_abs = 0.0
        for p, v in new:
            self.print_p.append(p)
            self.print_v.append(v)
            step_flow += v
            step_abs += abs(v)
        if len(self.print_p) > 300:
            self.print_p = self.print_p[-200:]
            self.print_v = self.print_v[-200:]

        # volatility of mid
        if self.last_mid is not None:
            d = abs(mid - self.last_mid)
            if self.vol_ema is None:
                self.vol_ema = max(d, self.tick)
            else:
                self.vol_ema = 0.97 * self.vol_ema + 0.03 * d
        self.last_mid = mid
        vol = max(self.vol_ema if self.vol_ema else self.tick, 0.5 * self.tick)

        # decayed signed flow (half-life ~5 steps)
        a = 1.0 - 0.5 ** (1.0 / 5.0)
        self.flow_ema = (1 - a) * self.flow_ema + a * step_flow
        self.absflow_ema = 0.98 * self.absflow_ema + 0.02 * step_abs
        flow_n = self.flow_ema / max(self.absflow_ema, 1e-9)
        flow_n = max(-3.0, min(3.0, flow_n))

        g, rho = self._roll_regime()

        # last print location relative to mid (in vol units), conditioned by regime
        if self.print_p:
            loc = (self.print_p[-1] - mid) / vol
            loc = max(-3.0, min(3.0, loc))
        else:
            loc = 0.0

        feats = np.array([flow_n, g * flow_n, g * loc * 0.5])

        # RLS learning on 8-step forward vol-normalized return
        self.feat_hist.append(feats)
        self.mid_hist.append(mid)
        if len(self.feat_hist) > self.horizon:
            x_old = self.feat_hist[-self.horizon - 1]
            m_old = self.mid_hist[-self.horizon - 1]
            y = (mid - m_old) / (vol * math.sqrt(self.horizon))
            y = max(-4.0, min(4.0, y))
            self._rls_update(x_old, y)
        if len(self.feat_hist) > 50:
            self.feat_hist = self.feat_hist[-30:]
            self.mid_hist = self.mid_hist[-30:]

        raw = g * flow_n
        pred = float(self.w.dot(feats))
        conf = min(1.0, self.n_upd / 300.0)
        signal = (1.0 - 0.6 * conf) * raw + 0.6 * conf * 2.5 * pred

        target = int(round(self.max_pos * math.tanh(1.2 * signal)))
        target = max(-self.max_pos, min(self.max_pos, target))

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        delta = target - pos
        tick = self.tick

        def rp(x):
            return round(round(x / tick) * tick, 2)

        if abs(delta) >= 3:
            side = "buy" if delta > 0 else "sell"
            remaining = abs(delta)
            if remaining > 12:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
                if remaining > 0 and len(orders) < self.max_orders:
                    q2 = min(self.max_qty, remaining)
                    px = bb if side == "buy" else ba
                    orders.append({"side": side, "type": "limit", "price": rp(px), "qty": int(q2)})
            else:
                q = min(self.max_qty, remaining)
                if self.idle >= 2:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                else:
                    # passive improvement inside spread if room, else join touch
                    if side == "buy":
                        px = bb + tick if ba - bb > 1.5 * tick else bb
                    else:
                        px = ba - tick if ba - bb > 1.5 * tick else ba
                    orders.append({"side": side, "type": "limit", "price": rp(px), "qty": int(q)})
        else:
            # near target: small two-sided passive quotes skewed toward target
            if self.idle >= 4:
                if target != pos:
                    side = "buy" if target > pos else "sell"
                elif pos != 0:
                    side = "sell" if pos > 0 else "buy"
                else:
                    side = "buy" if signal >= 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})
            else:
                bq = 2 + (1 if delta > 0 else 0)
                sq = 2 + (1 if delta < 0 else 0)
                if pos + bq <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": rp(bb), "qty": int(bq)})
                if pos - sq >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": rp(ba), "qty": int(sq)})

        return orders[: self.max_orders]
