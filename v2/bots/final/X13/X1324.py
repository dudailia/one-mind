# Strategy: Online recursive-least-squares microstructure forecaster that learns how trade-print location inside the spread, book-sweeping prints, spread changes and the last 1-step return predict the next 3-step mid move, while neutralising any slow EMA-deviation component, and trades the fast-decaying forecast with small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.horizon = 3
        # features: print-location EMA, sweep flow, spread change, ret1, slow EMA dev (control), bias
        self.nf = 6
        self.ctrl_idx = 4
        self.lam = 0.99
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 5.0
        self.mids = []
        self.feat_hist = []
        self.vol = None
        self.prev_mid = None
        self.prev_half = None
        self.prev_spread = None
        self.prev_trades = []
        self.loc_ema = 0.0
        self.sweep_scale = 1.0
        self.dsp_scale = self.tick
        self.ema_slow = None
        self.dev_var = 1e-6
        self.pred_var = 1e-4
        self.n_updates = 0
        self.idle = 0
        self.last_pos = None

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        old = self.prev_trades
        self.prev_trades = cur
        if not old:
            return []
        n_old = len(old)
        n_new = len(cur)
        for s in range(n_old + 1):
            tail = old[s:]
            m = len(tail)
            if m <= n_new and cur[:m] == tail:
                return cur[m:]
        return cur[-min(5, n_new):] if n_new else []

    def _rls_update(self, x, y):
        Px = self.P.dot(x)
        denom = self.lam + float(x.dot(Px))
        if denom <= 1e-12:
            return
        k = Px / denom
        err = y - float(self.w.dot(x))
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        self.P = 0.5 * (self.P + self.P.T)
        tr = float(np.trace(self.P))
        if tr > 1e4 or not np.isfinite(tr):
            self.P = np.eye(self.nf) * 5.0
        self.n_updates += 1

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid is None or not math.isfinite(mid) or not (mid > 0):
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = math.exp(self.mids[-1])
            else:
                return []
        spread = obs.get("spread")
        if spread is None or not math.isfinite(spread) or spread <= 0:
            spread = self.tick

        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        nt = min(len(prices), len(vols))
        new = self._new_trades(list(prices[-nt:]) if nt else [], list(vols[-nt:]) if nt else [])

        lm = math.log(mid)
        if self.mids:
            r = abs(lm - self.mids[-1])
            self.vol = r if self.vol is None else 0.97 * self.vol + 0.03 * r
            self.vol = max(self.vol, 1e-6)
        else:
            self.vol = 2e-4

        # print location relative to previous mid / half-spread, and sweeping prints
        loc_num = 0.0
        loc_den = 0.0
        sweep = 0.0
        if self.prev_mid is not None and new:
            hs = max(self.prev_half, self.tick * 0.5)
            for p, v in new:
                try:
                    p = float(p)
                    v = float(v)
                except Exception:
                    continue
                if not math.isfinite(p) or not math.isfinite(v):
                    continue
                loc = (p - self.prev_mid) / hs
                loc = max(-4.0, min(4.0, loc))
                a = abs(v)
                loc_num += loc * a
                loc_den += a
                if abs(loc) > 1.05:
                    sweep += a * (1.0 if loc > 0 else -1.0)
        if loc_den > 0:
            self.loc_ema = 0.6 * self.loc_ema + 0.4 * (loc_num / loc_den)
        else:
            self.loc_ema *= 0.6
        self.sweep_scale = 0.97 * self.sweep_scale + 0.03 * max(abs(sweep), 0.5)
        sweep_z = max(-4.0, min(4.0, sweep / max(self.sweep_scale, 1e-6)))

        dsp = 0.0 if self.prev_spread is None else (spread - self.prev_spread)
        self.dsp_scale = 0.97 * self.dsp_scale + 0.03 * max(abs(dsp), self.tick * 0.25)
        dsp_z = max(-4.0, min(4.0, dsp / max(self.dsp_scale, 1e-9)))

        ret1 = 0.0
        if self.mids:
            ret1 = (lm - self.mids[-1]) / self.vol
        ret1 = max(-4.0, min(4.0, ret1))

        # slow EMA deviation: used only as a control regressor, never traded
        if self.ema_slow is None:
            self.ema_slow = lm
        else:
            self.ema_slow += (lm - self.ema_slow) / 200.0
        dev = lm - self.ema_slow
        self.dev_var = 0.99 * self.dev_var + 0.01 * dev * dev
        dev_z = max(-4.0, min(4.0, dev / math.sqrt(self.dev_var + 1e-12)))

        self.prev_mid = mid
        self.prev_half = 0.5 * spread
        self.prev_spread = spread

        self.mids.append(lm)
        if len(self.mids) > 50:
            self.mids = self.mids[-50:]

        x = np.array([max(-4.0, min(4.0, self.loc_ema)), sweep_z, dsp_z, ret1, dev_z, 1.0])
        self.feat_hist.append(x)
        if len(self.feat_hist) > self.horizon + 1:
            self.feat_hist = self.feat_hist[-(self.horizon + 1):]

        if len(self.feat_hist) == self.horizon + 1 and len(self.mids) > self.horizon:
            x_old = self.feat_hist[0]
            y = (self.mids[-1] - self.mids[-1 - self.horizon]) / (self.vol * math.sqrt(self.horizon))
            y = max(-5.0, min(5.0, y))
            self._rls_update(x_old, y)

        # forecast from microstructure features only (exclude control + bias)
        contrib = self.w * x
        pred = float(np.sum(contrib)) - float(contrib[self.ctrl_idx]) - float(contrib[-1])
        if not math.isfinite(pred):
            self.w = np.zeros(self.nf)
            self.P = np.eye(self.nf) * 5.0
            pred = 0.0
        self.pred_var = 0.97 * self.pred_var + 0.03 * pred * pred
        z = pred / math.sqrt(self.pred_var + 1e-8)

        if self.n_updates < 30:
            conf = 0.0
        else:
            conf = min(1.0, (self.n_updates - 30) / 50.0)
        target = self.max_pos * 0.8 * math.tanh(0.8 * z) * conf
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        if abs(diff) >= 2:
            q = min(abs(diff), 8, self.max_qty)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
        elif self.idle >= 2:
            if z > 0.1 and pos < self.max_pos:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            elif z < -0.1 and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            elif pos > 0:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            elif pos < 0:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            else:
                side = "buy" if np.random.rand() < 0.5 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})
        return orders
