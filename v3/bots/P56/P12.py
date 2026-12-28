import math
import numpy as np


class Strategy:
    """
    Lagos broker, 2007. Thin book, bank-stock boom, client margin.
    Buy quietly into weakness, let others push it up, sell into the excitement.
    Never short: in a boom you either own stock or you wait for it.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast = None
        self.slow = None
        self.var = 0.0
        self.step_vol = self.tick
        self.last_mid = None
        self.typical_size = None

        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = 0.0
        self.peak = 0.0

        self.mode = "accumulate"   # accumulate, distribute, margin_call
        self.cooldown = 0
        self.seen = 0

    # ---------- helpers ----------
    def _px(self, p):
        return round(max(self.tick, round(p / self.tick) * self.tick), 2)

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": self._px(price), "qty": int(qty)}

    def _update_ledger(self, pos, cash, mid):
        """Keep the average cost of the line from cash and position changes."""
        if self.last_cash is not None:
            d = pos - self.last_pos
            if d > 0:
                px = (self.last_cash - cash) / d
                if not (0.8 * mid < px < 1.2 * mid):
                    px = mid
                held = max(self.last_pos, 0)
                self.avg_cost = (self.avg_cost * held + px * d) / max(held + d, 1)
        elif pos > 0:
            self.avg_cost = mid
        if pos <= 0:
            self.avg_cost = 0.0
            self.peak = 0.0
        else:
            self.peak = max(self.peak, mid)
        self.last_pos = pos
        self.last_cash = cash

    def _update_tape(self, mid, bids, asks):
        if self.fast is None:
            self.fast = self.slow = self.last_mid = mid
        self.step_vol += 0.03 * (abs(mid - self.last_mid) - self.step_vol)
        self.step_vol = max(self.step_vol, 0.2 * self.tick)
        self.fast += 0.15 * (mid - self.fast)
        self.slow += 0.01 * (mid - self.slow)
        self.var += 0.015 * ((mid - self.slow) ** 2 - self.var)
        self.last_mid = mid

        sizes = [q for _, q in bids] + [q for _, q in asks]
        if sizes:
            m = float(np.mean(sizes))
            if self.typical_size is None:
                self.typical_size = m
            else:
                self.typical_size += 0.03 * (m - self.typical_size)

    @staticmethod
    def _flow(volumes, n=20):
        v = volumes[-n:]
        gross = sum(abs(x) for x in v)
        return sum(v) / gross if gross > 0 else 0.0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])

        if mid is None or bid is None or ask is None:
            return []
        if not (math.isfinite(mid) and math.isfinite(bid) and math.isfinite(ask)):
            return []
        if mid <= 0 or bid <= 0 or ask <= 0:
            return []

        self.seen += 1
        self._update_ledger(pos, cash, mid)
        self._update_tape(mid, bids, asks)

        if pos < 0:
            return [self._limit("buy", ask, min(-pos, self.max_qty))]

        if self.seen < 20:
            return []

        t = self.tick
        disp = max(math.sqrt(max(self.var, 0.0)), 2.0 * t)
        stretch = max(-3.0, min(3.0, (self.fast - self.slow) / disp))
        flow = self._flow(list(obs.get("trade_volumes") or []))
        mood = stretch + 0.8 * flow      # above 0 is greed, below 0 is fear
        typical = max(self.typical_size or 1.0, 1.0)
        bid_size = bids[0][1] if bids else 0
        ask_size = asks[0][1] if asks else 0

        # The bank calls the margin when the line is too far under water.
        pain = max(30.0 * self.step_vol, 8.0 * t)
        if pos > 0 and self.mode != "margin_call":
            if mid < self.avg_cost - pain:
                self.mode = "margin_call"

        if self.mode == "margin_call":
            if pos > 0:
                return self._liquidate(pos, bid)
            self.mode = "accumulate"
            self.cooldown = 60

        if self.cooldown > 0:
            self.cooldown -= 1
            return []

        # Switch between buying the line and feeding it to the crowd.
        min_gain = max(3.0 * t, 4.0 * self.step_vol)
        gain = mid - self.avg_cost if pos > 0 else 0.0
        if self.mode == "accumulate":
            excited = mood > 1.2 and gain > min_gain
            run_up = self.peak - self.avg_cost if pos > 0 else 0.0
            fading = (run_up > 3.0 * min_gain
                      and self.peak - mid > 0.35 * run_up
                      and gain > 0)
            if pos >= 5 and (excited or fading):
                self.mode = "distribute"
        elif pos <= 0.1 * self.max_pos or mood < -0.5:
            self.mode = "accumulate"
            self.peak = mid

        if self.mode == "distribute":
            orders = self._distribute(pos, bid, ask, bid_size, typical, mood)
        else:
            orders = self._accumulate(pos, bid, ask, ask_size, typical,
                                      mood, flow, min_gain)
        return orders[:self.max_orders]

    # ---------- the three things a broker does ----------
    def _accumulate(self, pos, bid, ask, ask_size, typical, mood, flow, min_gain):
        """Small clips on the bid. Nobody should know who is buying."""
        t = self.tick
        orders = []

        # Hold a little always, a full margined line when others are afraid.
        want = 0.35 - 0.45 * mood
        want = max(0.0, min(1.0, want))
        room = int(round(want * self.max_pos)) - pos

        if room > 0:
            clip = 2 if mood > -0.3 else (3 if mood > -1.0 else 5)
            clip = min(clip, self.max_qty)

            # A tired seller shows size on the offer: take part of it.
            if (mood < -1.0 and flow < 0 and ask_size >= 1.3 * typical
                    and ask - bid <= max(3.0 * t, 3.0 * self.step_vol)):
                q = min(clip, room, max(1, int(ask_size * 0.3)))
                orders.append(self._limit("buy", ask, q))
                room -= q

            # Otherwise wait, with more stock wanted at lower prices.
            gap = max(t, self.step_vol)
            for offset, q in ((0.0, clip),
                              (1.5 * gap, clip + 1),
                              (4.0 * gap, clip + 3)):
                if room <= 0:
                    break
                price = bid - offset
                if price < t:
                    break
                q = min(q, room, self.max_qty)
                orders.append(self._limit("buy", price, q))
                room -= q

        # Leave a few shares high up for whoever gets carried away.
        if pos > 0:
            far = max(ask + 6.0 * self.step_vol + 2.0 * t,
                      self.avg_cost + 2.0 * min_gain)
            orders.append(self._limit("sell", far, min(pos, 5, self.max_qty)))
        return orders

    def _distribute(self, pos, bid, ask, bid_size, typical, mood):
        """The crowd wants stock. Give it to them, a piece at a time."""
        t = self.tick
        orders = []
        left = pos

        # Someone is showing size on the bid: sell to them while they are there.
        if bid_size >= 1.3 * typical or mood > 2.2:
            q = min(left, self.max_qty, max(1, int(bid_size * 0.5)))
            orders.append(self._limit("sell", bid, q))
            left -= q
        elif mood < 0.4 and left > 0:
            # The excitement is going; do not be the last one holding.
            q = min(left, 4, self.max_qty)
            orders.append(self._limit("sell", bid, q))
            left -= q

        gap = max(t, self.step_vol)
        for offset, q in ((0.0, 5), (1.5 * gap, 6), (3.5 * gap, 8)):
            if left <= 0:
                break
            q = min(q, left, self.max_qty)
            orders.append(self._limit("sell", ask + offset, q))
            left -= q
        return orders

    def _liquidate(self, pos, bid):
        """Margin call: get out, but do not empty the whole book at once."""
        q = min(pos, self.max_qty)
        return [self._limit("sell", max(bid - 2.0 * self.tick, self.tick), q)]
