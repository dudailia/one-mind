import math
import numpy as np


class Strategy:
    """
    1970s NYSE specialist at the FLSH post.

    The book belongs to me. I keep two-sided quotes up at all times, make the
    market inside a wide spread so there is price continuity, and lean against
    whichever side is flooding in: when sellers hit, I am the bid; when buyers
    rush, I am the offer. I earn the turn for that service, and I work the
    inventory back toward flat by shading my quotes, not by running away.
    When nobody else will take the other side, I have to.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.flow_window = 20
        self.vol_window = 40
        self.ema_mid = None
        self.last_mid = None
        self.ema_alpha = 0.05

    # ------------------------------------------------------------------ utils
    def _ok(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _rnd(self, px):
        return round(round(px / self.tick) * self.tick, 10)

    def _floor(self, px):
        return round(math.floor(px / self.tick + 1e-9) * self.tick, 10)

    def _ceil(self, px):
        return round(math.ceil(px / self.tick - 1e-9) * self.tick, 10)

    # --------------------------------------------------------------- main loop
    def on_tick(self, obs: dict) -> list:
        try:
            return self._quote(obs)
        except Exception:
            return []

    def _quote(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        # Reconstruct a sensible picture of the market even if one side is empty.
        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (float(bb) + float(ba))
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                tp = obs.get("trade_prices") or []
                if tp and self._ok(tp[-1]):
                    mid = float(tp[-1])
                else:
                    return []
        mid = float(mid)
        bb = float(bb) if self._ok(bb) else None
        ba = float(ba) if self._ok(ba) else None
        if bb is None and ba is None:
            bb, ba = mid - 2 * tick, mid + 2 * tick
        elif bb is None:
            bb = ba - 4 * tick
        elif ba is None:
            ba = bb + 4 * tick
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb

        # ---- running reference price (the specialist's sense of "where it trades")
        if self.ema_mid is None:
            self.ema_mid = mid
        else:
            self.ema_mid += self.ema_alpha * (mid - self.ema_mid)
        self.last_mid = mid

        # ---- tape reading: who is pressing, and how hard
        vols = list(obs.get("trade_volumes") or [])
        prices = list(obs.get("trade_prices") or [])
        recent = vols[-self.flow_window:]
        flow = 0.0
        if recent:
            gross = float(sum(abs(v) for v in recent))
            if gross > 0:
                flow = float(sum(recent)) / gross  # -1 (sellers flood) .. +1 (buyers rush)

        # ---- book imbalance on the top few levels
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        book_imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Pressure on the market: sellers both on the tape and stacked in the book.
        pressure = 0.7 * flow - 0.3 * book_imb  # negative = selling pressure

        # ---- how jumpy is the stock today
        vol = tick
        pr = [float(p) for p in prices[-self.vol_window:] if self._ok(p)]
        if len(pr) >= 5:
            d = np.diff(np.array(pr))
            s = float(np.std(d))
            if math.isfinite(s):
                vol = max(tick, s)

        # ---- inventory: lean quotes back toward flat
        p = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        inv_unit = max(2 * tick, min(spread, 6 * tick), vol)
        reservation = mid - 1.5 * p * inv_unit

        # A specialist does not chase: only a modest nod to persistent pressure,
        # and a slight pull back toward where the stock has been trading.
        reservation += 0.25 * pressure * tick
        reservation += 0.10 * (self.ema_mid - mid)

        # ---- the quote: inside a wide market, at the touch in a tight one
        half = max(0.5 * tick, min(0.5 * spread, 3 * tick))
        half = max(half, 0.5 * vol)
        if abs(pressure) > 0.6:
            half += 0.5 * tick  # a little more room when the crowd is one-sided

        bid_px = self._floor(reservation - half + 1e-9)
        ask_px = self._ceil(reservation + half - 1e-9)

        # Lean against the imbalance: step in front of the flood with my bid when
        # sellers are dumping (and vice versa), provided the spread has room.
        if pressure < -0.5 and spread >= 2 * tick - 1e-9 and p < 0.6:
            bid_px = max(bid_px, self._rnd(bb + tick))
        if pressure > 0.5 and spread >= 2 * tick - 1e-9 and p > -0.6:
            ask_px = min(ask_px, self._rnd(ba - tick))

        # Stay passive: never cross the opposite touch with a limit quote.
        bid_px = min(bid_px, self._rnd(ba - tick))
        ask_px = max(ask_px, self._rnd(bb + tick))
        if ask_px <= bid_px:
            ask_px = self._rnd(bid_px + tick)
        if bid_px <= 0:
            bid_px = tick

        # ---- sizes: lean in on the side the crowd needs, obligated on both
        base = 0.6 * self.max_qty
        buy_sz = base * (1.0 + 0.8 * max(0.0, -pressure))
        sell_sz = base * (1.0 + 0.8 * max(0.0, pressure))
        buy_sz *= max(0.15, 1.0 - max(0.0, p) * 1.2)
        sell_sz *= max(0.15, 1.0 - max(0.0, -p) * 1.2)
        buy_sz *= 1.0 + 0.5 * max(0.0, -p)
        sell_sz *= 1.0 + 0.5 * max(0.0, p)

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        orders = []

        def add(side, px, qty, cap_ref):
            q = int(max(0, min(self.max_qty, qty, cap_ref[0])))
            if q <= 0 or len(orders) >= self.max_orders or px <= 0:
                return
            orders.append({"side": side, "type": "limit",
                           "price": float(self._rnd(px)), "qty": q})
            cap_ref[0] -= q

        bcap = [buy_cap]
        scap = [sell_cap]

        # ---- near the limit: work some stock off at the touch before quoting
        if abs(p) >= 0.95 and spread <= 2 * tick + 1e-9:
            q = max(1, int(0.05 * self.max_pos))
            if pos > 0:
                q = min(q, self.max_qty, pos)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                scap[0] -= q
            elif pos < 0:
                q = min(q, self.max_qty, -pos)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                bcap[0] -= q

        # Inner quotes: always at least one share each side unless at the limit.
        add("buy", bid_px, max(1, int(round(buy_sz))), bcap)
        add("sell", ask_px, max(1, int(round(sell_sz))), scap)

        # ---- depth behind the quote: stabilizing orders if the market runs.
        step = max(tick, self._rnd(max(tick, vol)))
        depth_levels = [(2, 0.7), (4, 0.5), (7, 0.35)]
        for k, frac in depth_levels:
            if len(orders) + 2 > self.max_orders:
                break
            # Extra support on the side under attack: that's the job.
            bfrac = frac * (1.0 + 0.6 * max(0.0, -pressure))
            sfrac = frac * (1.0 + 0.6 * max(0.0, pressure))
            bfrac *= max(0.1, 1.0 - max(0.0, p))
            sfrac *= max(0.1, 1.0 - max(0.0, -p))
            add("buy", bid_px - k * step, int(round(self.max_qty * bfrac)), bcap)
            add("sell", ask_px + k * step, int(round(self.max_qty * sfrac)), scap)

        return orders[: self.max_orders]
