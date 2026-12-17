# Strategy: Algorithmic-clip fingerprint trader that detects metaorder child orders from the exact-size signature of new trade prints (spikes in the trade-size histogram and same-size same-sign echoes), residualises that clip flow online against total flow, returns and trend, learns by RLS how the residual predicts 12-step mid returns, and trades toward the forecast inventory.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.H = 12
        self.prev_trades = None
        self.prev_mid = None
        self.mids = []
        self.ref_prices = []
        self.ema_f = None
        self.ema_s = None
        self.vol_var = (self.tick ** 2)
        # size histogram
        self.size_hist = []
        self.cnt = {}
        self.recent = []
        # flow EMAs
        self.f_spk = 0.0
        self.f_echo = 0.0
        self.f_tot = 0.0
        self.absvol = 1.0
        # stage 1 RLS: controls (5) -> raw features (2)
        self.th1 = np.zeros((5, 2))
        self.P1 = np.eye(5) * 10.0
        # stage 2 RLS: [r1, r2, controls...] -> future return
        self.th2 = np.zeros(7)
        self.th2[0] = 0.3
        self.th2[1] = 0.3
        self.P2 = np.diag([0.5, 0.5, 1.0, 1.0, 1.0, 1.0, 1.0])
        self.lam1 = 0.995
        self.lam2 = 0.997
        self.buf = {}
        self.pred_var = 0.01
        self.last_pos = None
        self.idle = 0

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return []
        n = len(prev)
        m = len(cur)
        for s in range(0, n + 1):
            L = n - s
            if L > m:
                continue
            if prev[s:] == cur[:L]:
                return cur[L:]
        return cur

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", 0))
        if not (mid > 0) or bb is None or ba is None:
            return []
        bb = float(bb)
        ba = float(ba)
        if not (bb > 0 and ba > 0 and ba >= bb):
            return []

        # --- price state ---
        if self.prev_mid is None:
            self.prev_mid = mid
            self.ema_f = mid
            self.ema_s = mid
        dm = mid - self.prev_mid
        self.prev_mid = mid
        self.vol_var = 0.97 * self.vol_var + 0.03 * dm * dm
        vol = math.sqrt(max(self.vol_var, (0.5 * tick) ** 2))
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids.pop(0)
        self.ema_f += (2.0 / 21.0) * (mid - self.ema_f)
        self.ema_s += (2.0 / 101.0) * (mid - self.ema_s)

        # --- trades ---
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        k = min(len(tp), len(tv))
        new = self._new_trades(list(tp[-k:]) if k else [], list(tv[-k:]) if k else [])
        spk = 0.0
        echo = 0.0
        tot = 0.0
        av = 0.0
        for (p, v) in new:
            try:
                v = float(v)
                p = float(p)
            except Exception:
                continue
            a = abs(v)
            if a <= 0:
                continue
            s = 1.0 if v > 0 else -1.0
            key = round(a, 4)
            c = self.cnt.get(key, 0)
            cn = 0.5 * (self.cnt.get(round(key - 1.0, 4), 0) + self.cnt.get(round(key + 1.0, 4), 0))
            w = max(0.0, c - cn) / (c + 2.0)
            e = 1.0 if (key, s) in self.recent else 0.0
            spk += s * a * w
            echo += s * a * e
            tot += s * a
            av += a
            self.size_hist.append(key)
            self.cnt[key] = c + 1
            if len(self.size_hist) > 300:
                old = self.size_hist.pop(0)
                oc = self.cnt.get(old, 0) - 1
                if oc <= 0:
                    self.cnt.pop(old, None)
                else:
                    self.cnt[old] = oc
            self.recent.append((key, s))
            if len(self.recent) > 10:
                self.recent.pop(0)
            if p > 0:
                self.ref_prices.append(p)
        if len(self.ref_prices) > 300:
            self.ref_prices = self.ref_prices[-300:]

        al = 0.12
        self.f_spk += al * (spk - self.f_spk)
        self.f_echo += al * (echo - self.f_echo)
        self.f_tot += al * (tot - self.f_tot)
        self.absvol += 0.05 * (av - self.absvol)
        norm = max(self.absvol, 1e-6)

        # --- controls ---
        def ret(n):
            if len(self.mids) > n:
                return self._clip((mid - self.mids[-1 - n]) / (vol * math.sqrt(n)), -5.0, 5.0)
            return 0.0
        trend = self._clip((self.ema_f - self.ema_s) / (vol * 5.0), -5.0, 5.0)
        cvec = np.array([1.0, self._clip(self.f_tot / norm, -5.0, 5.0), ret(8), ret(30), trend])
        raw = np.array([self._clip(self.f_spk / norm, -5.0, 5.0),
                        self._clip(self.f_echo / norm, -5.0, 5.0)])

        # --- stage 1: residualise clip flow ---
        resid = raw - self.th1.T @ cvec
        Px = self.P1 @ cvec
        den = self.lam1 + float(cvec @ Px)
        kg = Px / den
        self.th1 += np.outer(kg, resid)
        self.P1 = (self.P1 - np.outer(kg, Px)) / self.lam1
        if np.trace(self.P1) > 1e4:
            self.P1 = np.eye(5) * 10.0
        r = np.clip(resid, -5.0, 5.0)

        # --- stage 2: predictive RLS ---
        x2 = np.concatenate([r, cvec])
        self.buf[step] = (x2, mid)
        old = self.buf.pop(step - self.H, None)
        if old is not None:
            xo, mo = old
            y = self._clip((mid - mo) / (vol * math.sqrt(self.H)), -5.0, 5.0)
            Px2 = self.P2 @ xo
            den2 = self.lam2 + float(xo @ Px2)
            kg2 = Px2 / den2
            err = y - float(xo @ self.th2)
            self.th2 += kg2 * err
            self.P2 = (self.P2 - np.outer(kg2, Px2)) / self.lam2
            if np.trace(self.P2) > 1e4:
                self.P2 = np.eye(7)
        if len(self.buf) > 4 * self.H:
            for kk in [kk for kk in self.buf if kk < step - 2 * self.H]:
                self.buf.pop(kk, None)

        pred = float(self.th2[0] * r[0] + self.th2[1] * r[1])
        self.pred_var = 0.98 * self.pred_var + 0.02 * pred * pred
        zz = pred / math.sqrt(max(self.pred_var, 1e-8))
        target = int(round(self.maxp * 0.85 * math.tanh(0.8 * zz)))
        target = max(-self.maxp, min(self.maxp, target))

        # --- activity tracking ---
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # --- price band ---
        if self.ref_prices:
            ref = sum(self.ref_prices) / len(self.ref_prices)
        else:
            ref = mid
        lo_b = ref * 0.955
        hi_b = ref * 1.045

        def rnd(p):
            p = min(max(p, lo_b), hi_b)
            return round(round(p / tick) * tick, 2)

        orders = []
        can_buy = self.maxp - pos
        can_sell = self.maxp + pos
        gap = target - pos

        # aggressive move toward target
        if abs(gap) >= 4 or (self.idle >= 3 and gap != 0):
            q = min(abs(gap), self.maxq)
            if gap > 0 and can_buy > 0:
                q = min(q, can_buy)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                can_buy -= q
            elif gap < 0 and can_sell > 0:
                q = min(q, can_sell)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                can_sell -= q
        elif self.idle >= 3:
            # forced small activity: nudge toward flat / target
            side = "sell" if pos > 0 else "buy"
            if side == "buy" and can_buy > 0:
                orders.append({"side": "buy", "type": "market", "qty": 1})
                can_buy -= 1
            elif side == "sell" and can_sell > 0:
                orders.append({"side": "sell", "type": "market", "qty": 1})
                can_sell -= 1

        # passive quotes skewed by residual gap
        spread_ticks = int(round((ba - bb) / tick))
        sk = int(gap / 3) if abs(gap) < 30 else (10 if gap > 0 else -10)
        qb = int(self._clip(2 + sk, 0, self.maxq))
        qs = int(self._clip(2 - sk, 0, self.maxq))
        pb = bb + tick if (spread_ticks >= 2 and gap > 0) else bb
        ps = ba - tick if (spread_ticks >= 2 and gap < 0) else ba
        if pb >= ps:
            pb, ps = bb, ba
        if qb > 0 and can_buy > 0 and len(orders) < self.maxo:
            orders.append({"side": "buy", "type": "limit", "price": rnd(pb), "qty": int(min(qb, can_buy))})
        if qs > 0 and can_sell > 0 and len(orders) < self.maxo:
            orders.append({"side": "sell", "type": "limit", "price": rnd(ps), "qty": int(min(qs, can_sell))})
        return orders
