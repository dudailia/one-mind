# Strategy: Volatility-feedback learner that uses decayed recursive least squares to learn how the 10-step change in log realized volatility, alone and interacted with the sign of the move it accompanied, predicts the next 10-step mid return, while controlling for and projecting out any slow EMA-deviation and plain short-return component, then steers inventory toward that orthogonalised forecast with market orders plus passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 10
        self.n = -1
        self.lm = []
        self.rets = []
        self.lv = []
        self.feats = {}
        self.s2long = None
        self.dvvar = 0.05
        self.resvar = 1.0
        self.lam = 0.995
        # features: [1, d, ze, zdv, zdv*d_centered]; only last two used for prediction
        self.nf = 5
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 5.0
        self.nupd = 0
        self.ema = None
        self.devvar = None
        self.zdv_mean = 0.0
        # projection of signal onto nuisance [ze, d]
        self.A = np.eye(2) * 1e-3
        self.b = np.zeros(2)
        self.tgt_s = 0.0
        self.last_pos = None
        self.idle = 0
        self.flip = 1

    def _rls(self, x, y):
        Px = self.P.dot(x)
        den = self.lam + float(x.dot(Px))
        if den <= 1e-12 or not np.isfinite(den):
            return
        k = Px / den
        err = y - float(self.w.dot(x))
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e4 or not np.all(np.isfinite(self.w)):
            self.P = np.eye(self.nf) * 5.0
            if not np.all(np.isfinite(self.w)):
                self.w = np.zeros(self.nf)
        self.resvar = 0.99 * self.resvar + 0.01 * min(err * err, 25.0)
        self.nupd += 1

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        H = self.H
        self.n += 1
        t = self.n
        lm = math.log(mid)
        if self.lm:
            r = lm - self.lm[-1]
            self.rets.append(r)
            r2 = r * r
            if self.s2long is None:
                self.s2long = max(r2, 1e-8)
            else:
                self.s2long = 0.98 * self.s2long + 0.02 * r2
        self.lm.append(lm)
        s2 = self.s2long if self.s2long is not None else 1e-8
        s2 = max(s2, 1e-10)

        # slow EMA deviation (nuisance control)
        if self.ema is None:
            self.ema = lm
        else:
            self.ema += (lm - self.ema) * (2.0 / 201.0)
        dev = lm - self.ema
        if self.devvar is None:
            self.devvar = max(dev * dev, s2 * 50.0)
        else:
            self.devvar = 0.99 * self.devvar + 0.01 * dev * dev
        ze = dev / math.sqrt(max(self.devvar, 1e-12))
        ze = max(-4.0, min(4.0, ze))

        # realized vol over H steps
        if len(self.rets) >= H:
            arr = np.array(self.rets[-H:])
            rv = math.sqrt(float(np.mean(arr * arr)) + 0.01 * s2)
            self.lv.append(math.log(rv))
        else:
            self.lv.append(None)

        # learn from feature recorded H steps ago
        key = t - H
        if key in self.feats:
            xo, lm_then = self.feats.pop(key)
            y = (lm - lm_then) / math.sqrt(s2 * H)
            y = max(-4.0, min(4.0, y))
            self._rls(xo, y)
        for k in list(self.feats.keys()):
            if k < t - H:
                del self.feats[k]

        pred_sig = 0.0
        if len(self.lv) > H and self.lv[-1] is not None and self.lv[-1 - H] is not None and len(self.lm) > H:
            dv = self.lv[-1] - self.lv[-1 - H]
            self.dvvar = 0.98 * self.dvvar + 0.02 * dv * dv
            zdv = dv / math.sqrt(max(self.dvvar, 1e-8))
            zdv = max(-4.0, min(4.0, zdv))
            self.zdv_mean = 0.99 * self.zdv_mean + 0.01 * zdv
            zc = zdv - self.zdv_mean
            rz = (lm - self.lm[-1 - H]) / math.sqrt(s2 * H)
            d = math.tanh(max(-4.0, min(4.0, rz)))
            sd = 1.0 if d > 0 else (-1.0 if d < 0 else 0.0)
            x = np.array([1.0, d, ze, zc, zc * sd])
            self.feats[t] = (x, lm)
            # prediction from volatility-feedback terms only
            p = float(self.w[3] * x[3] + self.w[4] * x[4])
            raw = p / math.sqrt(max(self.resvar, 1e-6))
            # project out residual exposure to slow EMA deviation and short return
            z = np.array([ze, d])
            self.A = 0.995 * self.A + np.outer(z, z)
            self.b = 0.995 * self.b + z * raw
            try:
                beta = np.linalg.solve(self.A + np.eye(2) * 1e-3, self.b)
                if np.all(np.isfinite(beta)):
                    raw = raw - float(beta.dot(z))
            except Exception:
                pass
            pred_sig = raw if np.isfinite(raw) else 0.0

        ramp = min(1.0, self.nupd / 120.0)
        raw_tgt = self.max_pos * math.tanh(5.0 * pred_sig) * ramp
        self.tgt_s = 0.6 * self.tgt_s + 0.4 * raw_tgt
        tgt = max(-self.max_pos, min(self.max_pos, self.tgt_s))

        # trim histories (all used relatively)
        if len(self.lm) > 400:
            self.lm = self.lm[-300:]
        if len(self.rets) > 400:
            self.rets = self.rets[-300:]
        if len(self.lv) > 400:
            self.lv = self.lv[-300:]

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not bb or not np.isfinite(bb):
            bb = bids[0][0] if bids else mid - self.tick
        if not ba or not np.isfinite(ba):
            ba = asks[0][0] if asks else mid + self.tick
        if ba <= bb:
            bb = round(mid - self.tick, 2)
            ba = round(mid + self.tick, 2)

        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos
        diff = int(round(tgt - pos))
        mkt_sent = False

        if abs(diff) >= 4:
            q = min(self.max_qty, max(1, abs(diff) // 2))
            if diff > 0 and buy_room > 0:
                q = min(q, buy_room)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_room -= q
                mkt_sent = True
            elif diff < 0 and sell_room > 0:
                q = min(q, sell_room)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_room -= q
                mkt_sent = True

        if not mkt_sent and self.idle >= 2:
            if diff != 0:
                s = 1 if diff > 0 else -1
            elif pred_sig != 0:
                s = 1 if pred_sig > 0 else -1
            else:
                s = self.flip
                self.flip = -self.flip
            if s > 0 and buy_room <= 0:
                s = -1
            elif s < 0 and sell_room <= 0:
                s = 1
            if s > 0 and buy_room > 0:
                orders.append({"side": "buy", "type": "market", "qty": 1})
                buy_room -= 1
            elif s < 0 and sell_room > 0:
                orders.append({"side": "sell", "type": "market", "qty": 1})
                sell_room -= 1

        # passive quotes at the touch, sized toward target
        rem = diff
        if rem > 0:
            bq = min(self.max_qty, max(2, rem), buy_room)
            aq = min(2, sell_room) if rem < 6 else 0
        elif rem < 0:
            aq = min(self.max_qty, max(2, -rem), sell_room)
            bq = min(2, buy_room) if rem > -6 else 0
        else:
            bq = min(2, buy_room)
            aq = min(2, sell_room)
        if bq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": int(bq)})
        if aq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": int(aq)})

        return orders[: self.max_orders]
