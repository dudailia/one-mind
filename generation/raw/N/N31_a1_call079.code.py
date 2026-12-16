import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        params = params or {}
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100) or 100)
        self.max_qty = int(params.get("max_order_qty", 10) or 10)
        self.max_orders = int(params.get("max_orders_per_tick", 10) or 10)

        # Online short-horizon return predictor (recursive least squares)
        self.H = 5
        self.lam = 0.998
        self.theta = None
        self.P = None
        self.P0 = None
        self.th_lim = None
        self.n_upd = 0
        self.hist = []

        # Market state estimates
        self.last_mid = None
        self.var = None
        self.spread_ema = None
        self.ema_f = None
        self.ema_s = None

        # Fill / markout tracking
        self.prev_pos = 0
        self.prev_cash = None
        self.pending = []
        self.net_ema = 0.0
        self.n_fills = 0
        self.last_bid_px = None
        self.last_ask_px = None

    # ------------------------------------------------------------------ utils
    def _num(self, v):
        try:
            x = float(v)
        except Exception:
            return None
        if not math.isfinite(x) or x <= 0:
            return None
        return x

    def _px(self, t):
        return round(t * self.tick, 8)

    def _init_model(self, spread_t):
        s0 = max(1.0, spread_t)
        self.theta = np.array([0.8, 0.25 * s0, 0.35 * s0, 0.1])
        self.P0 = np.diag([0.2, 2.0, 2.0, 0.2])
        self.P = self.P0.copy()
        lim_s = 5.0 * s0 + 5.0
        self.th_lim = np.array([3.0, lim_s, lim_s, 3.0])

    # ---------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0) or 0)
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])
        tps = list(obs.get("trade_prices") or [])
        tvs = list(obs.get("trade_volumes") or [])

        # ---------------- book sanitation
        bb = self._num(obs.get("best_bid"))
        ba = self._num(obs.get("best_ask"))
        if bb is None and bids:
            bb = self._num(bids[0][0])
        if ba is None and asks:
            ba = self._num(asks[0][0])
        mid = self._num(obs.get("mid"))
        if mid is None:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif tps:
                mid = self._num(tps[-1])
            if mid is None:
                mid = self.last_mid
        if mid is None:
            return []
        if bb is None:
            bb = mid - tick
        if ba is None:
            ba = mid + tick
        if ba <= bb:
            bb = math.floor(mid / tick - 1e-9) * tick
            ba = bb + tick
        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))
        if ba_t <= bb_t:
            ba_t = bb_t + 1
        spread = max((ba_t - bb_t) * tick, tick)
        spread_t = spread / tick

        # ---------------- fill detection & markout accounting
        if self.prev_cash is not None:
            dpos = pos - self.prev_pos
            if dpos != 0:
                px = -(cash - self.prev_cash) / dpos
                if (not math.isfinite(px)) or abs(px - mid) > 5 * spread + 20 * tick:
                    px = (self.last_bid_px if dpos > 0 else self.last_ask_px) or mid
                self.pending.append((step, 1 if dpos > 0 else -1, px))
        self.prev_cash = cash
        self.prev_pos = pos
        keep = []
        for (s, sd, px) in self.pending:
            if step - s >= 10:
                net = sd * (mid - px) / tick
                net = max(-20.0, min(20.0, net))
                if self.n_fills == 0:
                    self.net_ema = net
                else:
                    self.net_ema = 0.95 * self.net_ema + 0.05 * net
                self.n_fills += 1
            else:
                keep.append((s, sd, px))
        self.pending = keep[-200:]

        # ---------------- volatility / spread / trend
        if self.last_mid is not None:
            d = mid - self.last_mid
            d2 = min(d * d, (50 * tick) ** 2)
            self.var = d2 if self.var is None else 0.97 * self.var + 0.03 * d2
        self.last_mid = mid
        sigma = math.sqrt(self.var) if self.var else tick
        sigma = max(sigma, 0.25 * tick)
        sig_t = sigma / tick
        self.spread_ema = spread if self.spread_ema is None else 0.95 * self.spread_ema + 0.05 * spread
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (2.0 / 6.0) * (mid - self.ema_f)
            self.ema_s += (2.0 / 31.0) * (mid - self.ema_s)
        mom = self.ema_f - self.ema_s

        # ---------------- features
        ws = (1.0, 0.6, 0.36, 0.22, 0.13)
        wb = 0.0
        wa = 0.0
        for i, lvl in enumerate(bids[:5]):
            q = float(lvl[1])
            if q > 0:
                wb += ws[i] * q
        for i, lvl in enumerate(asks[:5]):
            q = float(lvl[1])
            if q > 0:
                wa += ws[i] * q
        qb0 = float(bids[0][1]) if bids else 0.0
        qa0 = float(asks[0][1]) if asks else 0.0
        bbp = bb_t * tick
        bap = ba_t * tick
        if qb0 > 0 and qa0 > 0:
            micro = (bbp * qa0 + bap * qb0) / (qb0 + qa0)
        else:
            micro = mid
        imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        n = min(len(tvs), len(tps))
        num = 0.0
        den = 0.0
        w = 1.0
        for i in range(n - 1, -1, -1):
            v = float(tvs[i])
            if not math.isfinite(v):
                continue
            num += w * v
            den += w * abs(v)
            w *= 0.9
            if w < 0.01:
                break
        flow = num / den if den > 0 else 0.0

        x = np.array([(micro - mid) / tick, imb, flow, mom / tick], dtype=float)
        x = np.clip(np.nan_to_num(x), -50.0, 50.0)

        # ---------------- online model update
        if self.theta is None:
            self._init_model(spread_t)
        self.hist.append((x, mid))
        if len(self.hist) > self.H:
            x0, m0 = self.hist.pop(0)
            y = (mid - m0) / tick
            lim = 6.0 * sig_t * math.sqrt(self.H) + 3.0
            y = max(-lim, min(lim, y))
            Px = self.P @ x0
            denom = self.lam + float(x0 @ Px)
            if denom > 1e-12:
                k = Px / denom
                err = y - float(self.theta @ x0)
                th = self.theta + k * err
                P = (self.P - np.outer(k, Px)) / self.lam
                P = 0.5 * (P + P.T)
                if np.all(np.isfinite(th)) and np.all(np.isfinite(P)) and np.trace(P) < 1e3:
                    self.theta = np.clip(th, -self.th_lim, self.th_lim)
                    self.P = P
                else:
                    self.P = self.P0.copy()
                self.n_upd += 1

        pred_t = float(self.theta @ x)
        if not math.isfinite(pred_t):
            pred_t = 0.0
        plim = 1.5 * spread_t + 2.0 * sig_t
        pred_t = max(-plim, min(plim, pred_t))
        if self.n_upd < 50:
            pred_t *= 0.5
        fair = mid + pred_t * tick

        # ---------------- reservation price & spread
        inv = pos / float(self.max_pos)
        skew = inv * (max(spread, 2 * tick) + 2.0 * sigma)
        res = fair - skew

        mult = 1.0
        if self.n_fills >= 10:
            mult = max(0.8, min(3.0, 1.0 - 0.25 * self.net_ema))
        h = max(0.5 * tick, 0.35 * self.spread_ema, 0.7 * sigma) * mult

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        orders = []

        bid_ceiling_t = min(bb_t + 1, ba_t - 1)
        ask_floor_t = max(ba_t - 1, bb_t + 1)

        # ---------------- aggressive actions
        took_buy = False
        took_sell = False
        take_edge = max(tick, 0.25 * spread) * mult
        if self.n_upd >= 100:
            if res - bap > take_edge and pred_t > 0 and buy_cap > 0:
                q = min(self.max_qty, buy_cap, int(qa0) if qa0 > 0 else self.max_qty)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._px(ba_t), "qty": int(q)})
                    buy_cap -= q
                    took_buy = True
            elif bbp - res > take_edge and pred_t < 0 and sell_cap > 0:
                q = min(self.max_qty, sell_cap, int(qb0) if qb0 > 0 else self.max_qty)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._px(bb_t), "qty": int(q)})
                    sell_cap -= q
                    took_sell = True

        # emergency inventory reduction when signal runs against a near-full position
        if not took_sell and not took_buy:
            if inv > 0.9 and pred_t < -0.5 * spread_t and sell_cap > 0:
                q = min(self.max_qty, sell_cap, pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._px(bb_t), "qty": int(q)})
                    sell_cap -= q
                    took_sell = True
            elif inv < -0.9 and pred_t > 0.5 * spread_t and buy_cap > 0:
                q = min(self.max_qty, buy_cap, -pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._px(ba_t), "qty": int(q)})
                    buy_cap -= q
                    took_buy = True

        if took_buy:
            ask_floor_t = max(ask_floor_t, ba_t + 1)
        if took_sell:
            bid_ceiling_t = min(bid_ceiling_t, bb_t - 1)

        # ---------------- passive quotes
        bid_t = int(math.floor((res - h) / tick + 0.4))
        ask_t = int(math.ceil((res + h) / tick - 0.4))
        bid_t = min(bid_t, bid_ceiling_t)
        ask_t = max(ask_t, ask_floor_t)
        if bid_t >= ask_t:
            c = int(round(res / tick))
            bid_t = min(c - 1, bid_ceiling_t)
            ask_t = max(c + 1, ask_floor_t)

        gap_t = max(1, int(round(max(0.5 * self.spread_ema, sigma) / tick)))
        buy_scale = max(0.0, min(1.0, 1.0 - inv))
        sell_scale = max(0.0, min(1.0, 1.0 + inv))
        levels = 3

        bid_orders = []
        ask_orders = []
        for i in range(levels):
            bt = bid_t - i * gap_t
            if buy_cap > 0 and bt >= 1:
                q = int(round(self.max_qty * buy_scale))
                q = min(q, self.max_qty, buy_cap)
                if q > 0:
                    bid_orders.append({"side": "buy", "type": "limit", "price": self._px(bt), "qty": int(q)})
                    buy_cap -= q
            at = ask_t + i * gap_t
            if sell_cap > 0 and at >= 1:
                q = int(round(self.max_qty * sell_scale))
                q = min(q, self.max_qty, sell_cap)
                if q > 0:
                    ask_orders.append({"side": "sell", "type": "limit", "price": self._px(at), "qty": int(q)})
                    sell_cap -= q

        # interleave so the best levels survive any truncation
        for i in range(levels):
            if i < len(bid_orders):
                orders.append(bid_orders[i])
            if i < len(ask_orders):
                orders.append(ask_orders[i])

        self.last_bid_px = bid_orders[0]["price"] if bid_orders else None
        self.last_ask_px = ask_orders[0]["price"] if ask_orders else None

        return orders[: self.max_orders]
