# Strategy: Volatility-regime switcher that fades price deviations from a dispersion-normalized mean when short-term trade-price volatility is calm and follows breakouts when short-term volatility expands, sizing positions inversely to volatility and trading continuously with market and limit orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = 0
        self.idle = 0
        self.ratio_ema = 1.0
        self.disp_ema = None
        self.nudge_dir = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _q(self, q):
        return int(max(0, min(self.max_qty, int(abs(q)))))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        spread = float(obs.get("spread", 0.0) or 0.0)

        # idle tracking (position change detection)
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid <= 0 or bb <= 0 or ba <= 0 or ba <= bb:
            if mid > 0:
                bb = mid - self.tick
                ba = mid + self.tick
            else:
                return []

        tp = obs.get("trade_prices", []) or []
        prices = np.asarray([float(p) for p in tp if p and p > 0], dtype=float)

        orders = []

        # ---------- signal from dispersion & volatility of trade prices ----------
        target = 0.0
        vol_short = 0.0
        if prices.size >= 8:
            lr = np.diff(np.log(prices))
            n_s = min(10, lr.size)
            vol_short = float(np.std(lr[-n_s:])) + 1e-9
            vol_long = float(np.std(lr)) + 1e-9
            ratio = vol_short / vol_long
            self.ratio_ema = 0.7 * self.ratio_ema + 0.3 * ratio

            w = prices[-min(20, prices.size):]
            mean_w = float(np.mean(w))
            disp = float(np.std(w))
            disp = max(disp, self.tick)
            if self.disp_ema is None:
                self.disp_ema = disp
            else:
                self.disp_ema = 0.9 * self.disp_ema + 0.1 * disp

            z = (prices[-1] - mean_w) / disp

            # regime: +1 momentum (vol expansion), -1 mean reversion (calm)
            regime = max(-1.0, min(1.0, (self.ratio_ema - 1.15) / 0.25))
            if abs(regime) < 0.15:
                regime = -0.15  # slight default bias toward mean reversion

            # dispersion compression amplifies conviction (squeeze), expansion damps it
            disp_rel = disp / max(self.disp_ema, self.tick)
            conviction = 1.0 / max(0.6, min(1.8, disp_rel))

            signal = math.tanh(z / 1.2) * regime * conviction
            # volatility targeting: smaller positions when short-term vol is high
            size_scale = max(0.3, min(1.0, 1.0 / max(self.ratio_ema, 1e-6)))
            target = signal * self.max_pos * size_scale
        else:
            target = 0.0

        # risk control: very wide spread -> shrink exposure
        if mid > 0 and spread / mid > 0.01:
            target *= 0.5

        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        diff = target - pos

        n_orders = 0

        # ---------- execution ----------
        if abs(diff) >= 6 or (self.idle >= 2 and diff != 0):
            q = self._q(diff)
            if q > 0:
                orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": q})
                n_orders += 1
        elif diff != 0:
            q = self._q(diff)
            if q > 0:
                if diff > 0:
                    px = self._rp(min(bb + self.tick, ba - self.tick)) if ba - bb > self.tick * 1.5 else self._rp(bb)
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": q})
                else:
                    px = self._rp(max(ba - self.tick, bb + self.tick)) if ba - bb > self.tick * 1.5 else self._rp(ba)
                    orders.append({"side": "sell", "type": "limit", "price": px, "qty": q})
                n_orders += 1
        elif self.idle >= 2:
            # forced activity nudge: small market order, alternating, biased toward flattening
            if pos > 0:
                d = -1
            elif pos < 0:
                d = 1
            else:
                d = self.nudge_dir
                self.nudge_dir = -self.nudge_dir
            orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})
            n_orders += 1

        # ---------- passive volatility-scaled quotes to keep position active ----------
        if mid > 0 and n_orders < self.max_orders - 1:
            width = max(self.tick, mid * vol_short * 1.0, spread * 0.5)
            skew = -(pos - target) / max(1, self.max_pos) * width
            bid_px = self._rp(min(mid - width + skew, ba - self.tick))
            ask_px = self._rp(max(mid + width + skew, bb + self.tick))
            base = 3
            bq = self._q(base + max(0, -diff) // 4 * 0 + (2 if target > pos else 0))
            aq = self._q(base + (2 if target < pos else 0))
            if pos + bq > self.max_pos:
                bq = max(0, self.max_pos - pos)
            if pos - aq < -self.max_pos:
                aq = max(0, pos + self.max_pos)
            if bq > 0 and bid_px > 0 and bid_px < ask_px:
                orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": int(bq)})
            if aq > 0 and ask_px > 0 and ask_px > bid_px:
                orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(aq)})

        return orders[: self.max_orders]
