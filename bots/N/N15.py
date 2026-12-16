import math
import numpy as np


def _num(x, default=None):
    try:
        v = float(x)
        if math.isfinite(v):
            return v
    except Exception:
        pass
    return default


class Strategy:
    def __init__(self, params: dict):
        p = params if isinstance(params, dict) else {}
        t = _num(p.get("tick_size"), 0.01)
        self.tick = t if (t is not None and t > 0) else 0.01
        self.max_pos = max(1, int(_num(p.get("max_position"), 100) or 100))
        self.max_qty = max(1, int(_num(p.get("max_order_qty"), 10) or 10))
        self.max_orders = max(1, int(_num(p.get("max_orders_per_tick"), 10) or 10))

        # volatility state
        self.prev_mid = None
        self.var = None
        self.n = 0
        self.cooldown = 0

        # online RLS alpha model: next mid change (in vol units) on
        # [top imbalance, depth imbalance, trade-flow imbalance, last return]
        self.theta_prior = np.array([0.25, 0.10, 0.10, 0.0])
        self.theta = self.theta_prior.copy()
        self.P = np.eye(4) * 0.5
        self.lam = 0.998
        self.x_prev = None
        self.vol_prev = None
        self.n_upd = 0

        # fill markout tracking for adaptive spread
        self.prev_pos = None
        self.prev_cash = None
        self.pending = []
        self.mo_ema = 0.2
        self.spread_mult = 1.0

    # ---------------------------------------------------------------- helpers
    def _levels(self, raw):
        out = []
        if not raw:
            return out
        try:
            for lv in raw:
                try:
                    p = _num(lv[0])
                    q = _num(lv[1])
                except Exception:
                    continue
                if p is not None and q is not None and p > 0 and q > 0:
                    out.append((p, q))
        except Exception:
            return out
        return out

    def _fl(self, px):
        return round(math.floor(px / self.tick + 1e-6) * self.tick, 8)

    def _cl(self, px):
        return round(math.ceil(px / self.tick - 1e-6) * self.tick, 8)

    def _order(self, side, price, qty):
        return {"side": side, "type": "limit", "price": float(price), "qty": int(qty)}

    # ---------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(_num(obs.get("step"), 0) or 0)
        pos = int(round(_num(obs.get("position"), 0) or 0))
        cash = _num(obs.get("cash"), None)

        bids = self._levels(obs.get("bids"))
        asks = self._levels(obs.get("asks"))
        bb = _num(obs.get("best_bid"))
        ba = _num(obs.get("best_ask"))
        if bb is None or bb <= 0:
            bb = bids[0][0] if bids else None
        if ba is None or ba <= 0:
            ba = asks[0][0] if asks else None
        valid = bb is not None and ba is not None and ba > bb

        mid = _num(obs.get("mid"))
        if mid is None or mid <= 0:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif bb is not None:
                mid = bb
            elif ba is not None:
                mid = ba
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []

        spread = (ba - bb) if valid else 2 * tick

        # ---------------- volatility (EWMA of mid changes, jump-robust)
        if self.var is None:
            self.var = max(tick, 0.5 * spread) ** 2
        d = 0.0
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            sd = math.sqrt(self.var)
            if sd > 0 and abs(d) > 6 * sd and abs(d) > 2 * tick:
                self.cooldown = 5
            dc = max(-6 * sd, min(6 * sd, d)) if sd > 0 else d
            a = max(0.02, 1.0 / (self.n + 2))
            self.var = (1 - a) * self.var + a * dc * dc
        self.n += 1
        vol = max(math.sqrt(self.var), 0.5 * tick)

        # ---------------- RLS update with realized move
        if self.x_prev is not None and self.vol_prev is not None and self.vol_prev > 0:
            y = max(-4.0, min(4.0, d / self.vol_prev))
            x = self.x_prev
            Px = self.P.dot(x)
            denom = self.lam + float(x.dot(Px))
            if denom > 1e-12:
                k = Px / denom
                err = y - float(self.theta.dot(x))
                self.theta = np.clip(self.theta + k * err, -2.0, 2.0)
                self.P = (self.P - np.outer(k, Px)) / self.lam
                tr = float(np.trace(self.P))
                if (not math.isfinite(tr)) or tr > 1e4 or tr < 1e-8:
                    self.P = np.eye(4) * 0.5
                if not np.all(np.isfinite(self.theta)):
                    self.theta = self.theta_prior.copy()
                self.n_upd += 1

        # ---------------- features
        imb_top = 0.0
        if bids and asks:
            qb, qa = bids[0][1], asks[0][1]
            if qb + qa > 0:
                imb_top = (qb - qa) / (qb + qa)
        w_lv = (1.0, 0.7, 0.5, 0.35, 0.25)
        sb = sum(w_lv[i] * bids[i][1] for i in range(min(5, len(bids))))
        sa = sum(w_lv[i] * asks[i][1] for i in range(min(5, len(asks))))
        depth = (sb - sa) / (sb + sa) if (sb + sa) > 0 else 0.0

        flow = 0.0
        tv = obs.get("trade_volumes") or []
        try:
            vals = [_num(v, 0.0) for v in tv][-50:]
            if vals:
                nv = len(vals)
                num = 0.0
                den = 0.0
                for i, v in enumerate(vals):
                    w = 0.9 ** (nv - 1 - i)
                    num += w * v
                    den += w * abs(v)
                if den > 0:
                    flow = num / den
        except Exception:
            flow = 0.0

        r_last = max(-4.0, min(4.0, d / vol))
        x = np.array([imb_top, depth, flow, r_last], dtype=float)
        pred = max(-2.0, min(2.0, float(self.theta.dot(x)))) * vol

        # ---------------- markout-based spread adaptation
        if self.prev_pos is not None and cash is not None and self.prev_cash is not None:
            dp = pos - self.prev_pos
            if dp != 0:
                px = -(cash - self.prev_cash) / dp
                if math.isfinite(px) and abs(px - mid) < 20 * vol + 5 * spread:
                    self.pending.append((step, dp, px))
        keep = []
        for (s, dp, px) in self.pending:
            if step - s >= 5:
                mo = (mid - px) * (1.0 if dp > 0 else -1.0) / vol
                mo = max(-10.0, min(10.0, mo))
                self.mo_ema = 0.93 * self.mo_ema + 0.07 * mo
                if self.mo_ema < 0.05:
                    self.spread_mult = min(4.0, self.spread_mult * 1.02)
                elif self.mo_ema > 0.5:
                    self.spread_mult = max(0.5, self.spread_mult * 0.99)
            else:
                keep.append((s, dp, px))
        self.pending = keep[-100:]

        # save state for next tick
        self.prev_mid = mid
        self.prev_pos = pos
        self.prev_cash = cash
        self.x_prev = x
        self.vol_prev = vol
        in_cooldown = self.cooldown > 0
        if self.cooldown > 0:
            self.cooldown -= 1

        if not valid:
            return []

        # ---------------- quoting
        inv = pos / float(self.max_pos)
        mult = self.spread_mult * (2.0 if in_cooldown else 1.0)
        half = max(tick, mult * 0.9 * vol)
        fair = mid + pred
        res = fair - inv * (1.5 * half + 0.5 * vol)

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        orders = []

        # opportunistic taking when the learned edge clearly exceeds cost
        if self.n_upd >= 200 and not in_cooldown:
            margin = 0.5 * vol + 0.5 * tick
            if res - ba > margin and buy_cap > 0:
                q = min(self.max_qty, buy_cap, int(asks[0][1]) if asks else self.max_qty)
                if q > 0:
                    orders.append(self._order("buy", self._cl(ba), q))
                    buy_cap -= q
            elif bb - res > margin and sell_cap > 0:
                q = min(self.max_qty, sell_cap, int(bids[0][1]) if bids else self.max_qty)
                if q > 0:
                    orders.append(self._order("sell", self._fl(bb), q))
                    sell_cap -= q

        # emergency inventory reduction near the limit
        hard = 0.9 * self.max_pos
        target = int(0.75 * self.max_pos)
        if pos > hard and sell_cap > 0:
            q = min(self.max_qty, sell_cap, max(1, pos - target))
            orders.append(self._order("sell", self._fl(bb), q))
            sell_cap -= q
        elif pos < -hard and buy_cap > 0:
            q = min(self.max_qty, buy_cap, max(1, -pos - target))
            orders.append(self._order("buy", self._cl(ba), q))
            buy_cap -= q

        # passive layered quotes (penny the touch at most, never cross)
        bid_px = min(res - half, bb + tick, ba - tick)
        ask_px = max(res + half, ba - tick, bb + tick)
        bid_px = self._fl(bid_px)
        ask_px = self._cl(ask_px)
        if ask_px <= bid_px:
            ask_px = self._cl(bid_px + tick)

        step_px = max(tick, self._fl(0.6 * half))
        buy_scale = min(1.0, max(0.0, 1.0 - inv))
        sell_scale = min(1.0, max(0.0, 1.0 + inv))

        for i in range(3):
            if len(orders) < self.max_orders and buy_cap > 0:
                q = min(self.max_qty, buy_cap, int(round(self.max_qty * buy_scale)))
                px = self._fl(bid_px - i * step_px)
                if q > 0 and px > 0:
                    orders.append(self._order("buy", px, q))
                    buy_cap -= q
            if len(orders) < self.max_orders and sell_cap > 0:
                q = min(self.max_qty, sell_cap, int(round(self.max_qty * sell_scale)))
                px = self._cl(ask_px + i * step_px)
                if q > 0 and px > 0:
                    orders.append(self._order("sell", px, q))
                    sell_cap -= q

        return orders[: self.max_orders]
