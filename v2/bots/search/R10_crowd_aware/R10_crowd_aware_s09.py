# Strategy: Trades the residual of a rolling Kyle-lambda price-impact model: it estimates how far the mid should have moved given signed order flow, and positions in the direction of the unexplained part of the move (hidden absorption or liquidity withdrawal), rather than following raw price, reverting to an average, or quoting both sides.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_n = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.prev_mid = None

        # Price-impact regression state (EWMA of flow^2 and flow*dmid)
        self.sff = 0.0
        self.sfd = 0.0
        self.b_lam = 0.02

        # Residual state
        self.ema_e = 0.0
        self.var_e = 0.0
        self.a_sig = 0.15
        self.b_var = 0.03
        self.n_obs = 0

        # Reference price estimate (approximate exchange band anchor)
        self.ref_sums = []
        self.ref_cnts = []
        self.ref_window = 300

        # Activity tracking
        self.last_pos = 0
        self.idle = 0
        self.nudge_dir = 1

    # ---------- helpers ----------
    def _new_trades(self, cur):
        prev = self.prev_trades
        lp = len(prev)
        if lp == 0:
            return cur
        for s in range(lp + 1):
            tail = prev[s:]
            lt = len(tail)
            if lt == 0:
                return cur
            if lt <= len(cur) and cur[:lt] == tail:
                return cur[lt:]
        return cur

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_band(self, p, ref):
        if ref is None or ref <= 0:
            return p
        lo = ref * 0.951
        hi = ref * 1.049
        return min(max(p, lo), hi)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(obs.get("best_bid") or (bids[0][0] if bids else mid))
        ba = float(obs.get("best_ask") or (asks[0][0] if asks else mid))
        if not (mid > 0) or not math.isfinite(mid):
            return []
        if not (bb > 0) or not math.isfinite(bb):
            bb = mid - self.tick
        if not (ba > 0) or not math.isfinite(ba):
            ba = mid + self.tick
        spread = ba - bb

        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        n = min(len(tp), len(tv))
        cur = [(float(tp[i]), float(tv[i])) for i in range(n)]
        new = self._new_trades(cur)
        self.prev_trades = cur

        flow = 0.0
        psum = 0.0
        for p, v in new:
            flow += v
            psum += p
        self.ref_sums.append(psum)
        self.ref_cnts.append(len(new))
        if len(self.ref_sums) > self.ref_window:
            self.ref_sums.pop(0)
            self.ref_cnts.pop(0)
        tc = sum(self.ref_cnts)
        ref = (sum(self.ref_sums) / tc) if tc > 0 else mid

        # ----- impact model update -----
        z = 0.0
        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            b = self.b_lam
            self.sff = (1 - b) * self.sff + b * flow * flow
            self.sfd = (1 - b) * self.sfd + b * flow * dm
            lam = self.sfd / self.sff if self.sff > 1e-12 else 0.0
            if lam < 0:
                lam = 0.0
            e = dm - lam * flow
            self.ema_e = (1 - self.a_sig) * self.ema_e + self.a_sig * e
            self.var_e = (1 - self.b_var) * self.var_e + self.b_var * e * e
            self.n_obs += 1
            if self.n_obs >= 15 and self.var_e > 1e-14:
                sd = math.sqrt(self.var_e) * math.sqrt(self.a_sig / (2 - self.a_sig))
                if sd > 0:
                    z = self.ema_e / sd
        self.prev_mid = mid

        if not math.isfinite(z):
            z = 0.0
        zc = max(-2.5, min(2.5, z))
        if abs(zc) < 0.25:
            zc = 0.0
        target = int(round(zc / 2.5 * self.max_pos))

        # Band awareness: don't extend toward a band edge
        if ref > 0:
            dev = (mid - ref) / ref
            if dev > 0.04 and target > pos:
                target = pos
            if dev < -0.04 and target < pos:
                target = pos

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        orders = []

        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            q = abs(diff)
            if q >= 20 or self.idle >= 2:
                mq = min(self.max_q, q)
                orders.append({"side": side, "type": "market", "qty": int(mq)})
                q -= mq
            if q > 0:
                if side == "buy":
                    px = bb + self.tick if spread > 2.5 * self.tick else bb
                else:
                    px = ba - self.tick if spread > 2.5 * self.tick else ba
                px = self._round_px(self._clip_band(px, ref))
                nslots = min(3, self.max_n - len(orders))
                for _ in range(nslots):
                    if q <= 0:
                        break
                    lq = min(self.max_q, q)
                    orders.append({"side": side, "type": "limit", "price": px, "qty": int(lq)})
                    q -= lq
        elif self.idle >= 2:
            # Stay active: nudge in the direction of the residual signal
            d = 1 if z > 0 else (-1 if z < 0 else self.nudge_dir)
            if pos + 2 * d > self.max_pos or pos + 2 * d < -self.max_pos:
                d = -d
            self.nudge_dir = -d
            orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 2})

        return orders[: self.max_n]
