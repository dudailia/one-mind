# Strategy: Scheduled parent-order execution agent that works randomly sized, alternating-direction inventory programs on a TWAP-style clock (independent of price signals), filling passively at or inside the touch and topping up with small market orders only when it falls behind schedule or the opposite queue is thin.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.rng = np.random.RandomState(9173)
        self.last_mid = None
        self.last_pos = None
        self.idle = 0
        # parent program state
        self.prog_start_pos = 0
        self.prog_end = None
        self.prog_len = 1
        self.prog_t = 0
        self.last_sign = 1 if self.rng.rand() < 0.5 else -1

    def _round(self, x):
        return round(round(x / self.tick) * self.tick, 2)

    def _new_program(self, pos):
        # mostly alternate direction; sometimes repeat with a smaller size
        if self.rng.rand() < 0.8:
            sign = -self.last_sign
        else:
            sign = self.last_sign
        self.last_sign = sign
        level = int(self.rng.randint(35, 96))
        end = sign * level
        if abs(end - pos) < 20:
            end = -end if abs(-end - pos) >= 20 else int(max(-self.max_pos, min(self.max_pos, pos - sign * 40)))
        self.prog_end = int(max(-self.max_pos + 5, min(self.max_pos - 5, end)))
        self.prog_start_pos = pos
        dist = abs(self.prog_end - pos)
        # pace: roughly 1.5-4 shares per step
        rate = 1.5 + 2.5 * self.rng.rand()
        self.prog_len = int(max(12, min(90, dist / rate)))
        self.prog_t = 0

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            pos = int(obs.get("position", 0))
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            mid = obs.get("mid")
            if mid is None or not np.isfinite(mid) or mid <= 0:
                if bb and ba:
                    mid = 0.5 * (bb + ba)
                elif self.last_mid is not None:
                    mid = self.last_mid
                else:
                    return []
            self.last_mid = mid

            if self.last_pos is None or pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            if self.prog_end is None:
                self._new_program(pos)

            self.prog_t += 1
            frac = min(1.0, self.prog_t / float(self.prog_len))
            scheduled = self.prog_start_pos + (self.prog_end - self.prog_start_pos) * frac
            remaining = self.prog_end - pos

            # program completion (or stale overrun) -> start the next one
            if (frac >= 1.0 and abs(remaining) <= 2) or self.prog_t > self.prog_len * 2 + 20:
                self._new_program(pos)
                frac = min(1.0, 1.0 / float(self.prog_len))
                self.prog_t = 1
                scheduled = self.prog_start_pos + (self.prog_end - self.prog_start_pos) * frac
                remaining = self.prog_end - pos

            direction = 1 if remaining > 0 else (-1 if remaining < 0 else 0)
            behind = (scheduled - pos) * direction  # >0 means we lag the schedule

            if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba) or ba <= bb:
                bb = mid - self.tick
                ba = mid + self.tick
            spread = ba - bb

            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            opp_q = 0.0
            if direction > 0 and asks:
                opp_q = float(asks[0][1])
            elif direction < 0 and bids:
                opp_q = float(bids[0][1])
            same_levels = bids if direction > 0 else asks
            avg_q = 0.0
            if same_levels:
                avg_q = float(np.mean([float(l[1]) for l in same_levels]))

            if direction == 0:
                return []

            side = "buy" if direction > 0 else "sell"
            n = 0

            # aggressive top-up when behind schedule, idle, or the opposite queue is thin and spread tight
            take = 0
            if behind >= 4:
                take = int(min(self.max_qty, max(1, math.ceil(behind * 0.6))))
            elif self.idle >= 2:
                take = int(min(3, abs(remaining)))
            elif spread <= 1.5 * self.tick and 0 < opp_q <= max(2.0, 0.5 * avg_q) and behind > 0:
                take = int(min(self.max_qty, max(1, min(abs(remaining), int(opp_q)))))
            take = int(min(take, abs(remaining)))
            if take > 0:
                orders.append({"side": side, "type": "market", "qty": take})
                n += 1

            # passive slice for the rest of what's due plus a little lookahead
            due = abs(remaining) - take
            if due > 0 and n < self.max_orders:
                ahead = max(0.0, -behind)
                pq = int(min(self.max_qty, due, max(1, round(3 + max(0.0, behind) - 0.5 * ahead))))
                if pq > 0:
                    if direction > 0:
                        px = bb + self.tick if spread > 2.5 * self.tick else bb
                    else:
                        px = ba - self.tick if spread > 2.5 * self.tick else ba
                    orders.append({"side": side, "type": "limit", "price": self._round(px), "qty": pq})
                    n += 1
        except Exception:
            return []
        return orders
