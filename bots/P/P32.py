import math
import numpy as np


class Strategy:
    """
    'I've seen this movie four times; it ends badly.'

    A veteran Buenos Aires retail trader. Treats every rally as a chance to
    sell paper to the optimists, keeps the book small, and only buys after a
    real panic, when blood is in the street and the sellers are exhausted.
    Longs are bounce trades, sold back quickly. Shorts are the home position,
    but never large, and cut if the market proves him wrong by too much.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Keep exposure small: never use the full limit.
        self.short_cap = int(round(0.40 * self.max_pos))   # home position: modest short
        self.long_cap = int(round(0.20 * self.max_pos))    # panic longs: smaller still

        # Internal memory
        self.mids = []
        self.max_hist = 400
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (10 + 1)
        self.a_slow = 2.0 / (60 + 1)
        self.var = None            # EWMA variance of mid returns
        self.a_var = 2.0 / (50 + 1)

        # Position bookkeeping
        self.avg_short_entry = None
        self.avg_long_entry = None
        self.long_entry_step = None
        self.last_pos = 0
        self.cooldown_until = -1   # after a stop, sit out a while
        self.last_panic_step = -1000

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _clean(self, p):
        return round(p, 2)

    def _update_entries(self, pos, price):
        prev = self.last_pos
        if pos < 0:
            if prev >= 0 or self.avg_short_entry is None:
                self.avg_short_entry = price
            elif pos < prev:
                added = prev - pos
                self.avg_short_entry = (self.avg_short_entry * (-prev) + price * added) / (-pos)
        else:
            self.avg_short_entry = None

        if pos > 0:
            if prev <= 0 or self.avg_long_entry is None:
                self.avg_long_entry = price
                self.long_entry_step = self.step
            elif pos > prev:
                added = pos - prev
                self.avg_long_entry = (self.avg_long_entry * prev + price * added) / pos
        else:
            self.avg_long_entry = None
            self.long_entry_step = None
        self.last_pos = pos

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        self.step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        have_bid = best_bid is not None and np.isfinite(best_bid) and best_bid > 0
        have_ask = best_ask is not None and np.isfinite(best_ask) and best_ask > 0
        if not have_bid:
            best_bid = mid - self.tick
        if not have_ask:
            best_ask = mid + self.tick
        spread = max(best_ask - best_bid, self.tick)

        # --- update state ---
        if self.mids:
            r = math.log(mid / self.mids[-1])
            if self.var is None:
                self.var = r * r
            else:
                self.var = (1 - self.a_var) * self.var + self.a_var * r * r
        self.mids.append(mid)
        if len(self.mids) > self.max_hist:
            self.mids = self.mids[-self.max_hist:]

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

        self._update_entries(pos, mid)

        # Need some history before trusting anything. He has seen false starts.
        if len(self.mids) < 30 or self.var is None:
            return []

        vol = max(math.sqrt(self.var), 1e-5)          # per-step return vol
        price_vol = vol * mid                          # per-step price vol

        # Deviation of price from its slow "fair" level in vol units (over ~20 steps)
        horizon_sd = price_vol * math.sqrt(20.0)
        z = (mid - self.ema_slow) / max(horizon_sd, self.tick)

        # Drawdown from recent high
        window = self.mids[-60:]
        recent_high = max(window)
        recent_low = min(window)
        dd = (mid - recent_high) / max(horizon_sd, self.tick)  # negative in selloff

        # Short-term momentum
        k = min(10, len(self.mids) - 1)
        mom = (mid - self.mids[-1 - k]) / max(price_vol * math.sqrt(k), self.tick)

        # Order flow from recent trades
        vols = obs.get("trade_volumes") or []
        recent_v = vols[-20:]
        buy_v = sum(v for v in recent_v if v > 0)
        sell_v = -sum(v for v in recent_v if v < 0)
        tot_v = buy_v + sell_v
        flow = (buy_v - sell_v) / tot_v if tot_v > 0 else 0.0

        # Book imbalance
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bid_depth = sum(q for _, q in bids[:5])
        ask_depth = sum(q for _, q in asks[:5])
        depth_tot = bid_depth + ask_depth
        book_imb = (bid_depth - ask_depth) / depth_tot if depth_tot > 0 else 0.0

        rally = (z > 1.0 and mom > 0.5) or (z > 1.6) or (mom > 1.5 and flow > 0.3)
        euphoria = z > 2.2 or (mom > 2.5 and flow > 0.5)

        # A true panic: deep drop, heavy one-sided selling. Not just a dip.
        panic = (dd < -2.8 and z < -2.0 and flow < -0.4) or (z < -3.0 and mom < -2.5)
        if panic:
            self.last_panic_step = self.step
        panic_recent = (self.step - self.last_panic_step) <= 3
        # Exhaustion: still deeply down, but selling pressure has eased
        exhaustion = panic_recent and flow > -0.2 and mom > -1.0

        orders = []
        cooling = self.step < self.cooldown_until

        def add(side, typ, qty, price=None):
            qty = int(min(qty, self.max_qty))
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._clean(price)
            orders.append(o)

        # ---------------- risk management first ----------------
        # Short that has gone badly wrong: the optimists won this round. Cut half.
        if pos < 0 and self.avg_short_entry is not None:
            adverse = (mid - self.avg_short_entry) / max(horizon_sd, self.tick)
            if adverse > 3.0:
                cut = max(1, (-pos) // 2)
                add("buy", "market", min(cut, self.max_qty))
                self.cooldown_until = self.step + 40
                return orders

        # Long that keeps falling: the floor gave way again. He expected this. Get out.
        if pos > 0 and self.avg_long_entry is not None:
            adverse = (self.avg_long_entry - mid) / max(horizon_sd, self.tick)
            held = self.step - (self.long_entry_step or self.step)
            if adverse > 1.5:
                add("sell", "market", min(pos, self.max_qty))
                self.cooldown_until = self.step + 30
                return orders
            # Bounce trades are short-lived. Don't marry a rebound.
            if held > 80:
                add("sell", "limit", min(pos, self.max_qty), best_bid)
                return orders

        # ---------------- longs: take profits into the bounce ----------------
        if pos > 0:
            target_hit = (mid >= self.ema_slow) or (self.avg_long_entry is not None and
                          (mid - self.avg_long_entry) > 1.2 * horizon_sd)
            if target_hit or rally:
                # Sell back to whoever believes the bottom is in.
                add("sell", "limit", min(pos, self.max_qty), best_ask if spread > self.tick else best_bid)
            else:
                # Offer above market, patient
                px = self._round_up(max(best_ask, mid + 0.5 * horizon_sd))
                add("sell", "limit", min(pos, self.max_qty), px)

        # ---------------- shorts: cover into panic ----------------
        if pos < 0:
            if panic or exhaustion:
                # Panic is where you buy back what you sold to the optimists.
                cover = min(-pos, self.max_qty)
                add("buy", "limit", cover, best_bid if not panic else self._round_down(best_bid))
                if panic and -pos > self.max_qty:
                    add("buy", "limit", min(-pos - self.max_qty, self.max_qty),
                        self._round_down(best_bid - spread))
            elif z < -1.2:
                # Take some profit on the way down; never ride it all the way.
                add("buy", "limit", min(max(1, (-pos) // 3), self.max_qty), best_bid)
            elif self.avg_short_entry is not None and \
                    (self.avg_short_entry - mid) > 2.0 * horizon_sd:
                add("buy", "limit", min(max(1, (-pos) // 4), self.max_qty), best_bid)

        # ---------------- new longs: only after a true panic ----------------
        if not cooling and pos >= 0 and (panic or exhaustion) and pos < self.long_cap:
            room = self.long_cap - pos
            size = min(room, 4 if panic else 6)   # small; waiting for sellers to finish
            if size > 0:
                # Stand under the falling knife with a low bid, don't chase.
                px = best_bid if exhaustion else self._round_down(best_bid - spread)
                if book_imb > 0.2:
                    px = best_bid
                add("buy", "limit", size, px)

        # ---------------- new shorts: sell strength ----------------
        if not cooling and pos <= 0 and not panic_recent and rally:
            room = self.short_cap + pos   # pos is <= 0
            if room > 0:
                size = 6 if euphoria else 3
                size = min(size, room)
                # Sell to the optimists at their price: on the offer, not hitting bids.
                add("sell", "limit", size, best_ask)
                if euphoria and room - size > 0:
                    # Layer a higher offer for the last believers.
                    px = self._round_up(best_ask + max(spread, 0.5 * price_vol))
                    add("sell", "limit", min(room - size, 4), px)

        # Quietly lean an offer above market while flat-ish and price sits above fair.
        if not cooling and pos <= 0 and not rally and not panic_recent and z > 0.4:
            room = self.short_cap + pos
            if room > 0 and len(orders) < self.max_orders:
                px = self._round_up(max(best_ask + self.tick, mid + 0.8 * horizon_sd))
                add("sell", "limit", min(2, room), px)

        # Safety: never let net intended exposure exceed limits (exchange also enforces).
        return orders
