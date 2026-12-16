# Strategy: Liquidity-resilience trader that detects touch/spread shocks, waits three steps to see whether the depleted side of the book refills (resilient, so it fades the shock) or the opposite quote follows through (fragile, so it follows the shock), weights each verdict by its learned hit rate, and works the resulting decaying target with skewed touch quotes plus market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_bb = None
        self.prev_ba = None
        self.prev_spread = None
        self.spreads = []
        self.move_ewma = self.tick
        self.pending = []
        self.tracking = []
        self.hit = {"fade": 0.55, "follow": 0.55}
        self.signal = 0.0
        self.decay = math.exp(-1.0 / 10.0)
        self.last_pos = None
        self.idle = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _rel(self, cls):
        h = self.hit.get(cls, 0.5)
        return min(1.6, max(0.2, 1.0 + 3.0 * (h - 0.5)))

    def on_tick(self, obs: dict) -> list:
        tick = self.tick
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        spread_obs = obs.get("spread")
        try:
            bb = float(bids[0][0]) if bids else float(obs.get("best_bid"))
        except Exception:
            bb = mid - (float(spread_obs) if spread_obs else tick) / 2.0
        try:
            ba = float(asks[0][0]) if asks else float(obs.get("best_ask"))
        except Exception:
            ba = mid + (float(spread_obs) if spread_obs else tick) / 2.0
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            bb = mid - tick / 2.0
            ba = mid + tick / 2.0
        spread = ba - bb
        if not math.isfinite(mid) or mid <= 0:
            mid = (bb + ba) / 2.0

        # idle tracking
        if self.last_pos is not None and pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1

        # spread baseline
        self.spreads.append(spread)
        if len(self.spreads) > 100:
            self.spreads.pop(0)
        base = float(np.median(self.spreads)) if self.spreads else spread

        # shock detection
        if self.prev_bb is not None:
            db = bb - self.prev_bb
            da = ba - self.prev_ba
            self.move_ewma = 0.95 * self.move_ewma + 0.05 * max(abs(db), abs(da))
            widen = spread - self.prev_spread
            bid_drop = -db if db < 0 else 0.0
            ask_lift = da if da > 0 else 0.0
            thr = max(2.0 * tick, 2.5 * self.move_ewma)
            big = max(bid_drop, ask_lift)
            shock = (spread > base + 1.5 * tick and widen > 0.5 * tick) or big >= thr
            if shock and big > 0.5 * tick:
                d = 1 if ask_lift > bid_drop else -1
                self.pending.append({
                    "t": step, "d": d,
                    "pre_bb": self.prev_bb, "pre_ba": self.prev_ba,
                    "sh_bb": bb, "sh_ba": ba, "mag": big / tick,
                })
                if len(self.pending) > 20:
                    self.pending.pop(0)

        # evaluate matured shocks (3-step resilience test)
        keep = []
        for ev in self.pending:
            if step - ev["t"] < 3:
                keep.append(ev)
                continue
            d = ev["d"]
            if d == -1:
                depth = ev["pre_bb"] - ev["sh_bb"]
                rec = (bb - ev["sh_bb"]) / depth if depth > 0 else 0.0
                follow = (ev["pre_ba"] - ba) / max(depth, tick)
            else:
                depth = ev["sh_ba"] - ev["pre_ba"]
                rec = (ev["sh_ba"] - ba) / depth if depth > 0 else 0.0
                follow = (bb - ev["pre_bb"]) / max(depth, tick)
            cls = None
            direction = 0
            if rec >= 0.5 and follow < 0.5:
                cls, direction = "fade", -d
            elif follow >= 0.5 and rec < 0.5:
                cls, direction = "follow", d
            if cls is not None:
                strength = (min(ev["mag"], 6.0) / 3.0) * self._rel(cls)
                self.signal += direction * strength * 0.6
                self.tracking.append((step, cls, direction, mid))
                if len(self.tracking) > 60:
                    self.tracking.pop(0)
        self.pending = keep

        # learn reliability of each verdict class over 10 steps
        keep_t = []
        for (s0, cls, direction, m0) in self.tracking:
            if step - s0 >= 10:
                r = (mid - m0) * direction
                out = 1.0 if r > 0 else (0.0 if r < 0 else 0.5)
                self.hit[cls] = 0.9 * self.hit[cls] + 0.1 * out
            else:
                keep_t.append((s0, cls, direction, m0))
        self.tracking = keep_t

        self.signal *= self.decay
        self.signal = max(-4.0, min(4.0, self.signal))
        target = int(round(self.max_pos * 0.8 * math.tanh(self.signal)))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        orders = []
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos
        mkt_used = False

        if abs(gap) >= 12:
            q = min(self.max_qty, abs(gap) // 2 + 2)
            if gap > 0:
                q = min(q, room_buy)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    room_buy -= q
                    mkt_used = True
            else:
                q = min(q, room_sell)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    room_sell -= q
                    mkt_used = True

        # idle forcing: guarantee frequent position changes
        if self.idle >= 2 and not mkt_used:
            if gap != 0:
                dirn = 1 if gap > 0 else -1
            elif abs(self.signal) > 0.05:
                dirn = 1 if self.signal > 0 else -1
            elif pos != 0:
                dirn = -1 if pos > 0 else 1
            else:
                dirn = 1 if np.random.rand() < 0.5 else -1
            if dirn > 0 and room_buy >= 2:
                orders.append({"side": "buy", "type": "market", "qty": 2})
                room_buy -= 2
            elif dirn < 0 and room_sell >= 2:
                orders.append({"side": "sell", "type": "market", "qty": 2})
                room_sell -= 2
            elif room_buy >= 2:
                orders.append({"side": "buy", "type": "market", "qty": 2})
                room_buy -= 2
            elif room_sell >= 2:
                orders.append({"side": "sell", "type": "market", "qty": 2})
                room_sell -= 2

        # skewed passive touch quotes
        skew = int(round(gap / 4.0))
        bq = max(1, min(self.max_qty, 3 + skew))
        sq = max(1, min(self.max_qty, 3 - skew))
        if spread >= 3 * tick - 1e-9:
            bpx = self._rp(bb + tick)
            spx = self._rp(ba - tick)
        else:
            bpx = self._rp(bb)
            spx = self._rp(ba)
        if spx <= bpx:
            bpx = self._rp(bb)
            spx = self._rp(ba)
        bq = min(bq, room_buy)
        sq = min(sq, room_sell)
        if bq > 0 and len(orders) < self.max_orders and bpx > 0:
            orders.append({"side": "buy", "type": "limit", "price": float(bpx), "qty": int(bq)})
        if sq > 0 and len(orders) < self.max_orders and spx > 0:
            orders.append({"side": "sell", "type": "limit", "price": float(spx), "qty": int(sq)})

        self.prev_bb = bb
        self.prev_ba = ba
        self.prev_spread = spread
        self.last_pos = pos
        return orders[: self.max_orders]
