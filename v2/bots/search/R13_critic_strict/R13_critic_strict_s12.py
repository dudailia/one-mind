# Strategy: Round-number barrier trader that fades approaches toward psychologically "nice" price levels (rejection) but follows confirmed breakouts through them over a ~3-30 step window, with the signal residualized online by RLS against book imbalance, signed flow, 5-step return and the 240-step z-score, and executed with a mix of market and passive orders plus an anti-idle nudge.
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
        self.vol = None  # EWMA abs 1-step change

        self.grid = None
        self.last_cell = None
        self.cross_dir = 0
        self.cross_level = None
        self.cross_step = -1000

        # RLS for residualization: y = raw signal, x = [1, imb, flow, ret5, z240]
        self.nx = 5
        self.w = np.zeros(self.nx)
        self.P = np.eye(self.nx) * 10.0
        self.lam = 0.995

        self.last_pos = 0
        self.steps_since_change = 0
        self.res_ema = 0.0
        self.res_var = 0.25

    # ---------- helpers ----------
    def _nice_grid(self, mid):
        raw = max(0.004 * mid, 20 * self.tick)
        k = math.floor(math.log10(raw))
        base = 10.0 ** k
        best = base
        for m in (1.0, 2.0, 2.5, 5.0, 10.0):
            if m * base >= raw * 0.75:
                best = m * base
                break
        return best

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 10)

    def _features(self, obs, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        tv = obs.get("trade_volumes") or []
        recent = tv[-10:]
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0

        v = self.vol if self.vol and self.vol > 0 else self.tick
        n = len(self.mids)
        if n > 5:
            ret5 = (mid - self.mids[-6]) / (v * math.sqrt(5.0))
        else:
            ret5 = 0.0
        ret5 = max(-4.0, min(4.0, ret5))

        if n >= 30:
            arr = np.asarray(self.mids[-240:])
            sd = float(arr.std())
            z = (mid - float(arr.mean())) / sd if sd > 1e-9 else 0.0
        else:
            z = 0.0
        z = max(-4.0, min(4.0, z))
        return np.array([1.0, imb, flow, ret5, z])

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            step = int(obs.get("step", 0))
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0))
            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")
            if mid <= 0:
                return orders

            # position change tracking
            if pos != self.last_pos:
                self.steps_since_change = 0
            else:
                self.steps_since_change += 1
            self.last_pos = pos

            # volatility
            if self.mids:
                d1 = abs(mid - self.mids[-1])
                if self.vol is None:
                    self.vol = max(d1, self.tick)
                else:
                    self.vol = 0.97 * self.vol + 0.03 * max(d1, 0.25 * self.tick)
            v = self.vol if self.vol else self.tick

            feats = self._features(obs, mid)

            self.mids.append(mid)
            if len(self.mids) > self.hist_cap:
                self.mids.pop(0)

            # grid (recomputed slowly to stay stable)
            if self.grid is None or step % 200 == 0:
                g = self._nice_grid(mid)
                if self.grid is None or abs(g - self.grid) > 1e-12:
                    self.grid = g
                    self.last_cell = None
            G = self.grid

            # crossing detection
            cell = math.floor(mid / G)
            if self.last_cell is not None and cell != self.last_cell:
                if cell > self.last_cell:
                    self.cross_dir = 1
                    self.cross_level = cell * G
                else:
                    self.cross_dir = -1
                    self.cross_level = (cell + 1) * G
                self.cross_step = step
            self.last_cell = cell

            # rejection component: fade approaches toward nearest level
            L = round(mid / G) * G
            d = (mid - L) / G  # in [-0.5, 0.5]
            n = len(self.mids)
            if n > 5:
                vel = (mid - self.mids[-6]) / (v * math.sqrt(5.0) + 1e-12)
            else:
                vel = 0.0
            prox = math.exp(-abs(d) / 0.12)
            rejection = 0.0
            if vel * d < 0 or abs(d) < 0.02:
                rejection = -math.tanh(0.8 * vel) * prox

            # breakout component: follow confirmed escapes through a level
            breakout = 0.0
            if self.cross_level is not None and self.cross_dir != 0:
                age = step - self.cross_step
                ext = (mid - self.cross_level) * self.cross_dir / G
                if 3 <= age <= 30 and ext > 0.12:
                    strength = min(1.0, (ext - 0.12) / 0.25)
                    decay = math.exp(-(age - 3) / 15.0)
                    breakout = self.cross_dir * strength * decay
                elif ext < -0.05:
                    self.cross_dir = 0  # failed break

            raw = 0.7 * rejection + 1.0 * breakout

            # RLS residualization
            x = feats
            pred = float(self.w @ x)
            res = raw - pred
            Px = self.P @ x
            denom = self.lam + float(x @ Px)
            if denom > 1e-9:
                k = Px / denom
                self.w = self.w + k * res
                self.P = (self.P - np.outer(k, Px)) / self.lam
                tr = float(np.trace(self.P))
                if not np.isfinite(tr) or tr > 1e5:
                    self.P = np.eye(self.nx) * 10.0
                    self.w = np.zeros(self.nx)
            if not np.isfinite(res):
                res = 0.0

            # normalize residual and smooth lightly
            self.res_var = 0.99 * self.res_var + 0.01 * res * res
            rs = res / (math.sqrt(self.res_var) + 1e-6)
            self.res_ema = 0.6 * self.res_ema + 0.4 * rs
            target = int(round(self.max_pos * math.tanh(0.7 * self.res_ema)))
            target = max(-self.max_pos, min(self.max_pos, target))

            diff = target - pos
            have_bid = best_bid is not None and best_bid > 0
            have_ask = best_ask is not None and best_ask > 0

            used = 0
            market_qty = 0
            if abs(diff) >= 4:
                market_qty = min(self.max_qty, int(math.ceil(abs(diff) * 0.4)))
            elif self.steps_since_change >= 2:
                # anti-idle nudge
                if diff != 0:
                    market_qty = abs(diff)
                else:
                    market_qty = 1
            if market_qty > 0:
                if diff > 0:
                    side = "buy"
                elif diff < 0:
                    side = "sell"
                else:
                    side = "sell" if pos > 0 else ("buy" if pos < 0 else
                                                   ("buy" if np.random.rand() < 0.5 else "sell"))
                orders.append({"side": side, "type": "market", "qty": int(market_qty)})
                used += 1

            # passive remainder toward target
            rem = abs(diff) - (market_qty if diff != 0 else 0)
            if rem > 0 and used < self.max_orders:
                q = min(self.max_qty, rem)
                if diff > 0 and have_bid:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rnd(best_bid), "qty": int(q)})
                    used += 1
                elif diff < 0 and have_ask:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rnd(best_ask), "qty": int(q)})
                    used += 1

            # small two-sided passive quotes skewed by inventory, one tick off best
            if used + 2 <= self.max_orders and have_bid and have_ask:
                skew = pos / float(self.max_pos)
                bq = max(1, int(round(3 * (1 - skew))))
                aq = max(1, int(round(3 * (1 + skew))))
                if pos + bq <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rnd(best_bid - self.tick), "qty": bq})
                if pos - aq >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rnd(best_ask + self.tick), "qty": aq})
        except Exception:
            return []
        return orders
