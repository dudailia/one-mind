import math
import numpy as np


class Strategy:
    """
    Toronto bank desk, 2014. The open is amateur hour; I sell it to them.

    Overnight news and retail market orders hit the book at the bell and push
    the price too far from where it settled. I watch the first stretch of the
    session, measure how far the open has run from the prior anchor relative to
    normal noise, and when the move is overdone and the flow starts to tire,
    I take the other side. I scale in, take profit on the reversion, cut it if
    it keeps running, and I am flat by midday. No risk into the close.
    Desk limits are strict: I never use the full position limit.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Session clock (in steps)
        self.observe_steps = 15      # let the opening rush print
        self.entry_end = 150         # stop looking for new fades after this
        self.midday = 400            # flat by here, done for the day

        # Risk, moderate: desk limit is a fraction of the exchange limit
        self.desk_limit = int(0.6 * self.max_pos)
        self.base_size = int(0.35 * self.max_pos)

        # Signal parameters
        self.z_entry = 2.0           # opening move must be this many sigmas
        self.retrace_tp = 0.55       # take profit after this fraction of reversion
        self.stop_ext = 0.6          # stop if move extends this much beyond the extreme

        # State
        self.anchor = None
        self.mids = []
        self.phase = "observe"       # observe -> watch -> fade -> done
        self.direction = 0           # +1 long (fading a drop), -1 short (fading a rally)
        self.extreme = None
        self.move_ref = 0.0
        self.target = 0
        self.tp_price = None
        self.stop_price = None
        self.hi = None
        self.lo = None

    # ---------------------------------------------------------------- helpers
    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _sigma(self):
        if len(self.mids) < 5:
            return self.tick * 2.0
        d = np.diff(np.asarray(self.mids[-200:], dtype=float))
        s = float(np.std(d)) if d.size > 1 else 0.0
        return max(s, self.tick * 0.5)

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 10)

    def _flatten(self, position, orders):
        qty = abs(position)
        side = "sell" if position > 0 else "buy"
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        return orders

    def _flow_imbalance(self, vols, n=20):
        if not vols:
            return 0.0
        v = np.asarray(vols[-n:], dtype=float)
        tot = float(np.sum(np.abs(v)))
        if tot <= 0:
            return 0.0
        return float(np.sum(v)) / tot

    # ---------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            step = int(obs.get("step", 0))
            mid = obs.get("mid")
            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")
            position = int(obs.get("position", 0))
            prices = list(obs.get("trade_prices", []) or [])
            vols = list(obs.get("trade_volumes", []) or [])

            if not self._valid(mid):
                if self._valid(best_bid) and self._valid(best_ask):
                    mid = 0.5 * (float(best_bid) + float(best_ask))
                elif prices:
                    mid = float(prices[-1])
                else:
                    # No price at all: just get flat if we can
                    if position != 0 and self.phase == "done":
                        return self._flatten(position, orders)
                    return orders
            mid = float(mid)
            self.mids.append(mid)
            if len(self.mids) > 1000:
                self.mids = self.mids[-1000:]

            # Anchor: where it settled before the rush (yesterday's tape)
            if self.anchor is None:
                if len(prices) >= 3:
                    k = min(10, len(prices))
                    self.anchor = float(np.median(np.asarray(prices[:k], dtype=float)))
                else:
                    self.anchor = mid
                self.hi = mid
                self.lo = mid

            self.hi = max(self.hi, mid)
            self.lo = min(self.lo, mid)

            # ---------------- after midday: flat and done
            if step >= self.midday:
                self.phase = "done"
            if self.phase == "done":
                if position != 0:
                    self._flatten(position, orders)
                return orders

            # ---------------- observe the opening rush
            if self.phase == "observe":
                if step >= self.observe_steps:
                    self.phase = "watch"
                else:
                    return orders

            sigma = self._sigma()
            spread = float(obs.get("spread", 0.0) or 0.0)
            if not math.isfinite(spread) or spread < 0:
                spread = self.tick

            # ---------------- look for an overextended open to fade
            if self.phase == "watch":
                if step > self.entry_end:
                    self.phase = "done"
                    if position != 0:
                        self._flatten(position, orders)
                    return orders

                move = mid - self.anchor
                horizon = max(step, 1)
                threshold = max(self.z_entry * sigma * math.sqrt(horizon),
                                5 * self.tick + spread)
                if abs(move) >= threshold:
                    up = move > 0
                    extreme = self.hi if up else self.lo
                    ext_move = extreme - self.anchor
                    pullback = (extreme - mid) / ext_move if ext_move != 0 else 0.0
                    imb = self._flow_imbalance(vols, 20)
                    chasing = imb if up else -imb
                    # Wait for the amateurs to run out of steam
                    tired = pullback >= 0.12 or chasing < 0.25
                    if tired:
                        self.direction = -1 if up else 1
                        self.extreme = extreme
                        self.move_ref = ext_move
                        strength = min(abs(move) / threshold, 2.0)
                        self.target = int(min(self.desk_limit,
                                              max(self.max_qty, round(self.base_size * strength))))
                        self.tp_price = self.anchor + ext_move * (1.0 - self.retrace_tp)
                        self.stop_price = extreme + ext_move * self.stop_ext
                        self.phase = "fade"

            # ---------------- manage the fade
            if self.phase == "fade":
                d = self.direction
                # Stop: the move kept running, desk says cut it and walk away
                stopped = (d < 0 and mid >= self.stop_price) or (d > 0 and mid <= self.stop_price)
                # Profit: reversion has come back to us
                took_profit = (d < 0 and mid <= self.tp_price) or (d > 0 and mid >= self.tp_price)
                if stopped or took_profit:
                    self.phase = "done"
                    if position != 0:
                        self._flatten(position, orders)
                    return orders

                # Build toward target while still in the entry window
                if step <= self.entry_end:
                    want = d * self.target
                    gap = want - position
                    if gap * d > 0:
                        remaining = abs(gap)
                        side = "buy" if d > 0 else "sell"
                        # Some aggression when the move is still far from the anchor
                        dist = abs(mid - self.anchor) / max(abs(self.move_ref), self.tick)
                        if dist > 0.85 and remaining > 0 and len(orders) < self.max_orders:
                            q = min(self.max_qty // 2 or 1, remaining)
                            orders.append({"side": side, "type": "market", "qty": int(q)})
                            remaining -= q
                        # Sell it to them passively at the touch
                        if remaining > 0 and len(orders) < self.max_orders:
                            if d < 0 and self._valid(best_ask):
                                px = self._round(float(best_ask))
                            elif d > 0 and self._valid(best_bid):
                                px = self._round(float(best_bid))
                            else:
                                px = None
                            if px is not None:
                                q = min(self.max_qty, remaining)
                                orders.append({"side": side, "type": "limit",
                                               "price": px, "qty": int(q)})
                                remaining -= q
                        # A second layer one tick deeper
                        if remaining > 0 and len(orders) < self.max_orders:
                            if d < 0 and self._valid(best_ask):
                                px = self._round(float(best_ask) + self.tick)
                                orders.append({"side": "sell", "type": "limit",
                                               "price": px, "qty": int(min(self.max_qty, remaining))})
                            elif d > 0 and self._valid(best_bid):
                                px = self._round(float(best_bid) - self.tick)
                                if px > 0:
                                    orders.append({"side": "buy", "type": "limit",
                                                   "price": px, "qty": int(min(self.max_qty, remaining))})

                # Rest a passive take-profit order near target while holding
                if position != 0 and len(orders) < self.max_orders:
                    exit_side = "sell" if position > 0 else "buy"
                    if (exit_side == "buy" and d < 0) or (exit_side == "sell" and d > 0):
                        px = self._round(self.tp_price)
                        if px > 0:
                            orders.append({"side": exit_side, "type": "limit", "price": px,
                                           "qty": int(min(self.max_qty, abs(position)))})

            # Safety: never exceed desk limit
            if abs(position) > self.desk_limit and len(orders) < self.max_orders:
                excess = abs(position) - self.desk_limit
                side = "sell" if position > 0 else "buy"
                orders = [o for o in orders if o["side"] == side]
                orders.insert(0, {"side": side, "type": "market",
                                  "qty": int(min(self.max_qty, excess))})
                orders = orders[:self.max_orders]

            return orders
        except Exception:
            return []
