import math


class Strategy:
    """Inventory-aware two-sided market maker for FLSH.

    Quotes inside the touch around a reservation price that is skewed against
    inventory, sizes down on the side that would add to a position, and pulls
    the exposed side when order flow is one-directional or the tape is violent.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.hist = []             # recent mids, in ticks
        self.hist_len = 12
        self.pull_range = 5        # pull everything if mid range over window >= this (ticks)
        self.flow_window = 20      # trades used for order-flow imbalance
        self.flow_pull = 0.6       # |imbalance| above this pulls the exposed side
        self.inv_shift = 2.0       # max reservation-price shift in ticks at full inventory
        self.base_half = 1.0       # base half-spread in ticks

    def on_tick(self, obs: dict) -> list:
        try:
            return self._quote(obs)
        except Exception:
            # Never let an exception disable the strategy for the session.
            return []

    def _qty(self, room: int, scale: float, frac: float) -> int:
        if room <= 0 or scale <= 0.0:
            return 0
        q = math.floor(self.max_qty * scale * frac)
        return int(max(0, min(room, q, self.max_qty)))

    def _quote(self, obs: dict) -> list:
        tick = self.tick
        mid_t = float(obs["mid"]) / tick
        pos = int(obs["position"])
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        # Track mid history (recorded even when quotes are pulled).
        self.hist.append(mid_t)
        if len(self.hist) > self.hist_len:
            del self.hist[0]

        # Violent tape: step aside entirely.
        if len(self.hist) >= 4:
            if max(self.hist) - min(self.hist) >= self.pull_range:
                return []

        # Order-flow imbalance: buyers lifting offers means our asks are about
        # to be picked off, so pull the ask side; and vice versa.
        buy_pull = False
        sell_pull = False
        vols = obs.get("trade_volumes") or []
        recent = vols[-self.flow_window:]
        if recent:
            total = float(sum(abs(v) for v in recent))
            if total > 0.0:
                imb = float(sum(recent)) / total
                if imb > self.flow_pull:
                    sell_pull = True
                elif imb < -self.flow_pull:
                    buy_pull = True

        # Touch in integer ticks.
        if bids:
            bb = int(round(float(bids[0][0]) / tick))
        else:
            bb = int(math.floor(mid_t)) - 1
        if asks:
            ba = int(round(float(asks[0][0]) / tick))
        else:
            ba = int(math.ceil(mid_t)) + 1
        if ba <= bb:
            return []  # locked or crossed book: wait for it to clear

        # Inventory: x in [-1, 1]. Long shifts quotes down to shed inventory,
        # short shifts them up.
        x = 0.0
        if self.max_pos > 0:
            x = max(-1.0, min(1.0, pos / float(self.max_pos)))
        center = mid_t - self.inv_shift * x
        half = self.base_half

        bid_t = math.floor(center - half)
        ask_t = math.ceil(center + half)
        # Join or improve the touch, but never cross into the opposite best.
        bid_t = min(max(bid_t, bb), ba - 1)
        ask_t = max(min(ask_t, ba), bb + 1)
        if ask_t <= bid_t:
            ask_t = bid_t + 1

        # Size by inventory room: shrink the side that would add to risk.
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos
        buy_scale = max(0.0, 1.0 - max(x, 0.0))
        sell_scale = max(0.0, 1.0 + min(x, 0.0))

        cands = []

        if not buy_pull and buy_room > 0 and bid_t > 0:
            q1 = self._qty(buy_room, buy_scale, 1.0)
            if q1 > 0:
                cands.append(("buy", bid_t, q1))
            q2 = min(self._qty(buy_room, buy_scale, 0.5), buy_room - q1)
            if q2 > 0 and bid_t - 1 > 0:
                cands.append(("buy", bid_t - 1, q2))

        if not sell_pull and sell_room > 0 and ask_t > 0:
            q1 = self._qty(sell_room, sell_scale, 1.0)
            if q1 > 0:
                cands.append(("sell", ask_t, q1))
            q2 = min(self._qty(sell_room, sell_scale, 0.5), sell_room - q1)
            if q2 > 0:
                cands.append(("sell", ask_t + 1, q2))

        orders = []
        for side, price_t, qty in cands:
            price = round(price_t * tick, 2)
            if price <= 0.0 or qty <= 0:
                continue
            orders.append({
                "side": side,
                "type": "limit",
                "price": float(price),
                "qty": int(qty),
            })

        return orders[: max(0, self.max_orders)]
