import math
import numpy as np


class Strategy:
    """
    The Lucky-Number Trader (Taipei branch, 2006).

    Sits at the branch watching the quote board and trusts numbers more than
    news. Eight (ba, sounds like 'fa', prosperity) is the luckiest digit.
    Six (smooth) and nine (long-lasting) are good. Four (si, sounds like
    death) is terrible.

    How the habits become trading rules:
      - Order prices always end in 8 cents.
      - Order sizes are 8 or 6 shares, never 4. The position cap is 88.
      - Does not open new trades on a "death step" (a step number containing
        a 4), or when the last traded price has a 4 in its cents.
      - Red means up on the Taiwan board, and red is lucky. A run of red
        prints, or a price landing on a lucky ending, is a reason to buy.
      - Long only. Retail here rarely shorts.
      - Takes profit at a lucky 8.8% gain, or 1.68% when the price shows 8s.
      - Holds losers (disposition effect) and only gives up at a 9% drawdown,
        never at a 4% one. After giving up, stays out for 18 steps.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.lucky_cap = min(88, self.max_pos)  # never 100, 88 is the number
        self.avg_cost = 0.0
        self.last_pos = 0
        self.last_cash = None
        self.cooldown = 0  # "bad luck" period after taking a loss

    # ---------- numerology helpers ----------
    def _cents(self, price):
        return int(round(price / self.tick))

    def _has_four(self, price):
        c = self._cents(price) % 100
        return (c % 10 == 4) or (c // 10 == 4)

    def _lucky_ending(self, price):
        last = self._cents(price) % 10
        return last in (8, 6, 9)

    def _eights(self, price):
        return str(self._cents(price)).count("8")

    def _step_has_four(self, step):
        return "4" in str(step)

    def _step_blessed(self, step):
        return "8" in str(step) or step % 8 == 0

    def _price_ending_8_at_or_below(self, p):
        c = self._cents(p)
        c -= (c - 8) % 10
        return c * self.tick

    def _price_ending_8_at_or_above(self, p):
        c = self._cents(p)
        c += (8 - c) % 10
        return c * self.tick

    def _lucky_qty(self, want):
        want = max(0, min(int(want), self.max_qty))
        for q in (8, 6):
            if want >= q:
                return q
        if want >= 3:
            return 3  # three (sheng, life) is acceptable
        return want if want in (1, 2) else 0

    # ---------- cost-basis bookkeeping ----------
    def _update_cost(self, pos, cash):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            return
        dpos = pos - self.last_pos
        dcash = cash - self.last_cash
        if pos <= 0:
            self.avg_cost = 0.0
        elif dpos > 0 and self.last_pos >= 0:
            spent = -dcash
            self.avg_cost = (self.avg_cost * self.last_pos + spent) / pos
        elif dpos > 0 and self.last_pos < 0:
            px = -dcash / dpos if dpos else 0.0
            self.avg_cost = px
        self.last_pos = pos
        self.last_cash = cash

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bid = float(obs.get("best_bid", 0.0) or 0.0)
        ask = float(obs.get("best_ask", 0.0) or 0.0)
        mid = float(obs.get("mid", 0.0) or 0.0)
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])

        self._update_cost(pos, cash)
        if self.cooldown > 0:
            self.cooldown -= 1

        if bid <= 0 or ask <= 0 or ask < bid:
            return []
        if mid <= 0:
            mid = 0.5 * (bid + ask)

        last_px = prices[-1] if prices else mid
        orders = []

        # ---- exits for a long position ----
        if pos > 0 and self.avg_cost > 0:
            gain = (bid - self.avg_cost) / self.avg_cost
            # Gave up: 9% drawdown. The lucky 9 makes it bearable.
            if gain <= -0.09:
                remaining = pos
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(self.max_qty, remaining)
                    orders.append({"side": "sell", "type": "market", "qty": q})
                    remaining -= q
                self.cooldown = 18
                return orders
            # Prosperity target hit: sell eagerly at the bid.
            if gain >= 0.088 or (gain >= 0.0168 and self._eights(bid) >= 1):
                q = self._lucky_qty(pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(bid, 2), "qty": q})
            # Below cost: hold and hope. Above cost: leave a lucky offer.
            elif gain > 0:
                px = self._price_ending_8_at_or_above(max(ask, self.avg_cost * 1.008))
                q = self._lucky_qty(min(pos, 8))
                if q > 0 and not self._has_four(px):
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(px, 2), "qty": q})

        # ---- entries (long only) ----
        if self._step_has_four(step):
            return orders  # death step: do not tempt fate
        if self.cooldown > 0 or self._has_four(last_px):
            return orders
        room = self.lucky_cap - pos
        if room <= 0:
            return orders

        # Read the board: red streak (up prints) and buyer-initiated flow.
        red = 0
        for i in range(len(prices) - 1, 0, -1):
            if prices[i] > prices[i - 1]:
                red += 1
            elif prices[i] < prices[i - 1]:
                break
        recent = vols[-8:] if vols else []
        buy_flow = sum(1 for v in recent if v > 0)

        omen = 0
        if red >= 3:
            omen += 2  # red candles are lucky
        if red >= 8:
            omen += 1
        if self._lucky_ending(last_px):
            omen += 1
        if self._eights(last_px) >= 2:
            omen += 2  # 88 on the board
        if self._step_blessed(step):
            omen += 1
        if buy_flow >= 6:
            omen += 1
        # Averaging down on a loser at a lucky price feels like destiny.
        if pos > 0 and self.avg_cost > 0 and mid < self.avg_cost * 0.968 \
                and self._lucky_ending(last_px):
            omen += 1

        if omen < 3:
            return orders

        q = self._lucky_qty(room)
        if q <= 0 or len(orders) >= self.max_orders:
            return orders

        if omen >= 5:
            # Strong sign: chase like the rest of the branch, but at an 8 price.
            px = self._price_ending_8_at_or_above(ask)
            if px - ask > 0.05:
                px = ask  # cannot miss the boat
            orders.append({"side": "buy", "type": "limit",
                           "price": round(px, 2), "qty": q})
        else:
            px = self._price_ending_8_at_or_below(bid)
            if bid - px > 0.05:
                px = self._price_ending_8_at_or_below(ask)
            if px <= 0:
                return orders
            orders.append({"side": "buy", "type": "limit",
                           "price": round(px, 2), "qty": q})

        return orders[: self.max_orders]
