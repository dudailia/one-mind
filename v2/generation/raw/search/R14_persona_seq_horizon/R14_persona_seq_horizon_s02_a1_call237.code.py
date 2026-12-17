# Strategy: Conservative family-office value buyer that scales into a long position only as price falls into a severe, volatility-scaled drawdown below its long-run value, sells back toward cash as price recovers, carries a small insurance short when price is stretched above value, and steps aside from buying while sellers still dominate the tape.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.cap = 600
        self.ema_fair = None
        self.ema_fast = None
        self.a_fair = 2.0 / (400.0 + 1.0)
        self.a_fast = 2.0 / (12.0 + 1.0)
        self.long_cap = self.max_pos
        self.short_cap = max(1, int(round(self.max_pos * 0.25)))
        self.seeded = False

    def _update(self, mid):
        self.mids.append(mid)
        if len(self.mids) > self.cap:
            del self.mids[: len(self.mids) - self.cap]
        if self.ema_fair is None:
            self.ema_fair = mid
            self.ema_fast = mid
        else:
            self.ema_fair += self.a_fair * (mid - self.ema_fair)
            self.ema_fast += self.a_fast * (mid - self.ema_fast)

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if tp:
                mid = float(tp[-1])
            else:
                return []

        if not self.seeded:
            for p in tp[:-1]:
                if p and p > 0:
                    self._update(float(p))
            self.seeded = True
        self._update(float(mid))

        n = len(self.mids)
        if n < 20:
            return []

        arr = np.asarray(self.mids, dtype=float)
        diffs = np.diff(arr[-201:])
        sd = float(np.std(diffs)) if diffs.size > 5 else 0.0
        sigma_h = max(sd * math.sqrt(150.0), 4.0 * self.tick, 0.002 * mid)

        peak = float(np.max(arr[-300:]))
        px = self.ema_fast
        d = max(0.0, (peak - px) / sigma_h)          # depth of drawdown from recent peak
        v = (self.ema_fair - px) / sigma_h            # discount (+) / premium (-) to long-run value
        u = 0.5 * d + 0.5 * v - 1.0                   # severity score: must be truly cheap to buy

        if u >= 0:
            target = self.long_cap * min(1.0, u / 2.0)
        else:
            target = -self.short_cap * min(1.0, -u / 2.0)
        target = int(round(target))

        # Tape pressure: are sellers still in control?
        flow = 0.0
        if tv:
            w = np.asarray(tv[-50:], dtype=float)
            tot = float(np.sum(np.abs(w)))
            if tot > 0:
                flow = float(np.sum(w)) / tot

        gap = target - pos
        orders = []
        if gap == 0:
            return orders

        if best_bid is None or best_ask is None or not np.isfinite(best_bid) or not np.isfinite(best_ask) or best_ask <= best_bid:
            best_bid = mid - self.tick
            best_ask = mid + self.tick

        def rnd(p):
            return round(round(p / self.tick) * self.tick, 2)

        if gap > 0:
            if pos < 0:
                # cover the insurance short promptly
                q = min(gap, 3, self.max_qty)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
            elif flow < -0.35:
                # falling knife: only patient bids below the touch
                q = min(gap, 2, self.max_qty)
                orders.append({"side": "buy", "type": "limit", "price": rnd(best_bid - self.tick), "qty": int(q)})
            else:
                q_mkt = min(gap, 2, self.max_qty)
                orders.append({"side": "buy", "type": "market", "qty": int(q_mkt)})
                rest = gap - q_mkt
                if rest > 0:
                    orders.append({"side": "buy", "type": "limit", "price": rnd(best_bid), "qty": int(min(rest, 3, self.max_qty))})
        else:
            need = -gap
            if pos > 0:
                # return toward cash as value is recovered
                if need >= 6 or flow < -0.5:
                    q = min(need, 3, self.max_qty)
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                else:
                    q = min(need, 1, self.max_qty)
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    if need - q > 0:
                        orders.append({"side": "sell", "type": "limit", "price": rnd(best_ask), "qty": int(min(need - q, 2))})
            else:
                # small disaster-insurance short into euphoria, built slowly
                q = min(need, 1, self.max_qty)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                if need - q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": rnd(best_ask), "qty": int(min(need - q, 2))})

        return orders[: self.max_orders]
