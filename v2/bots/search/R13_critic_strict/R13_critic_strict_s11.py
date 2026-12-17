# Strategy: Volume-clock momentum that goes with mid moves made on above-average unsigned tape activity and fades moves made on thin activity over a ~30-step window, residualized online by RLS against book imbalance, signed flow, 5-step and 30-step returns and the 240-step z-score.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.mids = []
        self.rets = []
        self.wrets = []
        self.flows = []
        self.vbar = None
        self.r2 = None
        self.res2 = 1.0

        self.nf = 6
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.995

        self.tgt = 0.0
        self.prev_pos = 0
        self.idle = 0
        self.win = 30

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        nc, npv = len(cur), len(prev)
        new = nc
        for s in range(nc + 1):
            m = nc - s
            if m == 0:
                new = nc
                break
            if m <= npv and cur[:m] == prev[npv - m:]:
                new = s
                break
        self.prev_trades = cur
        return cur[nc - new:] if new > 0 else []

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            room = self.max_pos - pos
        else:
            room = self.max_pos + pos
        return int(max(0, min(qty, self.max_qty, room)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        spread = float(obs.get("spread", 0.0) or 0.0)
        if mid <= 0 or not math.isfinite(mid):
            return []

        if pos != self.prev_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.prev_pos = pos

        # --- tape: new trades this step ---
        newt = self._new_trades(list(obs.get("trade_prices", []) or []),
                                list(obs.get("trade_volumes", []) or []))
        v_t = float(sum(abs(v) for _, v in newt))
        f_t = float(sum(v for _, v in newt))

        if self.vbar is None:
            self.vbar = max(v_t, 1.0)
        else:
            self.vbar += (v_t - self.vbar) / 100.0
        vbar = max(self.vbar, 1e-3)

        r_t = mid - self.mids[-1] if self.mids else 0.0
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids.pop(0)
        if self.r2 is None:
            self.r2 = max(r_t * r_t, (self.tick * 0.5) ** 2)
        else:
            self.r2 += (r_t * r_t - self.r2) / 100.0
        sd_r = math.sqrt(max(self.r2, 1e-10))

        wgt = min(3.0, max(-1.0, v_t / vbar - 1.0))
        self.rets.append(r_t)
        self.wrets.append(r_t * wgt)
        self.flows.append(f_t)
        for lst in (self.rets, self.wrets, self.flows):
            if len(lst) > 300:
                lst.pop(0)

        n = len(self.mids)
        if n < 40:
            return []

        # --- raw signal: volume-excess-weighted return ---
        S = sum(self.wrets[-self.win:]) / (sd_r * math.sqrt(self.win))

        # --- common factors to strip out ---
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        flow10 = sum(self.flows[-10:]) / (vbar * 10.0 + 1.0)
        ret5 = (mid - self.mids[-6]) / (sd_r * math.sqrt(5.0))
        k30 = min(31, n)
        ret30 = (mid - self.mids[-k30]) / (sd_r * math.sqrt(k30 - 1))
        arr = np.asarray(self.mids[-240:])
        sd240 = float(arr.std())
        z240 = (mid - float(arr.mean())) / sd240 if sd240 > 1e-9 else 0.0

        x = np.array([1.0, imb, flow10, ret5, ret30, z240])
        x = np.clip(x, -10.0, 10.0)
        S = max(-10.0, min(10.0, S))

        # a priori residual, then RLS update
        resid = S - float(self.w @ x)
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        k = Px / denom
        self.w = self.w + k * resid
        self.P = (self.P - np.outer(k, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or not np.all(np.isfinite(self.w)):
            self.w = np.zeros(self.nf)
            self.P = np.eye(self.nf) * 10.0
        self.res2 += (resid * resid - self.res2) / 200.0
        sd_res = math.sqrt(max(self.res2, 1e-6))

        raw = self.max_pos * math.tanh(resid / (1.2 * sd_res)) if n >= 80 else 0.0
        self.tgt = 0.75 * self.tgt + 0.25 * raw
        target = int(round(max(-self.max_pos, min(self.max_pos, self.tgt))))

        # --- execution ---
        orders = []
        gap = target - pos
        if best_bid <= 0 or best_ask <= 0:
            best_bid = mid - max(spread, self.tick) / 2.0
            best_ask = mid + max(spread, self.tick) / 2.0
        improve = spread > 1.5 * self.tick

        def lim_price(side):
            if side == "buy":
                p = best_bid + (self.tick if improve else 0.0)
            else:
                p = best_ask - (self.tick if improve else 0.0)
            return round(round(p / self.tick) * self.tick, 2)

        if gap != 0:
            side = "buy" if gap > 0 else "sell"
            ag = abs(gap)
            if ag >= 12:
                q = self._clip_qty(side, ag, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
                rem = ag - q
                q2 = self._clip_qty(side, rem, pos + (q if side == "buy" else -q))
                if q2 > 0:
                    orders.append({"side": side, "type": "limit",
                                   "price": lim_price(side), "qty": q2})
            elif ag >= 3:
                if self.idle >= 2:
                    q = self._clip_qty(side, ag, pos)
                    if q > 0:
                        orders.append({"side": side, "type": "market", "qty": q})
                else:
                    q = self._clip_qty(side, ag, pos)
                    if q > 0:
                        orders.append({"side": side, "type": "limit",
                                       "price": lim_price(side), "qty": q})
            else:
                q = self._clip_qty(side, ag, pos)
                if q > 0:
                    if self.idle >= 2:
                        orders.append({"side": side, "type": "market", "qty": q})
                    else:
                        orders.append({"side": side, "type": "limit",
                                       "price": lim_price(side), "qty": q})
        elif self.idle >= 2:
            # keep trading: nudge one share in the direction of the signal (or flatten)
            if abs(self.tgt) > 0.5:
                side = "buy" if self.tgt > 0 else "sell"
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if np.random.rand() < 0.5 else "sell"
            q = self._clip_qty(side, 1, pos)
            if q == 0:
                side = "sell" if side == "buy" else "buy"
                q = self._clip_qty(side, 1, pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})

        return orders[: self.max_orders]
