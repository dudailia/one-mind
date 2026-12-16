import math
import numpy as np


class Strategy:
    """
    The building's group chat. A retired schoolteacher who buys when everyone
    is buying, believes the authorities will always step in to support prices,
    and borrows on margin when the chat gets excited.
    "Everyone in my building bought, how can it fall?"
    Long only: no shorting for us, only buying China's future.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Holdings without margin vs. holdings with margin
        self.base_target = int(0.5 * self.max_pos)
        self.margin_target = self.max_pos

        self.peak = None              # highest price seen while holding
        self.mids = []                # our own memory of mid prices
        self.excitement = 0.0         # smoothed group-chat mood (-1..+1)
        self.fear_steps = 0           # consecutive steps of heavy selling while underwater
        self.cooldown = 0             # after a margin call we lick our wounds
        self.on_margin = False

    # ---------- helpers ----------
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _chat_mood(self, obs):
        """What the group chat is saying: buyer- vs seller-initiated flow."""
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        v = np.asarray(vols[-30:], dtype=float)
        tot = np.sum(np.abs(v))
        if tot <= 0:
            return 0.0
        return float(np.sum(v) / tot)

    def _momentum(self, obs):
        """Is the price going up like the neighbours say?"""
        prices = obs.get("trade_prices") or []
        if len(prices) >= 10:
            p = np.asarray(prices, dtype=float)
            short = np.mean(p[-5:])
            long_ = np.mean(p)
            if long_ > 0:
                return float((short - long_) / long_)
        if len(self.mids) >= 10:
            short = np.mean(self.mids[-5:])
            long_ = np.mean(self.mids[-30:])
            if long_ > 0:
                return float((short - long_) / long_)
        return 0.0

    def _buy(self, orders, qty, typ, price=None):
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": "buy", "type": typ, "qty": int(q)}
            if typ == "limit":
                o["price"] = self._round(price)
            orders.append(o)
            qty -= q

    def _sell(self, orders, qty, typ, price=None):
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": "sell", "type": typ, "qty": int(q)}
            if typ == "limit":
                o["price"] = self._round(price)
            orders.append(o)
            qty -= q

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = obs.get("mid")
            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")
            pos = int(obs.get("position", 0))

            if mid is None or not math.isfinite(mid) or mid <= 0:
                return orders
            if best_bid is None or not math.isfinite(best_bid) or best_bid <= 0:
                best_bid = mid - self.tick
            if best_ask is None or not math.isfinite(best_ask) or best_ask <= 0:
                best_ask = mid + self.tick

            self.mids.append(mid)
            if len(self.mids) > 200:
                self.mids = self.mids[-200:]

            mood = self._chat_mood(obs)
            mom = self._momentum(obs)
            # The chat gets louder when flow and price agree; it remembers for a while.
            signal = 0.6 * mood + 0.4 * float(np.clip(mom * 200.0, -1.0, 1.0))
            self.excitement = 0.8 * self.excitement + 0.2 * signal

            # Track the peak while we hold: that's "what it's really worth".
            if pos > 0:
                self.peak = mid if self.peak is None else max(self.peak, mid)
            else:
                self.peak = None
                self.on_margin = False

            drawdown = 0.0
            if self.peak:
                drawdown = (self.peak - mid) / self.peak

            # Fear only builds when we're deep underwater AND everyone is dumping.
            if pos > 0 and drawdown > 0.08 and mood < -0.4:
                self.fear_steps += 1
            elif self.fear_steps > 0:
                self.fear_steps -= 1

            # ---- Margin call / capitulation: the broker forces us out ----
            margin_call = self.on_margin and drawdown > 0.12
            capitulation = drawdown > 0.18 and self.fear_steps >= 8
            if pos > 0 and (margin_call or capitulation):
                if margin_call and not capitulation:
                    # Broker sells the borrowed part first
                    excess = max(0, pos - self.base_target)
                    if excess > 0:
                        self._sell(orders, excess, "market")
                    self.on_margin = False
                    if excess > 0:
                        return orders
                # Full panic: the whole building is selling now
                self._sell(orders, pos, "market")
                self.cooldown = 40
                self.fear_steps = 0
                self.excitement = 0.0
                return orders

            if self.cooldown > 0:
                self.cooldown -= 1
                # Even in cooldown, if the chat is roaring again, we can't resist
                if self.excitement < 0.5:
                    return orders
                self.cooldown = 0

            # ---- Decide how much we want to own ----
            if self.excitement > 0.35:
                target = self.margin_target        # everyone's borrowing, so do we
                self.on_margin = True
            elif self.excitement > 0.1:
                target = max(self.base_target, pos)
            elif pos > 0:
                target = pos                       # hold through dips; support will come
            else:
                target = 0

            target = min(target, self.max_pos)
            want = target - pos

            if want > 0:
                if self.excitement > 0.35:
                    # FOMO: chase with market orders, a big chunk each step
                    self._buy(orders, min(want, 3 * self.max_qty), "market")
                else:
                    # Steady accumulation, paying up a little
                    self._buy(orders, min(want, 2 * self.max_qty), "limit", best_ask)

            # ---- Buy the dip: the national team will step in ----
            if (pos > 0 and 0.02 < drawdown < 0.12 and self.fear_steps < 4
                    and pos < self.max_pos and len(orders) < self.max_orders):
                room = self.max_pos - pos - max(0, want)
                if room > 0:
                    dip_qty = min(room, self.max_qty)
                    self._buy(orders, dip_qty, "limit", best_bid)

            # ---- Very rarely take a little profit: only when the chat itself cools
            #      after a big run and we're on margin ----
            if (pos > self.base_target and self.on_margin and self.excitement < -0.2
                    and drawdown < 0.03 and len(orders) < self.max_orders):
                trim = min(pos - self.base_target, self.max_qty)
                if trim > 0:
                    self._sell(orders, trim, "limit", best_ask)
                    self.on_margin = (pos - trim) > self.base_target

        except Exception:
            return []
        return orders
