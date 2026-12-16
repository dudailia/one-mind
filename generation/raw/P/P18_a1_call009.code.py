import math
import numpy as np


class Strategy:
    """
    Retired schoolteacher, Shanghai 2015.
    "Everyone in my building bought, how can it fall?"

    - Follows the crowd: buys when the tape shows everyone buying and price is rising.
    - Gets excited and goes to full margin when the herd is strongly bullish.
    - Holds through dips and even adds, because "support will come".
    - Only sells when the whole building is panicking: a deep drawdown with
      persistent heavy selling. Then dumps everything and sits out for a while.
    - Never shorts. Shorting the market the authorities support is unpatriotic.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.peak_since_entry = None
        self.excitement = 0.0       # builds up when the group chat is buzzing
        self.panic_count = 0        # consecutive steps of heavy selling in a deep hole
        self.cooldown = 0           # steps to sit out after capitulating
        self.last_dip_buy_step = -1000

    # ---------- helpers ----------
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _herd(self, obs):
        """Fraction of recent volume that was buyer-initiated, in [-1, 1]."""
        vols = obs.get("trade_volumes") or []
        recent = vols[-30:]
        if not recent:
            return 0.0
        buy = sum(v for v in recent if v > 0)
        sell = -sum(v for v in recent if v < 0)
        tot = buy + sell
        if tot <= 0:
            return 0.0
        return (buy - sell) / tot

    def _buy_orders(self, obs, qty, aggressive):
        orders = []
        qty = int(qty)
        if qty <= 0:
            return orders
        best_ask = obs.get("best_ask")
        best_bid = obs.get("best_bid")
        n = 0
        while qty > 0 and n < self.max_orders:
            q = min(qty, self.max_qty)
            if aggressive or best_ask is None or not math.isfinite(best_ask):
                orders.append({"side": "buy", "type": "market", "qty": q})
            else:
                # "buy the dip" with a bid a little under the ask
                px = best_bid if (best_bid is not None and math.isfinite(best_bid)) else best_ask
                px = self._round(px + self.tick)
                if px >= best_ask:
                    px = self._round(best_ask)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": q})
            qty -= q
            n += 1
        return orders

    def _sell_all(self, position):
        orders = []
        qty = int(position)
        n = 0
        while qty > 0 and n < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": "sell", "type": "market", "qty": q})
            qty -= q
            n += 1
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))

        self.mids.append(float(mid))
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        # Never short: if somehow short, cover.
        if pos < 0:
            return self._buy_orders(obs, -pos, aggressive=True)

        if len(self.mids) < 10:
            return []

        arr = np.array(self.mids)
        ma_short = float(np.mean(arr[-5:]))
        ma_long = float(np.mean(arr[-40:]))
        ret_short = (arr[-1] / arr[-10] - 1.0) if arr[-10] > 0 else 0.0
        herd = self._herd(obs)

        # Order book: are there more bids than asks? (the neighbours are lining up)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bid_depth = sum(q for _, q in bids)
        ask_depth = sum(q for _, q in asks)
        book_tilt = 0.0
        if bid_depth + ask_depth > 0:
            book_tilt = (bid_depth - ask_depth) / (bid_depth + ask_depth)

        # Excitement in the group chat: decays slowly, builds when everyone is buying
        buzz = 0.6 * herd + 0.2 * book_tilt + (1.0 if ma_short > ma_long else -0.5) * 0.3
        buzz += max(-0.5, min(0.5, ret_short * 50.0))
        self.excitement = 0.9 * self.excitement + 0.1 * buzz

        # Track the peak since we've been holding
        if pos > 0:
            if self.peak_since_entry is None or mid > self.peak_since_entry:
                self.peak_since_entry = mid
        else:
            self.peak_since_entry = None

        drawdown = 0.0
        if self.peak_since_entry:
            drawdown = 1.0 - mid / self.peak_since_entry

        # ---- Capitulation: the whole building is selling and we're deep underwater ----
        if pos > 0 and drawdown > 0.10 and herd < -0.4:
            self.panic_count += 1
        elif self.panic_count > 0:
            self.panic_count -= 1

        if pos > 0 and (self.panic_count >= 6 or drawdown > 0.25):
            self.panic_count = 0
            self.cooldown = 80
            self.excitement = -0.5
            self.peak_since_entry = None
            return self._sell_all(pos)

        if self.cooldown > 0:
            self.cooldown -= 1
            # Licking wounds. Only come back if the crowd is clearly buying again.
            if not (herd > 0.5 and ma_short > ma_long and self.cooldown < 40):
                return []
            self.cooldown = 0

        # ---- Decide target position ----
        target = pos
        if self.excitement > 0.35 and herd > 0.2:
            # Everyone is buying! Borrow on margin, go all in.
            target = self.max_pos
            aggressive = True
        elif self.excitement > 0.15 and herd > 0.0 and ma_short >= ma_long:
            # Neighbours are buying, get in.
            target = max(pos, int(self.max_pos * 0.6))
            aggressive = True
        elif pos > 0 and 0.02 < drawdown < 0.10 and herd > -0.4:
            # A dip. The authorities will support the market. Add a little.
            if step - self.last_dip_buy_step >= 10:
                target = min(self.max_pos, pos + self.max_qty)
                self.last_dip_buy_step = step
            aggressive = False
        else:
            aggressive = False

        # Hold through everything else. No profit-taking: how can it fall?
        need = target - pos
        if need > 0:
            return self._buy_orders(obs, need, aggressive)
        return []
