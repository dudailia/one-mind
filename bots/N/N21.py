import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Online signal model (recursive least squares with forgetting)
        self.nf = 4
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.998
        self.h = 3
        self.feat_hist = []
        self.n_upd = 0

        # Market state
        self.var = None
        self.prev_mid = None
        self.ema_mid = None
        self.spread_ema = None

        # Fill / adverse-selection tracking
        self.prev_pos = 0
        self.prev_cash = None
        self.markouts = []
        self.markout_h = 5
        self.edge_ema = 0.0
        self.mult = 1.0

    # ---------- helpers ----------
    def _f(self, x):
        try:
            v = float(x)
        except Exception:
            return None
        if not math.isfinite(v) or v <= 0:
            return None
        return v

    def _levels(self, lvls):
        out = []
        if not lvls:
            return out
        for item in lvls:
            try:
                p = float(item[0])
                q = float(item[1])
            except Exception:
                continue
            if math.isfinite(p) and math.isfinite(q) and p > 0 and q > 0:
                out.append((p, q))
        return out

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 8)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0) or 0)
        pos = int(round(float(obs.get("position", 0) or 0)))
        cash = float(obs.get("cash", 0.0) or 0.0)

        bids = self._levels(obs.get("bids"))
        asks = self._levels(obs.get("asks"))
        bb = bids[0][0] if bids else self._f(obs.get("best_bid"))
        ba = asks[0][0] if asks else self._f(obs.get("best_ask"))

        if bb is None or ba is None or bb >= ba:
            self.prev_pos = pos
            self.prev_cash = cash
            return []

        mid = 0.5 * (bb + ba)
        spread = ba - bb

        # ----- volatility & spread estimates -----
        if self.prev_mid is None or self.var is None:
            self.var = tick * tick
        else:
            d = mid - self.prev_mid
            d = max(-20 * tick - 5 * spread, min(20 * tick + 5 * spread, d))
            self.var = 0.96 * self.var + 0.04 * d * d
        vol = max(math.sqrt(self.var), 0.25 * tick)
        self.spread_ema = spread if self.spread_ema is None else 0.95 * self.spread_ema + 0.05 * spread

        # ----- features -----
        bq = bids[0][1] if bids else 1.0
        aq = asks[0][1] if asks else 1.0
        imb1 = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        sb = 0.0
        sa = 0.0
        for i, (_, q) in enumerate(bids[:5]):
            sb += q / (i + 1.0)
        for i, (_, q) in enumerate(asks[:5]):
            sa += q / (i + 1.0)
        imb5 = (sb - sa) / (sb + sa) if (sb + sa) > 0 else 0.0

        flow = 0.0
        tv = obs.get("trade_volumes") or []
        if len(tv) > 0:
            v = np.asarray(tv, dtype=float)[-50:]
            v = v[np.isfinite(v)]
            if v.size > 0:
                wts = 0.9 ** np.arange(v.size - 1, -1, -1)
                denom = float(np.sum(wts * np.abs(v)))
                if denom > 0:
                    flow = float(np.sum(wts * v)) / denom

        if self.ema_mid is None:
            self.ema_mid = mid
        else:
            self.ema_mid = 0.9 * self.ema_mid + 0.1 * mid
        mom = (mid - self.ema_mid) / (3.0 * vol)
        mom = max(-3.0, min(3.0, mom))

        x = np.array([imb1, imb5, flow, mom], dtype=float)

        # ----- online RLS update (predict h-step mid change in vol units) -----
        self.feat_hist.append((mid, x))
        if len(self.feat_hist) > self.h:
            old_mid, old_x = self.feat_hist.pop(0)
            y = (mid - old_mid) / vol
            y = max(-5.0, min(5.0, y))
            Px = self.P @ old_x
            denom = self.lam + float(old_x @ Px)
            if denom > 1e-9:
                k = Px / denom
                err = y - float(self.w @ old_x)
                self.w = self.w + k * err
                self.P = (self.P - np.outer(k, Px)) / self.lam
                tr = float(np.trace(self.P))
                if (not math.isfinite(tr)) or tr > 1e4 or (not np.all(np.isfinite(self.w))):
                    self.P = np.eye(self.nf) * 10.0
                    if not np.all(np.isfinite(self.w)):
                        self.w = np.zeros(self.nf)
                self.w = np.clip(self.w, -5.0, 5.0)
                self.n_upd += 1

        pred_units = float(self.w @ x)
        pred_units = max(-2.0, min(2.0, pred_units))
        rls_pred = pred_units * vol
        conf = min(1.0, self.n_upd / 400.0)
        prior = 0.3 * imb1 * (spread / 2.0)
        alpha = conf * rls_pred + (1.0 - conf) * prior
        amax = max(spread, 3.0 * vol)
        alpha = max(-amax, min(amax, alpha))

        # ----- fill markouts -> adverse selection adaptation -----
        if self.prev_cash is not None:
            dq = pos - self.prev_pos
            dc = cash - self.prev_cash
            if dq != 0:
                px = -dc / dq
                if math.isfinite(px) and abs(px - mid) < 5 * spread + 10 * tick:
                    self.markouts.append((step + self.markout_h, dq, px))
        if self.markouts:
            keep = []
            for (due, dq, px) in self.markouts:
                if step >= due:
                    e = (mid - px) if dq > 0 else (px - mid)
                    self.edge_ema = 0.95 * self.edge_ema + 0.05 * (e / tick)
                    if self.edge_ema < 0:
                        self.mult = min(3.0, self.mult * 1.02)
                    elif self.edge_ema > 1.0:
                        self.mult = max(0.7, self.mult * 0.99)
                else:
                    keep.append((due, dq, px))
            self.markouts = keep[-200:]

        # ----- fair value with inventory skew -----
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        inv = max(-1.0, min(1.0, inv))
        skew_base = max(spread, 2.0 * vol)
        skew = 0.75 * (inv + inv ** 3) * skew_base
        fair = mid + alpha - skew

        half = self.mult * max(0.5 * tick, 0.3 * self.spread_ema, 0.5 * vol)

        bid_px = math.floor((fair - half) / tick + 1e-6) * tick
        ask_px = math.ceil((fair + half) / tick - 1e-6) * tick
        bid_px = min(bid_px, ba - tick)
        ask_px = max(ask_px, bb + tick)
        if bid_px >= ask_px:
            bid_px = min(bid_px, ask_px - tick)

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        nmax = max(0, self.max_orders)

        # ----- opportunistic taking (strong signal or inventory relief) -----
        take_thr = max(tick, 0.5 * spread) * self.mult
        take_q = max(1, self.max_qty // 2)
        if len(orders) < nmax:
            if fair - ba > take_thr and buy_cap > 0:
                q = min(take_q, buy_cap, self.max_qty)
                orders.append({"side": "buy", "type": "limit", "price": float(self._rp(ba)), "qty": int(q)})
                buy_cap -= q
            elif bb - fair > take_thr and sell_cap > 0:
                q = min(take_q, sell_cap, self.max_qty)
                orders.append({"side": "sell", "type": "limit", "price": float(self._rp(bb)), "qty": int(q)})
                sell_cap -= q

        # ----- passive layered quotes -----
        remaining = nmax - len(orders)
        if remaining <= 0:
            return orders
        L = min(3, max(1, remaining // 2))
        fracs = [1.0, 0.7, 0.5]
        gap = max(tick, round(max(0.5 * spread, vol) / tick) * tick)

        buy_scale = max(0.0, min(1.0, 1.0 - inv))
        sell_scale = max(0.0, min(1.0, 1.0 + inv))

        buy_orders = []
        for i in range(L):
            px = self._rp(bid_px - i * gap)
            q = int(round(self.max_qty * fracs[i] * buy_scale))
            q = min(q, buy_cap, self.max_qty)
            if q >= 1 and px > 0:
                buy_orders.append({"side": "buy", "type": "limit", "price": float(px), "qty": int(q)})
                buy_cap -= q

        sell_orders = []
        for i in range(L):
            px = self._rp(ask_px + i * gap)
            q = int(round(self.max_qty * fracs[i] * sell_scale))
            q = min(q, sell_cap, self.max_qty)
            if q >= 1 and px > 0:
                sell_orders.append({"side": "sell", "type": "limit", "price": float(px), "qty": int(q)})
                sell_cap -= q

        # interleave so top-of-book quotes on both sides are kept first
        i = 0
        while len(orders) < nmax and (i < len(buy_orders) or i < len(sell_orders)):
            if i < len(buy_orders) and len(orders) < nmax:
                orders.append(buy_orders[i])
            if i < len(sell_orders) and len(orders) < nmax:
                orders.append(sell_orders[i])
            i += 1

        # ----- state update -----
        self.prev_mid = mid
        self.prev_pos = pos
        self.prev_cash = cash
        return orders
