# Strategy: Flow-unexplained drift fader that estimates a rolling Kyle-lambda price-impact coefficient from newly printed signed trade volume, splits recent mid moves into the part caused by trading and the part that happened without trade support (pure quote drift), and holds a contrarian position against the unsupported drift, with conviction damped when trade flow itself is heavy.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = None
        self.prev_mid = None
        self.dms = []
        self.flows = []
        self.resids = []
        self.win = 120
        self.horizon = 15
        self.last_trade_step = 0

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return []
        lp, lc = len(prev), len(cur)
        if lp == 0:
            return cur
        # find smallest shift k such that prev[k:] matches start of cur
        for k in range(lp + 1):
            m = lp - k
            if m > lc:
                continue
            if prev[k:] == cur[:m]:
                return cur[m:]
        return cur

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs["mid"])
        bb = float(obs["best_bid"])
        ba = float(obs["best_ask"])
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []

        new = self._new_trades(prices, vols)
        flow = float(sum(v for _, v in new))

        if self.prev_mid is None or not np.isfinite(mid):
            self.prev_mid = mid
            return []
        dm = mid - self.prev_mid
        self.prev_mid = mid

        self.dms.append(dm)
        self.flows.append(flow)
        if len(self.dms) > self.win:
            self.dms.pop(0)
            self.flows.pop(0)

        d = np.array(self.dms)
        f = np.array(self.flows)
        ff = float(np.dot(f, f))
        ridge = 1e-6 + 0.05 * ff / max(len(f), 1)
        lam = float(np.dot(d, f)) / (ff + ridge) if ff > 0 else 0.0
        lam = max(lam, 0.0)

        resid = dm - lam * flow
        self.resids.append(resid)
        if len(self.resids) > self.win:
            self.resids.pop(0)

        orders = []
        n = len(self.resids)
        target = 0
        if n >= 30:
            r = np.array(self.resids)
            h = min(self.horizon, n)
            U = float(np.sum(r[-h:]))
            sig_r = float(np.std(r)) + 1e-9
            zU = U / (sig_r * math.sqrt(h))

            E = lam * float(np.sum(f[-h:]))
            expl = lam * f
            sig_e = float(np.std(expl)) + 1e-9
            zE = E / (sig_e * math.sqrt(h))
            w = 1.0 / (1.0 + 0.5 * abs(zE))

            target = -self.max_pos * math.tanh(zU / 1.5) * w
            target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        else:
            target = 0

        diff = target - pos
        spread = ba - bb
        if abs(diff) >= 3:
            q = min(abs(diff), self.max_q)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            self.last_trade_step = step
        elif abs(diff) >= 1:
            q = abs(diff)
            if step - self.last_trade_step >= 2:
                orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
                self.last_trade_step = step
            else:
                if diff > 0:
                    px = bb + self.tick if spread > 1.5 * self.tick else bb
                    orders.append({"side": "buy", "type": "limit", "price": self._round_px(px), "qty": int(q)})
                else:
                    px = ba - self.tick if spread > 1.5 * self.tick else ba
                    orders.append({"side": "sell", "type": "limit", "price": self._round_px(px), "qty": int(q)})
        else:
            # on target: keep a small two-sided passive presence to stay active
            if step - self.last_trade_step >= 3 and n >= 30:
                side = "buy" if pos <= 0 else "sell"
                if abs(pos + (1 if side == "buy" else -1)) <= self.max_pos:
                    orders.append({"side": side, "type": "market", "qty": 1})
                    self.last_trade_step = step
            else:
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": self._round_px(bb), "qty": 1})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": self._round_px(ba), "qty": 1})

        return orders[: self.max_orders]
