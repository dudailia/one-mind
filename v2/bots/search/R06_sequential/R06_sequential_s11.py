# Strategy: Volume-profile auction trader that builds a decaying session volume-at-price histogram from observed trades, rides momentum through low-volume price nodes toward the next high-volume node, and mean-reverts to the node center when price sits inside a high-volume node.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.prof = {}
        self.w = 1.0
        self.decay = 0.995
        self.prev_p = []
        self.prev_v = []
        self.mids = []
        self.last_pos = None
        self.idle = 0
        self.tgt = 0.0
        self.R = 30
        k = np.array([1, 2, 3, 4, 3, 2, 1], dtype=float)
        self.kern = k / k.sum()

    def _new_trades(self, p, v):
        m = len(self.prev_p)
        n = len(p)
        if m == 0:
            return p, v
        for s in range(0, m + 1):
            ov = m - s
            if ov > n:
                continue
            if ov == 0:
                return p, v
            if self.prev_p[s:] == p[:ov] and self.prev_v[s:] == v[:ov]:
                return p[ov:], v[ov:]
        return p, v

    def _update_profile(self, obs):
        p = list(obs.get("trade_prices", []) or [])
        v = list(obs.get("trade_volumes", []) or [])
        L = min(len(p), len(v))
        p, v = p[:L], v[:L]
        np_, nv = self._new_trades(p, v)
        for price, vol in zip(np_, nv):
            try:
                if not math.isfinite(price) or price <= 0:
                    continue
                k = int(round(price / self.tick))
                self.prof[k] = self.prof.get(k, 0.0) + abs(float(vol)) * self.w
            except Exception:
                continue
        self.prev_p, self.prev_v = p, v
        self.w /= self.decay
        if self.w > 1e6:
            inv = 1.0 / self.w
            newp = {}
            for k, val in self.prof.items():
                nvv = val * inv
                if nvv > 1e-4:
                    newp[k] = nvv
            self.prof = newp
            self.w = 1.0

    def on_tick(self, obs: dict) -> list:
        tick = self.tick
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        try:
            bb = float(bb)
            ba = float(ba)
        except Exception:
            bb, ba = float("nan"), float("nan")
        if not math.isfinite(mid) or mid <= 0:
            if math.isfinite(bb) and math.isfinite(ba) and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        if not (math.isfinite(bb) and math.isfinite(ba)) or bb <= 0 or ba <= 0 or ba <= bb:
            bb = mid - tick
            ba = mid + tick

        self._update_profile(obs)
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # volatility (ticks per step)
        if len(self.mids) > 5:
            d = np.diff(np.array(self.mids[-51:])) / tick
            vol = float(np.std(d)) + 0.3
        else:
            vol = 1.0
        if len(self.mids) > 6:
            mom_z = (mid - self.mids[-6]) / tick / (vol * math.sqrt(5.0))
        else:
            mom_z = 0.0

        R = self.R
        c = int(round(mid / tick))
        arr = np.array([self.prof.get(k, 0.0) for k in range(c - R - 3, c + R + 4)], dtype=float)
        sm = np.convolve(arr, self.kern, mode="valid")  # length 2R+1
        total = float(sm.sum())
        new_t = 0.0
        if total > 1e-9 and len(sm) == 2 * R + 1:
            dens = sm / (sm.mean() + 1e-12)
            d0 = float(dens[R])
            # LVN component: ride momentum toward next high-volume node
            peaks_up = [i for i in range(R + 1, 2 * R) if sm[i] >= sm[i - 1] and sm[i] >= sm[i + 1] and dens[i] > 1.2]
            peaks_dn = [i for i in range(1, R) if sm[i] >= sm[i - 1] and sm[i] >= sm[i + 1] and dens[i] > 1.2]
            if abs(mom_z) > 0.3:
                ddir = 1.0 if mom_z > 0 else -1.0
            else:
                up_d = (peaks_up[0] - R) if peaks_up else 99
                dn_d = (R - peaks_dn[-1]) if peaks_dn else 99
                if up_d < dn_d:
                    ddir = 1.0
                elif dn_d < up_d:
                    ddir = -1.0
                else:
                    ddir = 0.0
            # is there an HVN ahead to travel to?
            ahead = (peaks_up if ddir > 0 else peaks_dn) if ddir != 0 else []
            room = 1.0 if ahead else 0.5
            strength = min(1.0, 0.5 + 0.5 * abs(mom_z))
            t_lvn = ddir * room * strength * 0.85 * self.maxpos

            # HVN component: revert to node center
            lo, hi = R - 5, R + 6
            seg = sm[lo:hi]
            ssum = float(seg.sum())
            if ssum > 1e-12:
                center = float(np.dot(np.arange(lo, hi), seg) / ssum) - R
            else:
                center = 0.0
            off = (mid / tick - c) - center
            t_hvn = -max(-1.0, min(1.0, off / max(2.0, 1.5 * vol))) * 0.7 * self.maxpos

            alpha = max(0.0, min(1.0, (d0 - 0.6) / 0.7))
            new_t = (1.0 - alpha) * t_lvn + alpha * t_hvn
        else:
            new_t = 0.0

        self.tgt = 0.65 * self.tgt + 0.35 * new_t
        tgt = max(-self.maxpos, min(self.maxpos, self.tgt))
        gap = tgt - pos

        orders = []
        buy_room = self.maxpos - pos
        sell_room = self.maxpos + pos

        # aggressive catch-up for large gaps
        if abs(gap) > 25:
            q = int(min(self.maxq, abs(gap) - 15))
            if gap > 0 and q > 0 and buy_room > 0:
                q = min(q, buy_room)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_room -= q
            elif gap < 0 and q > 0 and sell_room > 0:
                q = min(q, sell_room)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_room -= q
        elif self.idle >= 2:
            # force activity: small market order toward target (or flatten)
            if abs(gap) >= 1:
                sgn = 1 if gap > 0 else -1
            elif pos != 0:
                sgn = -1 if pos > 0 else 1
            else:
                sgn = 1 if np.random.rand() < 0.5 else -1
            q = 2
            if sgn > 0 and buy_room >= q:
                orders.append({"side": "buy", "type": "market", "qty": q})
                buy_room -= q
            elif sgn < 0 and sell_room >= q:
                orders.append({"side": "sell", "type": "market", "qty": q})
                sell_room -= q

        # passive skewed quotes at/inside the touch
        spread_t = int(round((ba - bb) / tick))
        bid_px = bb
        ask_px = ba
        if spread_t >= 3:
            if gap > 3:
                bid_px = bb + tick
            elif gap < -3:
                ask_px = ba - tick
        bq = int(max(1, min(self.maxq, round(3 + gap / 5.0))))
        aq = int(max(1, min(self.maxq, round(3 - gap / 5.0))))
        bq = min(bq, buy_room)
        aq = min(aq, sell_room)
        if bq > 0 and len(orders) < self.maxo:
            orders.append({"side": "buy", "type": "limit", "price": round(bid_px, 2), "qty": int(bq)})
        if aq > 0 and len(orders) < self.maxo:
            orders.append({"side": "sell", "type": "limit", "price": round(ask_px, 2), "qty": int(aq)})
        return orders
