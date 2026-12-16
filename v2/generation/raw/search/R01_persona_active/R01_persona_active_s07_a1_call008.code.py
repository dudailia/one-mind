# Strategy: Fades the opening rush back toward the pre-open reference, takes profit through midday, scalps smaller afternoon overreactions under tight desk caps, and goes flat into each pseudo-session close.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.day_len = int(params.get("session_length", 1000))
        self.desk_cap = int(0.8 * self.max_pos)          # desk limit tighter than exchange
        self.mids = []
        self.day_ref = None
        self.day_eq0 = None
        self.stopped = False
        self.last_pos = 0
        self.idle = 0

    def _clip(self, x, cap):
        return int(max(-cap, min(cap, round(x))))

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if mid <= 0:
            if bb and ba:
                mid = 0.5 * (float(bb) + float(ba))
            else:
                return []
        bb = float(bb) if bb and bb > 0 else mid - self.tick
        ba = float(ba) if ba and ba > 0 else mid + self.tick
        if ba <= bb:
            ba = bb + self.tick

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        t = step % self.day_len
        frac = t / float(self.day_len)
        equity = cash + pos * mid

        # New pseudo-session: reference = where the stock "should" be before amateurs show up
        if t == 0 or self.day_ref is None:
            if len(self.mids) > 50:
                self.day_ref = float(np.mean(self.mids[-150:]))
            else:
                self.day_ref = mid
            self.day_eq0 = equity
            self.stopped = False

        # Volatility scale
        if len(self.mids) >= 20:
            d = np.diff(np.array(self.mids[-120:]))
            vol = float(np.std(d)) * math.sqrt(30.0)
        else:
            vol = 0.0
        scale = max(vol, 3 * self.tick, mid * 0.001)

        # Order-flow pressure: who's rushing in
        tv = obs.get("trade_volumes") or []
        recent = tv[-20:]
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0

        # Desk loss limit
        loss_limit = 0.015 * mid * self.max_pos
        if equity - self.day_eq0 < -loss_limit:
            self.stopped = True
        risk_mult = 0.4 if self.stopped else 1.0

        open_end = max(0.02, 15.0 / self.day_len)
        fade_dir = 0
        if frac < open_end:
            # Amateur hour: lean against the flow, small
            cap = int(20 * risk_mult)
            target = -18.0 * flow
            fade_dir = -1 if flow > 0 else (1 if flow < 0 else 0)
            mode = "open"
        elif frac < 0.45:
            cap = int(self.desk_cap * risk_mult)
            dev = (mid - self.day_ref) / scale
            target = -cap * math.tanh(dev / 2.0) - 8.0 * flow
            fade_dir = -1 if dev > 0 else 1
            mode = "fade"
        elif frac < 0.55:
            # Take profit by midday: decay the fade linearly
            cap = int(self.desk_cap * risk_mult)
            dev = (mid - self.day_ref) / scale
            decay = max(0.0, 1.0 - (frac - 0.45) / 0.10)
            target = (-cap * math.tanh(dev / 2.0)) * decay
            fade_dir = -1 if pos > 0 else (1 if pos < 0 else 0)
            fade_dir = -fade_dir if fade_dir != 0 else 0
            fade_dir = -1 if pos > 0 else (1 if pos < 0 else 0)
            mode = "midday"
        elif frac < 0.93:
            # Afternoon: smaller fades of short-term overreactions
            cap = int(35 * risk_mult)
            anchor = float(np.mean(self.mids[-150:]))
            dev = (mid - anchor) / scale
            target = -cap * math.tanh(dev / 1.5) - 6.0 * flow
            fade_dir = -1 if dev > 0 else 1
            # tighten into the close
            if frac > 0.85:
                target *= max(0.0, (0.93 - frac) / 0.08)
            mode = "afternoon"
        else:
            cap = 3
            target = 0.0
            fade_dir = -1 if flow > 0 else (1 if flow < 0 else 0)
            mode = "close"

        cap = max(cap, 1)
        target = self._clip(target, cap)
        gap = target - pos

        orders = []

        if mode == "close" and abs(pos) > 2:
            q = min(abs(pos), self.max_qty)
            orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": q})
        elif abs(gap) >= 3:
            q = min(abs(gap), self.max_qty)
            orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": q})
        elif self.idle >= 2:
            # Don't sit on hands: nudge toward target, or lean into the fade
            direction = (1 if gap > 0 else -1) if gap != 0 else fade_dir
            if direction == 0:
                direction = -1 if pos > 0 else 1
            if abs(pos + 2 * direction) <= max(cap, abs(pos)):
                orders.append({"side": "buy" if direction > 0 else "sell", "type": "market", "qty": 2})
            else:
                orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": min(2, max(1, abs(pos)))})
        elif gap != 0:
            q = min(abs(gap), self.max_qty)
            if gap > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": q})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": q})

        # Passive two-sided quotes: sell the rush to them, small on the other side
        sz_fade = 3 if mode in ("open", "fade", "afternoon") else 1
        sz_other = 1
        buy_sz = sz_fade if fade_dir > 0 else sz_other
        sell_sz = sz_fade if fade_dir < 0 else sz_other
        if pos + buy_sz <= cap and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": buy_sz})
        if pos - sell_sz >= -cap and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": sell_sz})

        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        return orders[: self.max_orders]
