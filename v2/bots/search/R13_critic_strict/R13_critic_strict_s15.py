# Strategy: Quote-asymmetry trader that splits each mid move into the part caused by one-sided spread widening (a quote pulled away, expected to refill and revert, so it fades) and the part caused by one-sided spread narrowing (a quote improved aggressively, likely informed, so it follows), smooths both over ~6-10 steps, residualizes the result online by RLS against book imbalance, signed flow, the 5-step return and the 240-step z-score, and trades a volatility-normalized target position with passive quotes plus market orders on large gaps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bid = None
        self.prev_ask = None
        self.ema_w = 0.0      # widening-driven mid moves (fade)
        self.ema_n = 0.0      # narrowing-driven mid moves (follow)
        self.ema_absdm = 0.0  # scale of mid moves
        self.a_w = 0.12
        self.a_n = 0.18

        self.mids = []
        self.win = 240

        # RLS residualization
        self.k = 5
        self.theta = np.zeros(self.k)
        self.P = np.eye(self.k) * 10.0
        self.lam = 0.995
        self.res_var = 1e-4
        self.res_mean = 0.0

        self.target_s = 0.0
        self.last_pos = 0
        self.idle = 0
        self.n = 0

    def _features(self, obs, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        vols = obs.get("trade_volumes") or []
        recent = vols[-10:]
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0

        ret5 = 0.0
        if len(self.mids) > 5 and self.mids[-6] > 0:
            ret5 = (mid / self.mids[-6] - 1.0) * 100.0

        z = 0.0
        if len(self.mids) >= 30:
            arr = np.asarray(self.mids[-self.win:])
            sd = arr.std()
            if sd > 1e-9:
                z = (mid - arr.mean()) / sd
        return np.array([1.0, imb, flow, ret5, max(-4.0, min(4.0, z))])

    def on_tick(self, obs: dict) -> list:
        self.n += 1
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        mid = obs.get("mid")
        if bid is None or ask is None or mid is None:
            return []
        try:
            bid = float(bid); ask = float(ask); mid = float(mid)
        except Exception:
            return []
        if not (math.isfinite(bid) and math.isfinite(ask) and math.isfinite(mid)) or ask <= bid or mid <= 0:
            return []

        # --- quote asymmetry decomposition ---
        if self.prev_bid is not None:
            db = bid - self.prev_bid
            da = ask - self.prev_ask
            dm = 0.5 * (db + da)
            ds = da - db
            w = dm if ds > 1e-9 else 0.0
            nn = dm if ds < -1e-9 else 0.0
            self.ema_w += self.a_w * (w - self.ema_w)
            self.ema_n += self.a_n * (nn - self.ema_n)
            self.ema_absdm += 0.05 * (abs(dm) - self.ema_absdm)
        self.prev_bid = bid
        self.prev_ask = ask

        x = self._features(obs, mid)
        self.mids.append(mid)
        if len(self.mids) > self.win + 10:
            self.mids = self.mids[-self.win:]

        scale = max(self.ema_absdm, 0.25 * self.tick)
        raw = (self.ema_n - self.ema_w) / scale

        # --- RLS residualization ---
        pred = float(self.theta @ x)
        res = raw - pred
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        if denom > 1e-12:
            g = Px / denom
            self.theta = self.theta + g * res
            self.P = (self.P - np.outer(g, Px)) / self.lam
            tr = np.trace(self.P)
            if not np.isfinite(tr) or tr > 1e6:
                self.P = np.eye(self.k) * 10.0
        if not np.all(np.isfinite(self.theta)):
            self.theta = np.zeros(self.k)

        self.res_mean += 0.02 * (res - self.res_mean)
        self.res_var += 0.02 * ((res - self.res_mean) ** 2 - self.res_var)
        zs = res / math.sqrt(max(self.res_var, 1e-8))
        zs = max(-3.0, min(3.0, zs))

        if self.n < 20:
            zs = 0.0

        tgt = 35.0 * zs
        self.target_s += 0.5 * (tgt - self.target_s)
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

        # --- execution ---
        orders = []
        gap = target - pos
        spread = ask - bid

        def mk(side, q):
            q = int(min(self.max_qty, max(1, q)))
            return {"side": side, "type": "market", "qty": q}

        def lim(side, price, q):
            q = int(min(self.max_qty, max(1, q)))
            return {"side": side, "type": "limit", "price": round(price, 2), "qty": q}

        if abs(gap) >= 4 or (abs(gap) >= 1 and self.idle >= 2):
            side = "buy" if gap > 0 else "sell"
            orders.append(mk(side, abs(gap)))
            rem = abs(gap) - self.max_qty
            if rem > 0:
                if side == "buy":
                    orders.append(lim("buy", bid, rem))
                else:
                    orders.append(lim("sell", ask, rem))
        elif abs(gap) >= 1:
            improve = self.tick if spread > 1.5 * self.tick else 0.0
            if gap > 0:
                orders.append(lim("buy", bid + improve, gap))
            else:
                orders.append(lim("sell", ask - improve, -gap))
        else:
            # keep active: small nudge toward signal direction or toward flat
            if self.idle >= 2:
                if abs(zs) > 0.2:
                    side = "buy" if zs > 0 else "sell"
                elif pos != 0:
                    side = "sell" if pos > 0 else "buy"
                else:
                    side = "buy" if np.random.rand() < 0.5 else "sell"
                if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                    orders.append(mk(side, 1))
            else:
                # light two-sided passive quotes to pick up flow
                if pos < self.max_pos:
                    orders.append(lim("buy", bid, 1))
                if pos > -self.max_pos:
                    orders.append(lim("sell", ask, 1))

        return orders[: self.max_orders]
