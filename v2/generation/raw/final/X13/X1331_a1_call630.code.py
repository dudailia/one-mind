# Strategy: Volatility-feedback learner that, with decayed recursive least squares, learns how the 10-step change in log realized volatility (alone and interacted with the direction of the move it accompanied) predicts the next 10-step mid return, then steers inventory toward the drift-neutral forecast using market orders plus passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 10
        self.lm = []
        self.rets = []
        self.lv = []
        self.feats = {}
        self.s2long = None
        self.dvvar = 0.05
        self.resvar = 1.0
        self.lam = 0.995
        self.nf = 4
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 5.0
        self.nupd = 0
        self.tgt_s = 0.0
        self.last_pos = None
        self.idle = 0
        self.flip = 1

    def _rls(self, x, y):
        Px = self.P.dot(x)
        den = self.lam + float(x.dot(Px))
        if den <= 1e-12:
            return
        k = Px / den
        err = y - float(self.w.dot(x))
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e4:
            self.P = np.eye(self.nf) * 5.0
        self.resvar = 0.99 * self.resvar + 0.01 * min(err * err, 25.0)
        self.nupd += 1

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        H = self.H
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
        t = len(self.lm) - 1
        s2 = self.s2long if self.s2long is not None else 1e-8
        s2 = max(s2, 1e-10)

        # realized vol and its log
        if len(self.rets) >= H:
            arr = np.array(self.rets[-H:])
            rv = math.sqrt(float(np.mean(arr * arr)) + 0.01 * s2)
            self.lv.append(math.log(rv))
        else:
            self.lv.append(None)

        # learn from feature recorded H steps ago
        if (t - H) in self.feats:
            xo = self.feats.pop(t - H)
            y = (lm - self.lm[t - H]) / math.sqrt(s2 * H)
            y = max(-4.0, min(4.0, y))
            self._rls(xo, y)
        for key in list(self.feats.keys()):
            if key < t - H:
                del self.feats[key]

        pred_sig = 0.0
        if len(self.lv) > H and self.lv[-1] is not None and self.lv[-1 - H] is not None:
            dv = self.lv[-1] - self.lv[-1 - H]
            self.dvvar = 0.98 * self.dvvar + 0.02 * dv * dv
            zdv = dv / math.sqrt(max(self.dvvar, 1e-8))
            zdv = max(-4.0, min(4.0, zdv))
            rz = (lm - self.lm[-1 - H]) / math.sqrt(s2 * H)
            d = math.tanh(max(-4.0, min(4.0, rz)))
            x = np.array([1.0, zdv, zdv * d, max(zdv, 0.0) * d])
            self.feats[t] = x
            p = float(self.w[1:].dot(x[1:]))  # drift-neutral: intercept excluded
            pred_sig = p / math.sqrt(max(self.resvar, 1e-6))

        ramp = min(1.0, self.nupd / 150.0)
        raw_tgt = self.max_pos * math.tanh(5.0 * pred_sig) * ramp
        self.tgt_s = 0.7 * self.tgt_s + 0.3 * raw_tgt
        tgt = max(-self.max_pos, min(self.max_pos, self.tgt_s))

        # trim histories
        if len(self.lm) > 400:
            cut = len(self.lm) - 400
            # keep indices consistent by only trimming lists used relatively
            self.rets = self.rets[-400:]
            self.lv = self.lv[-400:]
        # keep lm full-length indices for feats; store compactly by not trimming lm too much
        if len(self.lm) > 5000:
            # rebase: drop feats and history safely
            self.lm = self.lm[-200:]
            self.feats = {}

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
