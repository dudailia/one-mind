# Strategy: Trade-size-composition trader that follows the decaying signed flow of unusually large "block" trades while fading small-lot flow, residualized online against total trade flow and short-term mid momentum, so its position reflects only who is trading (size mix) rather than how much or which way price moved.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        # online trade-size distribution (log abs size)
        self.ls_mean = 0.0
        self.ls_var = 1.0
        self.size_init = False

        # flow states
        self.block_flow = 0.0
        self.small_flow = 0.0
        self.total_flow = 0.0
        self.block_decay = math.exp(-math.log(2) / 8.0)
        self.small_decay = math.exp(-math.log(2) / 4.0)
        self.total_decay = math.exp(-math.log(2) / 6.0)
        self.flow_norm = 1.0

        # momentum
        self.mids = []
        self.ret_scale = 1e-3

        # online residualization (EWMA covariances)
        self.reg_a = 0.02
        self.Sxx = np.eye(2) * 1e-3
        self.Sxy = np.zeros(2)
        self.resid_scale = 1e-3

        self.target_s = 0.0
        self.idle = 0
        self.last_pos = 0
        self.flip = 1

    # ---------- helpers ----------
    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if not prev:
            return cur
        lp = len(prev)
        lc = len(cur)
        for s in range(0, lp + 1):
            n = lp - s
            if n > lc:
                continue
            if cur[:n] == prev[s:]:
                return cur[n:]
        return cur

    def _update_flows(self, new):
        b_in = 0.0
        s_in = 0.0
        t_in = 0.0
        for p, v in new:
            try:
                v = float(v)
            except Exception:
                continue
            a = abs(v)
            if a <= 0:
                continue
            ls = math.log(a)
            if not self.size_init:
                self.ls_mean = ls
                self.ls_var = 0.5
                self.size_init = True
            sd = math.sqrt(max(self.ls_var, 1e-6))
            sgn = 1.0 if v > 0 else -1.0
            if ls > self.ls_mean + 0.9 * sd:
                b_in += sgn * a
            else:
                s_in += sgn * a
            t_in += sgn * a
            d = ls - self.ls_mean
            self.ls_mean += 0.03 * d
            self.ls_var = 0.97 * self.ls_var + 0.03 * d * d
        tot_abs = abs(b_in) + abs(s_in)
        self.flow_norm = 0.97 * self.flow_norm + 0.03 * max(tot_abs, 1e-6)
        n = max(self.flow_norm, 1e-6)
        self.block_flow = self.block_decay * self.block_flow + b_in / n
        self.small_flow = self.small_decay * self.small_flow + s_in / n
        self.total_flow = self.total_decay * self.total_flow + t_in / n

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is None and bids:
            best_bid = bids[0][0]
        if best_ask is None and asks:
            best_ask = asks[0][0]
        if mid <= 0 or best_bid is None or best_ask is None:
            return []
        best_bid = float(best_bid)
        best_ask = float(best_ask)

        new = self._new_trades(list(obs.get("trade_prices") or []),
                               list(obs.get("trade_volumes") or []))
        self._update_flows(new)

        # short momentum (5-step log return, normalized)
        self.mids.append(mid)
        if len(self.mids) > 30:
            self.mids.pop(0)
        if len(self.mids) >= 2:
            r1 = math.log(self.mids[-1] / self.mids[-2])
            self.ret_scale = 0.97 * self.ret_scale + 0.03 * max(abs(r1), 1e-6)
        mom = 0.0
        if len(self.mids) >= 6:
            mom = math.log(self.mids[-1] / self.mids[-6]) / (self.ret_scale * math.sqrt(5.0) + 1e-9)

        # composition signal: follow blocks, fade small lots
        raw = self.block_flow - 0.6 * self.small_flow

        # residualize against total flow and momentum
        x = np.array([self.total_flow, mom])
        a = self.reg_a
        self.Sxx = (1 - a) * self.Sxx + a * np.outer(x, x)
        self.Sxy = (1 - a) * self.Sxy + a * x * raw
        try:
            beta = np.linalg.solve(self.Sxx + np.eye(2) * 1e-3, self.Sxy)
        except Exception:
            beta = np.zeros(2)
        resid = raw - float(np.dot(beta, x))
        self.resid_scale = 0.98 * self.resid_scale + 0.02 * max(abs(resid), 1e-6)
        z = resid / (self.resid_scale + 1e-9)

        tgt_raw = self.max_pos * math.tanh(0.6 * z)
        self.target_s = 0.6 * self.target_s + 0.4 * tgt_raw
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

        # activity tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos

        def add(side, typ, qty, price=None):
            qty = int(min(qty, self.max_qty))
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = round(price, 2)
            orders.append(o)

        if abs(diff) >= 8:
            side = "buy" if diff > 0 else "sell"
            rem = abs(diff)
            n = 0
            while rem > 0 and n < 2:
                q = min(rem, self.max_qty)
                add(side, "market", q)
                rem -= q
                n += 1
        elif abs(diff) >= 1:
            if self.idle >= 2:
                add("buy" if diff > 0 else "sell", "market", abs(diff))
            else:
                spread = best_ask - best_bid
                if diff > 0:
                    px = best_bid + self.tick if spread > 2 * self.tick + 1e-9 else best_bid
                    add("buy", "limit", abs(diff), px)
                else:
                    px = best_ask - self.tick if spread > 2 * self.tick + 1e-9 else best_ask
                    add("sell", "limit", abs(diff), px)
        else:
            if self.idle >= 2:
                # keep trading: nudge in signal direction, or alternate if flat signal
                if abs(z) > 0.2:
                    d = 1 if z > 0 else -1
                else:
                    d = self.flip
                    self.flip = -self.flip
                if pos >= self.max_pos - 2:
                    d = -1
                elif pos <= -self.max_pos + 2:
                    d = 1
                add("buy" if d > 0 else "sell", "market", 2)
            else:
                # light passive quote on the signal side to pick up fills
                if z >= 0 and pos < self.max_pos:
                    add("buy", "limit", 2, best_bid)
                elif z < 0 and pos > -self.max_pos:
                    add("sell", "limit", 2, best_ask)

        return orders
