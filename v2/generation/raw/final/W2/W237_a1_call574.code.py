# Strategy: Liquidity-withdrawal conditioned move trader that follows 15-step volatility-normalised mid moves made while total resting book depth was draining (and fades those made while depth was building), uses spread widening during the move as a secondary conditioner, learns online by RLS the trend- and return-orthogonal predictive weight of these interaction terms for 10-step returns, and rebalances toward a tanh-scaled target with market, marketable-limit and passive touch orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 15
        self.F = 10
        self.mids = []
        self.ldep = []
        self.spreads = []
        self.feats = []
        self.var = None
        self.ef = None
        self.es = None
        self.dd_m = 0.0
        self.dd_v = 0.01
        self.ds_v = (self.tick * 2) ** 2
        self.nf = 6
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 1.0
        self.lam = 0.997
        self.nupd = 0
        self.sig_var = 1e-4
        self.maxlen = 300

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
        if not np.isfinite(tr) or tr > 1e4:
            self.P = np.eye(self.nf) * 1.0
        if not np.all(np.isfinite(self.w)):
            self.w = np.zeros(self.nf)
        self.nupd += 1

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        spread = float(obs.get("spread", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        if not (mid > 0 and math.isfinite(mid)):
            return []
        if not (best_bid > 0 and best_ask > best_bid):
            best_bid = mid - self.tick
            best_ask = mid + self.tick
            spread = best_ask - best_bid

        depth = 0.0
        for p, q in bids:
            depth += abs(float(q))
        for p, q in asks:
            depth += abs(float(q))
        ld = math.log(depth + 1.0)

        if self.mids:
            dm = mid - self.mids[-1]
            if self.var is None:
                self.var = max(dm * dm, (self.tick * 0.5) ** 2)
            else:
                self.var = 0.97 * self.var + 0.03 * dm * dm
        if self.var is None:
            self.var = (self.tick * 0.5) ** 2
        sig = max(math.sqrt(self.var), self.tick * 0.25)

        if self.ef is None:
            self.ef = mid
            self.es = mid
        self.ef += 0.1 * (mid - self.ef)
        self.es += 0.02 * (mid - self.es)
        trend = max(-5.0, min(5.0, (self.ef - self.es) / (sig * math.sqrt(20.0))))

        self.mids.append(mid)
        self.ldep.append(ld)
        self.spreads.append(spread)

        H, F = self.H, self.F
        n = len(self.mids)
        feat = None
        signal = 0.0
        if n > H + 1:
            r15 = (mid - self.mids[-1 - H]) / (sig * math.sqrt(H))
            r5 = (mid - self.mids[-6]) / (sig * math.sqrt(5.0))
            r15 = max(-6.0, min(6.0, r15))
            r5 = max(-6.0, min(6.0, r5))
            dD = ld - self.ldep[-1 - H]
            self.dd_m += 0.02 * (dD - self.dd_m)
            self.dd_v += 0.02 * ((dD - self.dd_m) ** 2 - self.dd_v)
            zd = (dD - self.dd_m) / math.sqrt(max(self.dd_v, 1e-8))
            zd = max(-3.0, min(3.0, zd))
            ds = spread - self.spreads[-1 - H]
            self.ds_v += 0.02 * (ds * ds - self.ds_v)
            zs = ds / math.sqrt(max(self.ds_v, 1e-10))
            zs = max(-3.0, min(3.0, zs))
            x1 = max(-6.0, min(6.0, r15 * (-zd)))
            x2 = max(-6.0, min(6.0, r15 * zs))
            feat = np.array([1.0, x1, x2, r15, r5, trend])

            # learn from the feature recorded F steps ago
            if n > F + 1:
                old = self.feats[-F] if len(self.feats) >= F else None
                if old is not None:
                    y = (mid - self.mids[-1 - F]) / (sig * math.sqrt(F))
                    y = max(-4.0, min(4.0, y))
                    self._rls(old, y)

            learned = float(self.w[1]) * x1 + float(self.w[2]) * x2
            alpha = min(1.0, self.nupd / 600.0)
            prior = 0.12 * x1 + 0.04 * x2
            signal = (1.0 - alpha) * prior + alpha * learned
            if not math.isfinite(signal):
                signal = 0.0
            self.sig_var = 0.99 * self.sig_var + 0.01 * signal * signal

        self.feats.append(feat)
        if len(self.mids) > self.maxlen:
            cut = len(self.mids) - self.maxlen
            self.mids = self.mids[cut:]
            self.ldep = self.ldep[cut:]
            self.spreads = self.spreads[cut:]
            self.feats = self.feats[cut:]

        if feat is None:
            # warm-up: light two-sided passive quoting to stay active
            orders = []
            if pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": 2})
            if pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": 2})
            return orders

        sstd = math.sqrt(max(self.sig_var, 1e-10))
        target = int(round(self.max_pos * math.tanh(signal / (1.5 * sstd))))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        tick = self.tick
        if diff >= 6:
            q = min(self.max_qty, diff, self.max_pos - pos)
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
            q2 = min(self.max_qty, diff - q, self.max_pos - pos - q)
            if q2 > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": int(q2)})
        elif diff <= -6:
            q = min(self.max_qty, -diff, self.max_pos + pos)
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
            q2 = min(self.max_qty, -diff - q, self.max_pos + pos - q)
            if q2 > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": int(q2)})
        elif diff >= 2:
            q = min(self.max_qty, diff, self.max_pos - pos)
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(best_ask, 2), "qty": int(q)})
        elif diff <= -2:
            q = min(self.max_qty, -diff, self.max_pos + pos)
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(best_bid, 2), "qty": int(q)})
        else:
            # near target: passive two-sided quotes skewed toward target
            bq = max(1, min(4, 2 + diff))
            aq = max(1, min(4, 2 - diff))
            bpx = best_bid
            apx = best_ask
            if spread > 2.5 * tick:
                bpx = best_bid + tick
                apx = best_ask - tick
            if pos + bq <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(bpx, 2), "qty": int(bq)})
            if pos - aq >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(apx, 2), "qty": int(aq)})

        return orders[: self.max_orders]
