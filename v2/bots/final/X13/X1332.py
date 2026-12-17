# Strategy: Trade-sign run learner that tracks the length and clip-size of the current run of same-aggressor trade prints (in trade/event time), learns online with decay and drift-neutral, mirrored and shrunk statistics whether runs of each length/size class precede continuation or reversal of the next 6-step mid move, and steers inventory toward the learned run-conditional target with small market orders plus light passive quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.run_sign = 0
        self.run_len = 0
        self.run_vol = 0.0
        self.avg_size = None

        self.H = 6
        self.hist = []  # (mid, cell, sign)
        self.decay = 0.995
        self.ncell = 8
        self.w = np.zeros(self.ncell)
        self.s = np.zeros(self.ncell)
        self.ss = np.zeros(self.ncell)

        self.sigma2 = None
        self.last_mid = None
        self.drift = 0.0
        self.tgt = 0.0

    # ---------- helpers ----------
    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        new = cur
        if prev:
            n_prev = len(prev)
            for s in range(n_prev + 1):
                overlap = prev[s:]
                lo = len(overlap)
                if lo <= len(cur) and cur[:lo] == overlap:
                    new = cur[lo:]
                    break
        self.prev_trades = cur
        return new

    def _cell(self):
        L = self.run_len
        if L <= 1:
            lb = 0
        elif L <= 3:
            lb = 1
        elif L <= 7:
            lb = 2
        else:
            lb = 3
        avg = self.avg_size if self.avg_size else 1.0
        sc = 1 if (self.run_vol / max(L, 1)) > avg else 0
        return lb * 2 + sc

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")
        if mid is None or not (mid > 0) or math.isnan(mid):
            if best_bid and best_ask and best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            elif self.last_mid:
                mid = self.last_mid
            else:
                return []
        pos = int(obs.get("position", 0))

        # volatility
        if self.last_mid is not None and self.last_mid > 0:
            r1 = math.log(mid / self.last_mid)
            if self.sigma2 is None:
                self.sigma2 = max(r1 * r1, 1e-8)
            else:
                self.sigma2 = 0.97 * self.sigma2 + 0.03 * r1 * r1
        self.last_mid = mid
        sigma = math.sqrt(self.sigma2) if self.sigma2 else 1e-4
        sigma = max(sigma, 1e-6)

        # trade-sign runs in event time
        new = self._new_trades(list(obs.get("trade_prices") or []),
                               list(obs.get("trade_volumes") or []))
        for p, v in new:
            if v > 0:
                sg = 1
            elif v < 0:
                sg = -1
            else:
                continue
            av = abs(float(v))
            self.avg_size = av if self.avg_size is None else 0.97 * self.avg_size + 0.03 * av
            if sg == self.run_sign:
                self.run_len += 1
                self.run_vol += av
            else:
                self.run_sign = sg
                self.run_len = 1
                self.run_vol = av

        cell = self._cell() if self.run_sign != 0 else -1
        self.hist.append((mid, cell, self.run_sign))

        # learn: forward H-step vol-normalised return, drift-neutral, mirrored by run sign
        H = self.H
        if len(self.hist) > H:
            om, oc, osg = self.hist[-H - 1]
            if om > 0:
                r = math.log(mid / om) / (sigma * math.sqrt(H))
                r = max(-5.0, min(5.0, r))
                self.drift = 0.99 * self.drift + 0.01 * r
                y = r - self.drift
                if oc >= 0 and osg != 0:
                    yy = osg * y
                    self.w *= self.decay
                    self.s *= self.decay
                    self.ss *= self.decay
                    self.w[oc] += 1.0
                    self.s[oc] += yy
                    self.ss[oc] += yy * yy
            while len(self.hist) > H + 1:
                self.hist.pop(0)

        # predict
        raw = 0.0
        if cell >= 0:
            wt = self.w.sum()
            if wt > 5:
                m_glob = self.s.sum() / (wt + 30.0)
                lb = cell // 2
                wl = self.w[2 * lb] + self.w[2 * lb + 1]
                sl = self.s[2 * lb] + self.s[2 * lb + 1]
                m_len = (sl + 20.0 * m_glob) / (wl + 20.0)
                wc = self.w[cell]
                m_c = (self.s[cell] + 15.0 * m_len) / (wc + 15.0)
                mean_all = self.s.sum() / wt
                var = max(self.ss.sum() / wt - mean_all * mean_all, 0.05)
                tstat = m_c / math.sqrt(var / (wc + 15.0))
                raw = self.run_sign * self.max_pos * math.tanh(tstat / 3.0)

        self.tgt = 0.5 * self.tgt + 0.5 * raw
        target = int(round(max(-self.max_pos, min(self.max_pos, self.tgt))))

        orders = []
        diff = target - pos
        sent_market = 0
        if abs(diff) >= 1:
            q = min(self.max_qty, max(1, int(abs(diff) * 0.6 + 0.5)))
            if diff > 0:
                q = min(q, self.max_pos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    sent_market = 1
            else:
                q = min(q, self.max_pos + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    sent_market = -1

        # light passive quotes at the touch
        if bids and asks and best_bid and best_ask and best_ask > best_bid:
            bp = round(float(best_bid), 2)
            ap = round(float(best_ask), 2)
            exp_pos = pos + (orders[0]["qty"] * sent_market if sent_market else 0)
            if sent_market == 1:
                q = min(2, self.max_pos - exp_pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": bp, "qty": int(q)})
            elif sent_market == -1:
                q = min(2, self.max_pos + exp_pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": ap, "qty": int(q)})
            else:
                bq = 3 if self.tgt > pos else (1 if self.tgt < pos else 2)
                aq = 3 if self.tgt < pos else (1 if self.tgt > pos else 2)
                bq = min(bq, self.max_pos - pos)
                aq = min(aq, self.max_pos + pos)
                if bq > 0:
                    orders.append({"side": "buy", "type": "limit", "price": bp, "qty": int(bq)})
                if aq > 0:
                    orders.append({"side": "sell", "type": "limit", "price": ap, "qty": int(aq)})

        return orders[: self.max_orders]
