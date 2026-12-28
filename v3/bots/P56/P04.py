import math
import numpy as np


class Strategy:
    """Two-sided market maker. No view. Collect the spread, stay flat,
    widen when the flow is informed, step away when the tape gets violent."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Inventory bands: well inside the exchange limit
        self.soft_pos = max(1, int(0.40 * self.max_pos))   # stop adding here
        self.hard_pos = max(1, int(0.60 * self.max_pos))   # pay to get out here
        self.panic_pos = max(1, int(0.12 * self.max_pos))  # tolerated in a violent tape

        # Volatility of the mid, in ticks per step
        self.fast_vol = 0.0
        self.slow_vol = 0.0
        self.n_moves = 0
        self.warmup = 8

        # Violent tape state
        self.cooldown = 0
        self.cooldown_len = 8

        # Markouts: what informed traders take from us, in ticks per share
        self.pending = []
        self.markout_lag = 5
        self.adverse = 0.0

        self.mids = []
        self.last_mid = None
        self.last_pos = 0

        # Pre-computed recency weights, newest trade last
        self.weights = np.exp(-np.arange(50)[::-1] / 12.0)

    # ---------- measurement ----------

    def _update_vol(self, mid):
        """Update volatility and return True if the latest move was a shock."""
        shock = False
        if self.last_mid is not None:
            move = abs(mid - self.last_mid) / self.tick
            if self.n_moves >= self.warmup:
                shock = move > max(4.0, 5.0 * self.slow_vol)
            self.n_moves += 1
            a_fast = max(0.25, 1.0 / self.n_moves)
            a_slow = max(0.02, 1.0 / self.n_moves)
            self.fast_vol += a_fast * (move - self.fast_vol)
            # Cap what one print can do to the baseline
            capped = move
            if self.n_moves > self.warmup:
                capped = min(move, 4.0 * self.slow_vol + 1.0)
            self.slow_vol += a_slow * (capped - self.slow_vol)
        return shock

    def _update_markouts(self, step, mid, pos):
        """Score our fills a few steps later: did the mid run through us?"""
        self.adverse *= 0.995  # forgive slowly so we never lock ourselves out
        change = pos - self.last_pos
        if change != 0 and self.last_mid is not None:
            side = 1 if change > 0 else -1
            self.pending.append((step, side, self.last_mid))

        keep = []
        for item in self.pending:
            t0, side, ref = item
            if step - t0 >= self.markout_lag:
                loss = -side * (mid - ref) / self.tick
                loss = max(-5.0, min(10.0, loss))
                self.adverse += 0.08 * (loss - self.adverse)
            else:
                keep.append(item)
        self.pending = keep[-50:]

    def _flow(self, volumes):
        """Recency-weighted signed flow imbalance in [-1, 1]."""
        if volumes is None or len(volumes) < 5:
            return 0.0
        v = np.asarray(volumes[-50:], dtype=float)
        w = self.weights[-len(v):]
        total = float(np.sum(w * np.abs(v)))
        if total <= 0:
            return 0.0
        return float(np.sum(w * v)) / total

    # ---------- order helpers ----------

    def _limit(self, side, ticks, qty):
        return {
            "side": side,
            "type": "limit",
            "price": round(ticks * self.tick, 6),
            "qty": int(qty),
        }

    def _market(self, side, qty):
        return {"side": side, "type": "market", "qty": int(qty)}

    # ---------- main loop ----------

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0) or 0)
        step = int(obs.get("step", 0))

        # One-sided or empty book: nothing to lean on, no quotes
        if not bids or not asks:
            self.cooldown = max(self.cooldown, 3)
            return []

        best_bid = float(bids[0][0])
        best_ask = float(asks[0][0])
        if not (math.isfinite(best_bid) and math.isfinite(best_ask)):
            return []
        if best_ask <= best_bid:
            return []

        mid = 0.5 * (best_bid + best_ask)
        shock = self._update_vol(mid)
        self._update_markouts(step, mid, pos)
        self.last_mid = mid
        self.last_pos = pos
        self.mids.append(mid)
        if len(self.mids) > 20:
            self.mids.pop(0)

        flow = self._flow(obs.get("trade_volumes"))

        # Recent drift, in ticks
        back = self.mids[-6] if len(self.mids) >= 6 else self.mids[0]
        drift = (mid - back) / self.tick

        bb = int(round(best_bid / self.tick))
        ba = int(round(best_ask / self.tick))
        spread = ba - bb

        # Is the tape violent?
        if self.n_moves >= self.warmup:
            vol_burst = self.fast_vol > max(2.0, 2.8 * self.slow_vol)
            run = (
                abs(drift) > max(6.0, 7.0 * self.slow_vol)
                and flow * drift > 0
                and abs(flow) > 0.5
            )
            if shock or vol_burst or run:
                self.cooldown = self.cooldown_len

        if self.cooldown > 0:
            self.cooldown -= 1
            return self._shed_only(pos, bb, ba, drift)

        # Let the vol estimate settle before showing a price
        if self.n_moves < self.warmup:
            return []

        return self._quote(pos, bids, asks, bb, ba, spread, flow)

    def _shed_only(self, pos, bb, ba, drift):
        """Quotes are pulled. The only business left is getting flat."""
        if pos == 0:
            return []
        side = "sell" if pos > 0 else "buy"
        qty = min(abs(pos), self.max_qty)
        against = pos * drift < 0

        # Run over with size on: pay the spread and get out
        if abs(pos) > self.panic_pos and against:
            return [self._market(side, qty)]

        # Otherwise offer it out at the touch
        price = ba if pos > 0 else bb
        return [self._limit(side, max(1, price), qty)]

    def _quote(self, pos, bids, asks, bb, ba, spread, flow):
        orders = []

        # Too much inventory even in a calm tape: cross for one clip
        remaining = pos
        if abs(pos) >= self.hard_pos:
            clip = min(self.max_qty, abs(pos) - self.soft_pos)
            if clip > 0:
                if pos > 0:
                    orders.append(self._market("sell", clip))
                    remaining -= clip
                else:
                    orders.append(self._market("buy", clip))
                    remaining += clip

        # Fair value in ticks: mid leaned toward the microprice and the flow
        mid_t = 0.5 * (bb + ba)
        bq = max(0.0, float(bids[0][1]))
        aq = max(0.0, float(asks[0][1]))
        book = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0
        half_mkt = 0.5 * min(spread, 10)
        fair = mid_t + 0.35 * half_mkt * book + 0.35 * half_mkt * flow

        # Half-spread: tight when balanced, wider for vol and adverse selection
        vol = max(self.fast_vol, self.slow_vol)
        half = 0.7 + 0.5 * vol + 0.5 * max(0.0, self.adverse)
        half = max(half, 0.5 * spread - 1.0)

        # Skew the reservation price against inventory
        inv = remaining / float(self.soft_pos)
        inv = max(-1.5, min(1.5, inv))
        reservation = fair - inv * (1.0 + 0.8 * half)

        # Extra room on the side one-way flow is hitting
        lean = max(0.0, abs(flow) - 0.4) * (1.0 + vol)
        bid_half = half + (lean if flow < 0 else 0.0)
        ask_half = half + (lean if flow > 0 else 0.0)

        bid = int(math.floor(reservation - bid_half + 1e-9))
        ask = int(math.ceil(reservation + ask_half - 1e-9))

        # Never improve the touch by more than a tick unless shedding,
        # and never cross with a passive quote
        if remaining >= 0:
            bid = min(bid, bb + 1)
        if remaining <= 0:
            ask = max(ask, ba - 1)
        bid = min(bid, ba - 1)
        ask = max(ask, bb + 1)

        # With real inventory on, keep the exit no worse than the touch
        lot = max(1, self.max_qty // 2)
        if remaining > 2 * lot:
            ask = min(ask, ba)
        elif remaining < -2 * lot:
            bid = max(bid, bb)

        # Our own quotes must not meet; back off the side that adds
        if bid >= ask:
            if remaining > 0:
                bid = ask - 1
            else:
                ask = bid + 1

        # Room left on each side before the soft limit
        buy_room = max(0, self.soft_pos - remaining)
        sell_room = max(0, self.soft_pos + remaining)

        # Adding side shrinks as inventory grows, reducing side stays full
        load = min(1.0, abs(remaining) / float(self.soft_pos))
        add_size = max(1, int(round(self.max_qty * 0.7 * (1.0 - load))))
        shed_size = self.max_qty
        flat_size = max(1, int(round(self.max_qty * 0.7)))

        if remaining > 0:
            buy_size, sell_size = add_size, min(shed_size, max(remaining, flat_size))
        elif remaining < 0:
            buy_size, sell_size = min(shed_size, max(-remaining, flat_size)), add_size
        else:
            buy_size = sell_size = flat_size

        # Two layers a side; the second catches sweeps at a better price
        gap = max(1, int(round(0.5 + vol)))
        for layer in range(2):
            bid_px = bid - layer * gap
            ask_px = ask + layer * gap

            q = min(buy_size, buy_room, self.max_qty)
            if q > 0 and bid_px >= 1:
                orders.append(self._limit("buy", bid_px, q))
                buy_room -= q

            q = min(sell_size, sell_room, self.max_qty)
            if q > 0 and ask_px >= 1:
                orders.append(self._limit("sell", ask_px, q))
                sell_room -= q

        return orders[: self.max_orders]
