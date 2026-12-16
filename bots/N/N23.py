import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        p = params or {}
        self.tick = float(p.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(p.get("max_position", 100))
        self.max_qty = max(1, int(p.get("max_order_qty", 10)))
        self.max_orders = max(1, int(p.get("max_orders_per_tick", 10)))
        if self.tick < 1:
            self.nd = max(0, int(math.ceil(-math.log10(self.tick) - 1e-9)))
        else:
            self.nd = 0

        # state
        self.prev_mid = None
        self.var = None
        self.ema_f = None
        self.ema_s = None
        self.prev_eq = None
        self.pnl_ema = 0.0
        self.widen = 0.0

        # parameters
        self.vol_alpha = 0.05
        self.levels = 3
        self.flow_decay = 0.9
        self.w_flow = 0.35
        self.w_mom = 0.10

    # ---------- helpers ----------
    def _fin(self, x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def _floor_px(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.nd)

    def _ceil_px(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.nd)

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._fin(bb) or float(bb) <= 0:
            bb = float(bids[0][0]) if bids else None
        else:
            bb = float(bb)
        if not self._fin(ba) or float(ba) <= 0:
            ba = float(asks[0][0]) if asks else None
        else:
            ba = float(ba)

        mid = obs.get("mid")
        mid = float(mid) if self._fin(mid) else None
        if bb is not None and ba is not None and ba > bb:
            mid = 0.5 * (bb + ba)
        if mid is None or mid <= 0:
            return []

        # ----- volatility (EWMA of mid changes) -----
        if self.prev_mid is None:
            sp0 = (ba - bb) if (bb is not None and ba is not None) else 2 * tick
            self.var = max(tick * tick, (0.5 * sp0) ** 2)
        else:
            d = mid - self.prev_mid
            self.var = (1 - self.vol_alpha) * self.var + self.vol_alpha * d * d
        self.prev_mid = mid
        sigma = max(0.5 * tick, math.sqrt(max(self.var, 0.0)))

        # fill missing book side
        if bb is None and ba is None:
            bb, ba = mid - tick, mid + tick
        elif bb is None:
            bb = ba - max(2 * tick, 2 * sigma)
        elif ba is None:
            ba = bb + max(2 * tick, 2 * sigma)
        spread = max(tick, ba - bb)
        half_sp = 0.5 * spread

        # ----- momentum -----
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += 0.2 * (mid - self.ema_f)
            self.ema_s += 0.05 * (mid - self.ema_s)
        mom = self._clip((self.ema_f - self.ema_s) / sigma, -3.0, 3.0) / 3.0

        # ----- microprice / book imbalance -----
        bq0 = float(bids[0][1]) if bids else 0.0
        aq0 = float(asks[0][1]) if asks else 0.0
        if bq0 + aq0 > 0:
            micro = (bb * aq0 + ba * bq0) / (bq0 + aq0)
        else:
            micro = mid
        wb = 0.0
        wa = 0.0
        w = 1.0
        for i in range(min(5, max(len(bids), len(asks)))):
            if i < len(bids):
                wb += w * float(bids[i][1])
            if i < len(asks):
                wa += w * float(asks[i][1])
            w *= 0.5
        imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        # ----- trade flow -----
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if vols:
            num = 0.0
            den = 0.0
            w = 1.0
            for v in reversed(vols):
                fv = float(v)
                num += w * fv
                den += w * abs(fv)
                w *= self.flow_decay
            if den > 0:
                flow = num / den

        # ----- adaptive widening from realized performance -----
        eq = cash + pos * mid
        if self.prev_eq is not None:
            self.pnl_ema = 0.98 * self.pnl_ema + 0.02 * (eq - self.prev_eq)
            if self.pnl_ema < 0:
                self.widen = min(1.5, self.widen + 0.01)
            else:
                self.widen = max(0.0, self.widen - 0.01)
        self.prev_eq = eq

        # ----- fair value and reservation price -----
        scale = max(half_sp, sigma)
        fair = micro + (self.w_flow * flow + 0.15 * imb + self.w_mom * mom) * scale
        q = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew = q * (half_sp + 2.0 * sigma)
        res = fair - skew

        h = max(tick, 0.25 * spread, 0.7 * sigma) * (1.0 + self.widen)
        model_bid = self._floor_px(res - h)
        model_ask = self._ceil_px(res + h)

        if spread >= 3 * tick - 1e-9:
            join_bid = self._floor_px(bb + tick)
            join_ask = self._ceil_px(ba - tick)
        else:
            join_bid = self._floor_px(bb)
            join_ask = self._ceil_px(ba)

        # bid side
        if q < -0.5:
            bid_p = min(model_bid, self._floor_px(ba - tick))
        else:
            bid_p = min(model_bid, join_bid)
        # ask side
        if q > 0.5:
            ask_p = max(model_ask, self._ceil_px(bb + tick))
        else:
            ask_p = max(model_ask, join_ask)

        # never cross the book with limit orders
        bid_p = min(bid_p, self._floor_px(ba - tick))
        ask_p = max(ask_p, self._ceil_px(bb + tick))
        if bid_p >= ask_p:
            mid_t = self._floor_px(res)
            bid_p = min(mid_t, self._floor_px(ba - tick))
            ask_p = max(self._ceil_px(bid_p + tick), self._ceil_px(bb + tick))

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # ----- emergency inventory reduction -----
        if abs(q) >= 0.85 and spread <= 3 * tick + 1e-9:
            target = int(0.7 * self.max_pos)
            mq = min(self.max_qty, abs(pos) - target)
            if mq > 0:
                if pos > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(mq)})
                    sell_cap -= mq
                else:
                    orders.append({"side": "buy", "type": "market", "qty": int(mq)})
                    buy_cap -= mq

        # ----- size scaling by inventory -----
        f_buy = self._clip(1.0 - 1.2 * q, 0.0, 1.0) if q > 0 else 1.0
        f_sell = self._clip(1.0 + 1.2 * q, 0.0, 1.0) if q < 0 else 1.0
        full = self.max_qty * self.levels
        buy_total = min(buy_cap, int(round(full * f_buy)))
        sell_total = min(sell_cap, int(round(full * f_sell)))

        step_px = max(1, int(round(sigma / tick))) * tick
        slots = self.max_orders - len(orders)
        per_side = max(0, min(self.levels, slots // 2))
        extra = slots - 2 * per_side

        def ladder(side, start, total, n):
            out = []
            rem = total
            for i in range(n):
                if rem <= 0:
                    break
                qty = min(self.max_qty, rem)
                if side == "buy":
                    px = self._floor_px(start - i * step_px)
                else:
                    px = self._ceil_px(start + i * step_px)
                if px <= 0:
                    break
                out.append({"side": side, "type": "limit", "price": float(px), "qty": int(qty)})
                rem -= qty
            return out

        nb = per_side + (1 if (extra > 0 and q < 0) else 0)
        ns = per_side + (1 if (extra > 0 and q >= 0) else 0)
        orders.extend(ladder("buy", bid_p, buy_total, nb))
        orders.extend(ladder("sell", ask_p, sell_total, ns))

        return orders[: self.max_orders]
