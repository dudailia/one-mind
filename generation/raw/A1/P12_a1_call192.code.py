import math
import numpy as np


class Strategy:
    """
    A Lagos broker in the 2007 bank-stock boom, trading a thin board.

    How he thinks:
    - The market only goes one way while the boom lasts. Shorting is not part
      of the culture, so he is long-only: he either holds stock or holds cash.
    - In a thin market you don't throw money across a wide spread. You sit on
      the bid, one tick better than the next man, and let sellers come to you.
    - When buyers are clearly chasing (buyer-initiated prints dominate) and the
      offer side is thin, the stock is "on full offer". Then he lifts a little
      paper before it disappears.
    - He respects the daily price band. He won't chase more than ~5% above the
      day's opening reference, the way stocks stalled at the limit-up price.
    - He sells winners into strength by offering above the market. When the
      tape turns and sellers start hitting bids, he gets out quickly. A thin
      market has no exit when everyone wants one.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (10 + 1)
        self.a_slow = 2.0 / (40 + 1)

        self.day_len = 200          # steps per "trading day"
        self.band = 0.05            # daily price band (chase ceiling)
        self.ref_price = None

        self.avg_cost = 0.0
        self.peak = 0.0
        self.last_pos = 0
        self.warmup = 30
        self.cooldown = 0           # steps to stay out after being stopped

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        try:
            return x is not None and not math.isnan(x) and x > 0
        except Exception:
            return False

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if not self._valid(mid):
            if self._valid(bb) and self._valid(ba):
                mid = 0.5 * (bb + ba)
            else:
                return []
        if not self._valid(bb):
            bb = mid - self.tick
        if not self._valid(ba):
            ba = mid + self.tick
        if ba <= bb:
            ba = bb + self.tick
        spread = ba - bb

        # Track the cost and the peak of the book we are carrying.
        if pos > self.last_pos and pos > 0:
            added = pos - max(self.last_pos, 0)
            base = max(self.last_pos, 0)
            self.avg_cost = (self.avg_cost * base + mid * added) / max(pos, 1)
            if self.last_pos <= 0:
                self.peak = mid
        if pos <= 0:
            self.avg_cost = 0.0
            self.peak = 0.0
        else:
            self.peak = max(self.peak, mid)
        self.last_pos = pos

        # Trend: fast versus slow average of the price.
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)
        trend = (self.ema_fast - self.ema_slow) / max(self.ema_slow, 1e-9)

        # Daily reference price for the price band.
        if self.ref_price is None or step % self.day_len == 0:
            self.ref_price = mid
        ceiling = self.ref_price * (1.0 + self.band)

        # Tape reading: who is chasing whom.
        vols = obs.get("trade_volumes") or []
        recent = vols[-20:]
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0

        # Board depth: how thin is the offer side?
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bid_depth = sum(q for _, q in bids[:3]) if bids else 0
        ask_depth = sum(q for _, q in asks[:3]) if asks else 0

        if self.cooldown > 0:
            self.cooldown -= 1

        orders = []

        def add(o):
            if len(orders) < self.max_orders and o["qty"] > 0:
                orders.append(o)

        # Never carry a short. If one appears, buy it back.
        if pos < 0:
            q = min(self.max_qty, -pos)
            add({"side": "buy", "type": "market", "qty": q})
            return orders

        if step < self.warmup:
            return orders

        sellable = pos

        # ---------- Exits ----------
        if pos > 0:
            stop_hit = (mid < self.peak * (1 - 0.04)) or (mid < self.avg_cost * (1 - 0.05))
            tape_turned = trend < 0 and flow < -0.25

            if stop_hit or (tape_turned and flow < -0.5):
                # The crowd is heading for the door, so get out first.
                remaining = sellable
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(self.max_qty, remaining)
                    add({"side": "sell", "type": "market", "qty": q})
                    remaining -= q
                self.cooldown = 40
                return orders

            if tape_turned:
                # Lighten up on the bid side without dumping everything.
                q = min(self.max_qty, sellable)
                add({"side": "sell", "type": "limit", "price": self._rt(bb), "qty": q})
                sellable -= q
                return orders

            # Sell winners into strength by offering above the market.
            if self.avg_cost > 0 and mid > self.avg_cost * 1.06 and sellable > 0:
                q = min(5, sellable)
                add({"side": "sell", "type": "limit",
                     "price": self._rt(ba + self.tick), "qty": q})
                sellable -= q
                if mid > self.avg_cost * 1.12 and sellable > 0:
                    q2 = min(5, sellable)
                    add({"side": "sell", "type": "limit",
                         "price": self._rt(ba + 3 * self.tick), "qty": q2})
                    sellable -= q2

            # Near the band ceiling the buying dries up, so offer some paper there.
            if mid >= ceiling and sellable > 0:
                q = min(5, sellable)
                add({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": q})
                sellable -= q

        # ---------- Entries (boom buying) ----------
        room = self.max_pos - pos
        if room <= 0 or self.cooldown > 0:
            return orders

        boom = trend > 0.0008 and flow > 0.15
        if boom and mid < ceiling:
            # Sit one tick ahead of the best bid, but never cross.
            bid_px = bb + self.tick if spread > 1.5 * self.tick else bb
            bid_px = min(bid_px, ba - self.tick)
            bid_px = min(bid_px, ceiling)
            q = min(self.max_qty, room)
            add({"side": "buy", "type": "limit", "price": self._rt(bid_px), "qty": q})
            room -= q

            # The stock is on full offer: buyers chasing, offers thin. Lift some.
            thin_offer = ask_depth > 0 and ask_depth < 0.7 * max(bid_depth, 1)
            spread_ok = spread <= max(4 * self.tick, 0.01 * mid)
            if flow > 0.4 and thin_offer and spread_ok and room > 0 and ba < ceiling:
                q2 = min(5, room)
                add({"side": "buy", "type": "market", "qty": q2})
                room -= q2

        elif trend > 0 and flow > -0.1 and pos < self.max_pos // 3 and mid < ceiling:
            # Quiet but firm market: leave a patient bid well under the market.
            px = min(bb, ba - self.tick)
            q = min(5, room)
            add({"side": "buy", "type": "limit", "price": self._rt(px), "qty": q})

        return orders
