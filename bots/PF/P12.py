import math
import numpy as np


class Strategy:
    """
    Lagos, 2007. The bank stocks are running and the board is thin.
    Whoever shows size moves the price, so we never show it.
    We sit under the market in small lots when the sellers are tired,
    let the crowd chase it up, and hand them our paper while they're excited.
    In this market the patient buyer eats first.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Memory of the tape
        self.ema_fast = None
        self.ema_slow = None
        self.var = None
        self.last_mid = None

        # Book of our own client account
        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = 0.0
        self.peak_since_entry = 0.0

        # Phase: "accumulate" quietly, or "distribute" into the excitement
        self.phase = "accumulate"
        self.distribute_timer = 0

    # ------------------------------------------------------------------ helpers
    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_cost(self, pos, cash):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            return
        dq = pos - self.last_pos
        dc = cash - self.last_cash
        if dq != 0:
            px = -dc / dq if dq != 0 else 0.0
            if px <= 0 or not math.isfinite(px):
                px = self.last_mid if self.last_mid else 0.0
            old = self.last_pos
            if old == 0 or (old > 0) == (dq > 0):
                # adding to the position
                tot = abs(old) + abs(dq)
                if tot > 0:
                    self.avg_cost = (self.avg_cost * abs(old) + px * abs(dq)) / tot
            else:
                # reducing / flipping
                if abs(dq) > abs(old):
                    self.avg_cost = px
            if pos == 0:
                self.avg_cost = 0.0
        self.last_pos = pos
        self.last_cash = cash

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []

        if not math.isfinite(mid) or mid <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif tp:
                mid = float(tp[-1])
            else:
                return []
        if not (bb > 0 and math.isfinite(bb)):
            bb = mid - self.tick
        if not (ba > 0 and math.isfinite(ba)) or ba <= bb:
            ba = bb + self.tick

        self._update_cost(pos, cash)

        # ---- read the tape
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.var = (0.002 * mid) ** 2
        else:
            r = mid - self.last_mid
            self.var = 0.97 * self.var + 0.03 * r * r
            self.ema_fast += 0.15 * (mid - self.ema_fast)
            self.ema_slow += 0.02 * (mid - self.ema_slow)
        self.last_mid = mid
        vol = max(math.sqrt(self.var), self.tick)
        # scale of a "swing" over days-to-weeks
        swing = max(vol * 6.0, 3 * self.tick)

        # order flow: who is pushing?
        n = min(len(tv), 30)
        if n > 0:
            recent = np.asarray(tv[-n:], dtype=float)
            gross = float(np.sum(np.abs(recent))) + 1e-9
            flow = float(np.sum(recent)) / gross  # -1 .. +1
            short_n = min(n, 10)
            sr = recent[-short_n:]
            flow_short = float(np.sum(sr)) / (float(np.sum(np.abs(sr))) + 1e-9)
        else:
            flow = 0.0
            flow_short = 0.0

        # book depth: thin side tells you who's in control
        bid_depth = sum(q for _, q in bids[:5]) if bids else 0
        ask_depth = sum(q for _, q in asks[:5]) if asks else 0
        depth_imb = (bid_depth - ask_depth) / (bid_depth + ask_depth + 1e-9)

        dev = (mid - self.ema_slow) / swing        # stretch vs the slow trend
        mom = (self.ema_fast - self.ema_slow) / swing
        boom = self.ema_slow  # nothing more than a reference

        weakness = (-dev) * 0.6 + (-flow) * 0.6 + (-flow_short) * 0.3
        excitement = dev * 0.6 + flow * 0.5 + flow_short * 0.5 + mom * 0.3

        if pos > 0:
            self.peak_since_entry = max(self.peak_since_entry, mid)
        else:
            self.peak_since_entry = mid

        profit_ticks = 0.0
        if pos > 0 and self.avg_cost > 0:
            profit_ticks = (mid - self.avg_cost) / swing

        # ---- phase decision
        if self.phase == "accumulate":
            if pos > 0 and (
                (excitement > 1.0 and profit_ticks > 0.5)
                or profit_ticks > 2.5
                or (pos >= 0.9 * self.max_pos and excitement > 0.6 and profit_ticks > 0.2)
            ):
                self.phase = "distribute"
                self.distribute_timer = 0
        else:
            self.distribute_timer += 1
            if pos <= 0 or (excitement < -0.3 and self.distribute_timer > 15) or self.distribute_timer > 300:
                self.phase = "accumulate"

        orders = []
        room_long = self.max_pos - pos

        # ---- the broker's stop: the boom can break, margin calls don't wait
        if pos > 0 and self.avg_cost > 0:
            drawdown = (self.avg_cost - mid) / swing
            from_peak = (self.peak_since_entry - mid) / swing
            if drawdown > 4.0 and flow < -0.3:
                q = min(self.max_qty, pos)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                return orders
            if from_peak > 3.0 and profit_ticks > 0 and flow < -0.2:
                # giving back the gains: get out on the bid
                q = min(self.max_qty, pos)
                orders.append({"side": "sell", "type": "limit", "price": self._r(bb), "qty": int(q)})
                return orders

        if self.phase == "accumulate":
            # Quiet buying into weakness. Small lots, never the biggest bid on the board.
            if room_long > 0:
                if weakness > 0.4:
                    aggression = min(1.0, (weakness - 0.4) / 1.2)
                    target_add = int(room_long * (0.3 + 0.5 * aggression))
                elif weakness > 0.0:
                    target_add = int(room_long * 0.15)
                elif pos < 0.3 * self.max_pos and excitement < 0.5:
                    target_add = int(room_long * 0.05)  # keep a toe on the board
                else:
                    target_add = 0

                if target_add > 0:
                    # largest visible bid size: we stay under it so we don't announce ourselves
                    top_q = max([q for _, q in bids[:3]] or [self.max_qty])
                    lot = max(1, min(self.max_qty, int(top_q * 0.6), 4))
                    # Layer bids: join the best bid, then step below to catch the tired sellers
                    levels = [0, 1, 2, 3, 5, 7]
                    if weakness > 1.2 and depth_imb < -0.3:
                        # sellers exhausting into an empty bid: lean one tick in
                        if ba - bb > 2 * self.tick:
                            levels = [-1] + levels
                    remaining = target_add
                    for lv in levels:
                        if remaining <= 0 or len(orders) >= self.max_orders - 1:
                            break
                        px = self._r(bb - lv * self.tick)
                        if px >= ba:
                            px = self._r(ba - self.tick)
                        if px <= 0:
                            break
                        q = min(lot, remaining)
                        orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                        remaining -= q

            # Even while loading, offer a sliver far above in case the crowd runs early
            if pos > 10 and len(orders) < self.max_orders:
                px = self._r(max(ba, mid + 2.5 * swing))
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(min(3, pos))})

        else:
            # Distribution: feed paper into the excitement, at the offer and above.
            if pos > 0:
                heat = max(0.0, excitement)
                frac = min(1.0, 0.25 + 0.3 * heat + 0.1 * max(0.0, profit_ticks))
                to_sell = max(1, int(pos * frac))
                lot = max(1, min(self.max_qty, 5))

                # When the buyers are lifting hard, the offer is where they'll pay us
                if flow_short > 0.5 and heat > 1.2:
                    start_levels = [0, 1, 2, 3, 4, 6, 8]
                else:
                    start_levels = [1, 2, 3, 4, 6, 8, 10]

                remaining = to_sell
                for lv in start_levels:
                    if remaining <= 0 or len(orders) >= self.max_orders - 1:
                        break
                    px = self._r(ba + lv * self.tick)
                    if px <= bb:
                        px = self._r(bb + self.tick)
                    q = min(lot, remaining)
                    orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                    remaining -= q

                # Momentum fading while we still hold a lot: hit the bid with a small lot
                if (flow_short < 0 and mom < 0.2 and pos > 0.5 * self.max_pos
                        and profit_ticks > 0 and len(orders) < self.max_orders):
                    orders.append({"side": "sell", "type": "limit", "price": self._r(bb),
                                   "qty": int(min(self.max_qty, max(1, pos // 5)))})

            # Keep a patient bid well underneath for the next shake-out
            if room_long > 0 and len(orders) < self.max_orders:
                px = self._r(min(bb, mid - 2.0 * swing))
                if px > 0:
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(min(3, room_long))})

        # Never short: this is a long-only boom book on client margin
        clean = []
        sim_pos = pos
        for o in orders[: self.max_orders]:
            q = int(max(0, min(self.max_qty, o["qty"])))
            if q <= 0:
                continue
            if o["side"] == "sell":
                q = min(q, max(0, sim_pos))
                if q <= 0:
                    continue
                sim_pos -= q
            else:
                q = min(q, max(0, self.max_pos - pos))
                if q <= 0:
                    continue
            o["qty"] = q
            clean.append(o)
        return clean
