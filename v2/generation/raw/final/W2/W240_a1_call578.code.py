# Strategy: Session-clock seasonality trader that learns online, with decay and shrinkage, the average volatility-normalised 5-step mid return in each phase bucket of several step-count cycles (20/50/120 steps), weights each cycle by its own realised forecast skill, strips any trend/recent-return exposure from the blended forecast with online RLS, and trades toward the resulting inventory target with market and touch orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 5
        self.periods = [20, 50, 120]
        self.decay = 0.97          # per-bucket decay of seasonal stats
        self.shrink = 3.0          # shrinkage toward zero for sparse buckets
        self.tabs = {P: [np.zeros(P), np.zeros(P)] for P in self.periods}
        # per-period skill tracking (decayed f*r, f*f, r*r)
        self.skill = {P: [0.0, 1e-6, 1e-6] for P in self.periods}
        self.skill_decay = 0.995

        self.mids = []
        self.steps = []
        self.fhist = {}
        self.sig2 = None
        self.ema_f = None
        self.ema_s = None

        # RLS to strip trend / return exposure from the seasonal forecast
        self.k = 4
        self.beta = np.zeros(self.k)
        self.P_rls = np.eye(self.k) * 100.0
        self.lam = 0.998
        self.res_var = 1e-4

        self.last_pos = 0
        self.since_change = 0
        self.alt = 1

    def _forecasts(self, step):
        out = []
        for P in self.periods:
            s, n = self.tabs[P]
            b = step % P
            out.append(float(s[b] / (n[b] + self.shrink)))
        return out

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid", None)
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(obs.get("best_bid") or (bids[0][0] if bids else mid - self.tick))
        ba = float(obs.get("best_ask") or (asks[0][0] if asks else mid + self.tick))
        if not np.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if not np.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        pos = int(obs.get("position", 0))

        # activity tracking
        if pos != self.last_pos:
            self.since_change = 0
        else:
            self.since_change += 1
        self.last_pos = pos

        # volatility (EWMA of squared mid changes)
        if self.sig2 is None:
            self.sig2 = self.tick ** 2
        elif self.mids:
            d = mid - self.mids[-1]
            self.sig2 = 0.97 * self.sig2 + 0.03 * d * d
        sigma = max(math.sqrt(self.sig2), 0.5 * self.tick)

        # EMAs for trend control
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (2.0 / 11.0) * (mid - self.ema_f)
            self.ema_s += (2.0 / 41.0) * (mid - self.ema_s)

        self.mids.append(mid)
        self.steps.append(step)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
            self.steps = self.steps[-400:]

        H = self.H
        # learn: realised return for the step H steps ago
        if len(self.mids) > H:
            s_old = self.steps[-1 - H]
            r = (mid - self.mids[-1 - H]) / (sigma * math.sqrt(H))
            r = max(-4.0, min(4.0, r))
            for P in self.periods:
                tab = self.tabs[P]
                b = s_old % P
                tab[0][b] = self.decay * tab[0][b] + r
                tab[1][b] = self.decay * tab[1][b] + 1.0
            old_f = self.fhist.pop(s_old, None)
            if old_f is not None:
                dcy = self.skill_decay
                for i, P in enumerate(self.periods):
                    sk = self.skill[P]
                    f = old_f[i]
                    sk[0] = dcy * sk[0] + f * r
                    sk[1] = dcy * sk[1] + f * f
                    sk[2] = dcy * sk[2] + r * r
        # prune forecast history
        if len(self.fhist) > 3 * H + 10:
            cutoff = step - 2 * H - 5
            for key in [kk for kk in self.fhist if kk < cutoff]:
                del self.fhist[key]

        fps = self._forecasts(step)
        self.fhist[step] = fps

        # skill-weighted blend
        num = 0.0
        den = 0.0
        conf_acc = 0.0
        for i, P in enumerate(self.periods):
            sk = self.skill[P]
            corr = sk[0] / math.sqrt(sk[1] * sk[2] + 1e-12)
            w = 0.2 + 4.0 * max(0.0, corr)
            num += w * fps[i]
            den += w
            conf_acc += max(0.0, corr)
        f = num / den if den > 0 else 0.0
        conf = 0.6 + 0.4 * min(1.0, conf_acc * 3.0)

        # trend / return controls
        n = len(self.mids)
        cross = (self.ema_f - self.ema_s) / (sigma * math.sqrt(20.0))
        r8 = (mid - self.mids[-9]) / (sigma * math.sqrt(8.0)) if n > 8 else 0.0
        r30 = (mid - self.mids[-31]) / (sigma * math.sqrt(30.0)) if n > 30 else 0.0
        x = np.array([max(-5, min(5, cross)), max(-5, min(5, r8)),
                      max(-5, min(5, r30)), 1.0])
        resid = f - float(x @ self.beta)
        # RLS update
        Px = self.P_rls @ x
        g = Px / (self.lam + float(x @ Px))
        self.beta = self.beta + g * (f - float(x @ self.beta))
        self.P_rls = (self.P_rls - np.outer(g, Px)) / self.lam
        if not np.all(np.isfinite(self.P_rls)) or np.trace(self.P_rls) > 1e6:
            self.P_rls = np.eye(self.k) * 100.0
            self.beta = np.zeros(self.k)
        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        z = resid / math.sqrt(self.res_var + 1e-12)

        target = int(round(0.8 * self.max_pos * math.tanh(0.8 * z) * conf))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        diff = target - pos
        market_sent = False
        rem = diff
        if abs(diff) >= 4:
            mq = min(self.max_q, max(1, abs(diff) // 2))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(mq)})
            market_sent = True
            rem = diff - (mq if diff > 0 else -mq)

        if rem > 0:
            q = min(self.max_q, rem)
            orders.append({"side": "buy", "type": "limit",
                           "price": round(round(bb / self.tick) * self.tick, 2),
                           "qty": int(q)})
        elif rem < 0:
            q = min(self.max_q, -rem)
            orders.append({"side": "sell", "type": "limit",
                           "price": round(round(ba / self.tick) * self.tick, 2),
                           "qty": int(q)})

        # keep active: never sit still for more than two steps
        if not market_sent and self.since_change >= 2:
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
                q = max(1, min(self.max_q, abs(diff)))
            else:
                if z > 0.05:
                    side = "buy"
                elif z < -0.05:
                    side = "sell"
                else:
                    side = "buy" if self.alt > 0 else "sell"
                    self.alt = -self.alt
                if pos >= self.max_pos:
                    side = "sell"
                elif pos <= -self.max_pos:
                    side = "buy"
                q = 1
            orders.append({"side": side, "type": "market", "qty": int(q)})

        return orders[: self.max_orders]
