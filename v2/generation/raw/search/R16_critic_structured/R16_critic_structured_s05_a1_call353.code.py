# Strategy: Fades tape order flow that the price fails to follow (absorption), comparing ~12-step signed trade volume with the mid's response, and holds contrarian positions for roughly 10-30 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_tape = []
        self.prev_mid = None
        self.prev_pos = 0
        self.idle = 0

        self.a_fast = 1.0 / 12.0
        self.a_slow = 1.0 / 150.0

        self.ema_flow = 0.0
        self.ema_absflow = 1e-9
        self.ema_absflow_slow = 1e-9
        self.ema_dmid = 0.0
        self.ema_absdmid = 1e-12
        self.n = 0

    def _new_trades(self, cur):
        prev = self.prev_tape
        n = len(cur)
        if not prev:
            return cur
        lp = len(prev)
        for s in range(lp + 1):
            m = lp - s
            if m <= n and cur[:m] == prev[s:]:
                return cur[m:]
        return cur

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        k = min(len(prices), len(vols))
        cur = [(float(prices[i]), float(vols[i])) for i in range(len(prices) - k, len(prices))]

        new = self._new_trades(cur)
        self.prev_tape = cur
        flow = 0.0
        for _, v in new:
            flow += v

        dmid = 0.0 if self.prev_mid is None or mid <= 0 else mid - self.prev_mid
        if mid > 0:
            self.prev_mid = mid

        af, asl = self.a_fast, self.a_slow
        self.ema_flow += af * (flow - self.ema_flow)
        self.ema_absflow += af * (abs(flow) - self.ema_absflow)
        self.ema_absflow_slow += asl * (abs(flow) - self.ema_absflow_slow)
        self.ema_dmid += af * (dmid - self.ema_dmid)
        self.ema_absdmid += af * (abs(dmid) - self.ema_absdmid)
        self.n += 1

        # position-change tracking for activity
        if pos != self.prev_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.prev_pos = pos

        if bb is None or ba is None or mid <= 0 or self.n < 15:
            return []
        bb = float(bb)
        ba = float(ba)

        flow_z = self.ema_flow / max(self.ema_absflow, 1e-9)
        price_z = self.ema_dmid / max(self.ema_absdmid, 1e-12)
        intensity = min(2.0, self.ema_absflow / max(self.ema_absflow_slow, 1e-9))

        # absorption: flow pushes one way but price does not follow -> fade the flow
        absorption = flow_z - price_z
        raw = -1.2 * absorption * (0.5 + 0.5 * intensity)
        raw = max(-1.0, min(1.0, raw))
        target = int(round(raw * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []
        if diff == 0:
            return orders

        side = "buy" if diff > 0 else "sell"
        qty = min(abs(diff), self.max_qty)
        spread = ba - bb

        if abs(diff) >= 15 or (self.idle >= 2 and abs(diff) >= 1):
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = abs(diff) - qty
            if rem > 0 and len(orders) < self.max_orders:
                q2 = min(rem, self.max_qty)
                px = bb if side == "buy" else ba
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(q2)})
        else:
            if spread >= 2 * self.tick - 1e-9:
                px = bb + self.tick if side == "buy" else ba - self.tick
            else:
                px = bb if side == "buy" else ba
            orders.append({"side": side, "type": "limit",
                           "price": round(px, 2), "qty": int(qty)})
        return orders
