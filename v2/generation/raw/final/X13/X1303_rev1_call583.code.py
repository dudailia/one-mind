# Strategy: Inventory-neutral spread-capture market maker that quotes passive bids and asks at or inside the touch, skews quotes and sizes against its inventory, widens in volatile bursts, and flattens fill-driven inventory within ~10 steps using small market unwinds, with no directional price signal.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Inventory controls (short holding horizon, no price-level view)
        self.soft_limit = 25          # above this, actively unwind with market orders
        self.unwind_frac = 0.2        # fraction of excess inventory unwound per step
        self.skew_ticks = 3.0         # quote skew at full inventory, in ticks

        # Short volatility estimate used only to widen quotes
        self.vol_a = 2.0 / (20 + 1)
        self.prev_mid = None
        self.abs_move = None

        self.last_pos = 0
        self.idle_steps = 0
        self.pulse_dir = 1

    def _rp(self, x):
        return round(round(x / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            tick = self.tick
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            mid = obs.get("mid")
            try:
                mid = float(mid)
            except Exception:
                mid = float("nan")
            bb = float(bb) if bb is not None else float("nan")
            ba = float(ba) if ba is not None else float("nan")

            if not math.isfinite(mid) or mid <= 0:
                if math.isfinite(bb) and math.isfinite(ba) and bb > 0 and ba > 0:
                    mid = 0.5 * (bb + ba)
                else:
                    return []
            if not math.isfinite(bb) or bb <= 0:
                bb = mid - tick
            if not math.isfinite(ba) or ba <= 0:
                ba = mid + tick
            if ba <= bb:
                bb = self._rp(mid - tick)
                ba = self._rp(mid + tick)

            pos = int(obs.get("position", 0))

            # Activity tracking
            if pos != self.last_pos:
                self.idle_steps = 0
            else:
                self.idle_steps += 1
            self.last_pos = pos

            # Short-horizon absolute move estimate (volatility only, no sign)
            if self.prev_mid is None:
                self.prev_mid = mid
                self.abs_move = tick
            else:
                mv = abs(mid - self.prev_mid)
                self.prev_mid = mid
                self.abs_move = (1 - self.vol_a) * self.abs_move + self.vol_a * mv

            spread_ticks = int(round((ba - bb) / tick))
            q = pos / float(self.max_pos)  # inventory fraction in [-1, 1]

            orders = []

            # 1) Inventory unwind with market orders when above soft limit
            excess = abs(pos) - self.soft_limit
            unwound = False
            if excess > 0:
                uq = int(math.ceil(self.unwind_frac * excess)) + 1
                uq = max(1, min(self.max_qty, uq, abs(pos)))
                orders.append({"side": "sell" if pos > 0 else "buy",
                               "type": "market", "qty": uq})
                unwound = True
            elif self.idle_steps >= 2:
                # Keep inventory turning over: nudge toward flat, or pulse when flat
                if pos != 0:
                    uq = min(2, abs(pos))
                    orders.append({"side": "sell" if pos > 0 else "buy",
                                   "type": "market", "qty": uq})
                else:
                    side = "buy" if self.pulse_dir > 0 else "sell"
                    self.pulse_dir = -self.pulse_dir
                    orders.append({"side": side, "type": "market", "qty": 1})
                unwound = True

            # 2) Passive quotes around the touch
            # Base: improve by one tick if the spread allows, else join
            if spread_ticks >= 3:
                bid_p = bb + tick
                ask_p = ba - tick
            else:
                bid_p = bb
                ask_p = ba

            # Widen in volatile bursts (relative to tick)
            vol_ticks = self.abs_move / tick if tick > 0 else 0.0
            widen = 0
            if vol_ticks > 3.0:
                widen = 1
            if vol_ticks > 6.0:
                widen = 2
            bid_p -= widen * tick
            ask_p += widen * tick

            # Inventory skew: long -> lower both quotes (sell more readily), short -> raise
            shift = int(round(self.skew_ticks * q))
            if shift > 0:
                bid_p -= shift * tick
            elif shift < 0:
                ask_p -= shift * tick  # shift negative -> raises ask
            # Lean the opposite side toward the touch to unload faster
            if shift > 0 and spread_ticks >= 2:
                ask_p = min(ask_p, ba - tick)
            elif shift < 0 and spread_ticks >= 2:
                bid_p = max(bid_p, bb + tick)

            bid_p = self._rp(bid_p)
            ask_p = self._rp(ask_p)
            if bid_p >= ask_p:
                bid_p = self._rp(mid - tick)
                ask_p = self._rp(mid + tick)
                if bid_p >= ask_p:
                    ask_p = self._rp(bid_p + tick)

            # Sizes shrink on the side that would add to inventory
            room_buy = self.max_pos - pos
            room_sell = self.max_pos + pos
            bid_q = int(round(self.max_qty * max(0.0, 1.0 - q) * 0.6))
            ask_q = int(round(self.max_qty * max(0.0, 1.0 + q) * 0.6))
            bid_q = max(0, min(self.max_qty, bid_q, room_buy))
            ask_q = max(0, min(self.max_qty, ask_q, room_sell))

            if bid_q > 0 and bid_p > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": bid_p, "qty": bid_q})
            if ask_q > 0 and ask_p > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": ask_p, "qty": ask_q})

            # Second, deeper layer to catch sweeps (smaller size)
            deep_bid = self._rp(bid_p - 2 * tick)
            deep_ask = self._rp(ask_p + 2 * tick)
            dbq = max(0, min(self.max_qty, bid_q // 2, room_buy - bid_q))
            daq = max(0, min(self.max_qty, ask_q // 2, room_sell - ask_q))
            if dbq > 0 and deep_bid > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": deep_bid, "qty": dbq})
            if daq > 0 and deep_ask > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": deep_ask, "qty": daq})

            # Small inventory bleed when not otherwise unwinding: keeps holding
            # horizon short even when fills stall
            if not unwound and abs(pos) >= 8 and (obs.get("step", 0) % 3 == 0):
                orders.append({"side": "sell" if pos > 0 else "buy",
                               "type": "market", "qty": 1})

            return orders[: self.max_orders]
        except Exception:
            return []
