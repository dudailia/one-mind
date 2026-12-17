# Strategy: Fades the gap between the mid price and the volume-weighted average of the last 50 tape trades, with the depth-imbalance component removed, holding contrarian positions for roughly 20-60 steps and resizing smoothly toward a target that leans against the mid's stretch away from tape VWAP.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.sig = 0.0
        self.alpha = 0.06          # ~11-step half-life -> roughly 20-60 step holds
        self.gain = 1.6
        # online regression of raw tape signal on depth imbalance (to strip it out)
        self.reg_rate = 0.02
        self.e_sd = 0.0
        self.e_dd = 1e-3
        self.e_s = 0.0
        self.e_d = 0.0
        self.dev_scale = None

    def _depth_imbalance(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        wb = 0.0
        wa = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                wb += float(lvl[1]) / (1.0 + i)
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                wa += float(lvl[1]) / (1.0 + i)
            except Exception:
                pass
        tot = wb + wa
        if tot <= 0:
            return 0.0
        return (wb - wa) / tot

    def _tape_dev(self, obs, mid):
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        n = min(len(prices), len(vols))
        if n < 10:
            return None
        p = np.asarray(prices[-n:], dtype=float)
        av = np.abs(np.asarray(vols[-n:], dtype=float))
        tot = float(av.sum())
        if tot <= 0:
            return None
        vwap = float((p * av).sum() / tot)
        return mid - vwap

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0) or 0)
            if mid <= 0 or best_bid <= 0 or best_ask <= 0 or best_ask < best_bid:
                return orders

            dev = self._tape_dev(obs, mid)
            if dev is None:
                dev = 0.0
            # adaptive scale of the deviation (EMA of absolute deviation)
            ad = max(abs(dev), self.tick * 0.5)
            if self.dev_scale is None:
                self.dev_scale = max(ad, self.tick)
            else:
                self.dev_scale = 0.97 * self.dev_scale + 0.03 * ad
            z = dev / max(self.dev_scale, self.tick * 0.5)
            z = max(-3.0, min(3.0, z))
            raw = -z / 1.5  # fade: mid stretched above tape VWAP -> lean short

            # remove the part of the raw signal explained by book depth imbalance
            d = self._depth_imbalance(obs)
            r = self.reg_rate
            self.e_s = (1 - r) * self.e_s + r * raw
            self.e_d = (1 - r) * self.e_d + r * d
            ds = d - self.e_d
            ss = raw - self.e_s
            self.e_sd = (1 - r) * self.e_sd + r * ss * ds
            self.e_dd = (1 - r) * self.e_dd + r * ds * ds
            beta = self.e_sd / max(self.e_dd, 1e-4)
            beta = max(-5.0, min(5.0, beta))
            resid = raw - beta * ds

            self.sig = (1.0 - self.alpha) * self.sig + self.alpha * resid
            target = self.max_pos * math.tanh(self.gain * self.sig)
            target = int(round(max(-self.max_pos, min(self.max_pos, target))))

            delta = target - pos
            if delta == 0:
                return orders

            side = "buy" if delta > 0 else "sell"
            spread = best_ask - best_bid
            qty_left = min(abs(delta), self.max_qty * 2)
            n_orders = 0
            while qty_left > 0 and n_orders < min(2, self.max_orders):
                q = min(self.max_qty, qty_left)
                if spread <= 3 * self.tick + 1e-9 or abs(delta) >= 15:
                    price = best_ask if side == "buy" else best_bid
                else:
                    price = (best_bid + self.tick) if side == "buy" else (best_ask - self.tick)
                price = round(round(price / self.tick) * self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
                qty_left -= q
                n_orders += 1
        except Exception:
            return []
        return orders
