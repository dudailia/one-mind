import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        params = params or {}
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

        self.prev_mid = None
        self.var = None
        self.shock = 0
        self.peak = None
        self.cool = 0
        self.depth_w = (1.0, 0.6, 0.36, 0.22, 0.13)

    # ------------------------------------------------------------------ utils
    def _finite(self, x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 8)

    def _floor_px(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _ceil_px(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    # --------------------------------------------------------------- main api
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._finite(bb):
            bb = float(bids[0][0]) if bids else None
        if not self._finite(ba):
            ba = float(asks[0][0]) if asks else None
        if bb is None or ba is None:
            return []
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            return []

        mid = 0.5 * (bb + ba)
        spread = ba - bb
        st = max(1, int(round(spread / tick)))

        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0

        # ---------------------------------------------------- volatility
        if self.prev_mid is not None and self._finite(self.prev_mid):
            d = mid - self.prev_mid
            if self.var is None:
                self.var = max(d * d, tick * tick)
            else:
                prev_sigma = math.sqrt(self.var)
                if abs(d) > 4.0 * max(prev_sigma, tick):
                    self.shock = 3
                self.var = 0.97 * self.var + 0.03 * d * d
        else:
            self.var = tick * tick
        self.prev_mid = mid
        sigma = max(math.sqrt(self.var), 0.5 * tick)
        if self.shock > 0:
            self.shock -= 1

        # ------------------------------------------------------- signals
        bq1 = float(bids[0][1]) if bids else 1.0
        aq1 = float(asks[0][1]) if asks else 1.0
        if bq1 + aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid

        B = 0.0
        for i, lv in enumerate(bids[:5]):
            B += self.depth_w[i] * max(0.0, float(lv[1]))
        A = 0.0
        for i, lv in enumerate(asks[:5]):
            A += self.depth_w[i] * max(0.0, float(lv[1]))
        imb = (B - A) / (B + A) if (B + A) > 0 else 0.0

        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if tv:
            recent = tv[-20:]
            n = len(recent)
            s = 0.0
            sa = 0.0
            for i, v in enumerate(recent):
                w = 0.85 ** (n - 1 - i)
                fv = float(v)
                s += w * fv
                sa += w * abs(fv)
            flow = s / sa if sa > 0 else 0.0

        fair = micro + 0.3 * imb * (0.5 * spread) + 0.3 * flow * sigma

        # ---------------------------------------------------- risk state
        equity = cash + pos * mid
        if self.peak is None or equity > self.peak:
            self.peak = equity
        dd_limit = max(0.015 * mid * self.max_pos, 50 * tick * self.max_pos)
        if equity < self.peak - dd_limit:
            self.cool = 100
            self.peak = equity
        if self.cool > 0:
            self.cool -= 1

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # ------------------------------------------------ hard unwinding
        hard = int(0.85 * self.max_pos)
        if abs(pos) > hard and st <= 3:
            q = min(self.max_qty, abs(pos) - int(0.7 * self.max_pos))
            if q > 0:
                if pos > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    sell_cap -= q
                else:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    buy_cap -= q
                pos_eff = pos - q if pos > 0 else pos + q
                inv = pos_eff / float(self.max_pos)

        # --------------------------------------- cool-down: only reduce
        if self.cool > 0:
            if pos > 0 and sell_cap > 0:
                px = ba - tick if st >= 2 else ba
                q = min(self.max_qty, pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rnd(px), "qty": int(q)})
            elif pos < 0 and buy_cap > 0:
                px = bb + tick if st >= 2 else bb
                q = min(self.max_qty, -pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rnd(px), "qty": int(q)})
            return orders[: self.max_orders]

        # ---------------------------------------------------- quoting
        skew = inv * (0.5 * spread + 2.0 * sigma) * 1.5
        r = fair - skew
        h = max(0.5 * tick, 0.35 * sigma)
        if self.shock > 0:
            h *= 2.0

        bid_px = min(bb + tick if st >= 2 else bb, self._floor_px(r - h))
        bid_px = min(bid_px, ba - tick)
        ask_px = max(ba - tick if st >= 2 else ba, self._ceil_px(r + h))
        ask_px = max(ask_px, bb + tick)
        if bid_px >= ask_px - 1e-9:
            if r >= mid:
                ask_px = bid_px + tick
            else:
                bid_px = ask_px - tick

        # sizes, shrinking the side that increases inventory
        buy_frac = min(1.0, max(0.0, 1.0 - 1.2 * max(0.0, inv)))
        sell_frac = min(1.0, max(0.0, 1.0 - 1.2 * max(0.0, -inv)))

        # adverse-selection filter: skip the touch layer against strong pressure
        skip_bid = (imb < -0.6 and flow < -0.5)
        skip_ask = (imb > 0.6 and flow > 0.5)

        step = max(1, int(round(sigma / tick)))
        offsets = (0, step, 3 * step)
        fracs = (1.0, 0.7, 0.5)

        remaining = self.max_orders - len(orders)
        per_side = max(1, remaining // 2)

        bid_orders = []
        cap = buy_cap
        for k in range(len(offsets)):
            if len(bid_orders) >= per_side or cap <= 0:
                break
            if k == 0 and skip_bid:
                continue
            q = int(round(self.max_qty * buy_frac * fracs[k]))
            q = min(q, cap, self.max_qty)
            if q <= 0:
                continue
            px = bid_px - offsets[k] * tick
            if px <= 0:
                continue
            bid_orders.append({"side": "buy", "type": "limit",
                               "price": self._rnd(px), "qty": int(q)})
            cap -= q

        ask_orders = []
        cap = sell_cap
        for k in range(len(offsets)):
            if len(ask_orders) >= per_side or cap <= 0:
                break
            if k == 0 and skip_ask:
                continue
            q = int(round(self.max_qty * sell_frac * fracs[k]))
            q = min(q, cap, self.max_qty)
            if q <= 0:
                continue
            px = ask_px + offsets[k] * tick
            ask_orders.append({"side": "sell", "type": "limit",
                               "price": self._rnd(px), "qty": int(q)})
            cap -= q

        # interleave so the most important quotes survive truncation
        merged = []
        for i in range(max(len(bid_orders), len(ask_orders))):
            if i < len(bid_orders):
                merged.append(bid_orders[i])
            if i < len(ask_orders):
                merged.append(ask_orders[i])

        orders.extend(merged)
        return orders[: self.max_orders]
