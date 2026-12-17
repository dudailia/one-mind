# Strategy: Trend-pullback trader that uses a ~60-step volatility-normalised drift score to define the prevailing direction, then sizes in only when a short ~5-step pullback moves against that drift (buy dips in uptrends, sell rallies in downtrends), cuts exposure when price over-extends with the trend, and steps inventory toward this conditional target with small market orders plus passive touch-joining limits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.logs = []
        self.cap = 260
        self.trend_win = 60
        self.pull_win = 5
        self.vol_win = 120
        self.last_pos = None
        self.idle = 0
        self.nudge_dir = 1
        self.smooth_target = 0.0

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            room = self.max_pos - pos
        else:
            room = self.max_pos + pos
        q = int(min(qty, self.max_qty, max(room, 0)))
        return q

    def on_tick(self, obs: dict) -> list:
        try:
            pos = int(obs.get("position", 0))
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            mid = obs.get("mid")
            if bb is None or ba is None or mid is None:
                return []
            bb = float(bb)
            ba = float(ba)
            mid = float(mid)
            if not (mid > 0 and bb > 0 and ba > 0) or ba < bb:
                return []

            # idle tracking
            if self.last_pos is not None and pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            self.logs.append(math.log(mid))
            if len(self.logs) > self.cap:
                self.logs = self.logs[-self.cap:]
            n = len(self.logs)

            target = 0.0
            if n >= 12:
                y = np.asarray(self.logs, dtype=float)
                rets = np.diff(y)
                vw = min(self.vol_win, len(rets))
                sig = float(np.std(rets[-vw:]))
                sig = max(sig, 1e-6)

                W = min(self.trend_win, len(rets))
                drift = float(y[-1] - y[-1 - W])
                z = drift / (sig * math.sqrt(W))
                # regime strength: zero inside the noise band, saturating at strong drift
                g = min(max((abs(z) - 0.6) / 1.6, 0.0), 1.0)
                direction = 1.0 if z > 0 else -1.0

                P = min(self.pull_win, len(rets))
                pull = float(y[-1] - y[-1 - P]) / (sig * math.sqrt(P))
                # positive when the short move goes against the drift (a dip in an uptrend)
                counter = -direction * pull
                counter = min(max(counter, -2.0), 2.5)

                # base exposure small; pullbacks build it up, over-extension removes it
                weight = min(max(0.2 + 0.32 * counter, 0.0), 1.0)
                raw = direction * g * weight * self.max_pos
                self.smooth_target = 0.6 * self.smooth_target + 0.4 * raw
                target = self.smooth_target
            else:
                self.smooth_target *= 0.8
                target = self.smooth_target

            target = max(-self.max_pos, min(self.max_pos, target))
            diff = target - pos
            orders = []

            if abs(diff) >= 0.75:
                side = "buy" if diff > 0 else "sell"
                q_mkt = max(1, int(round(abs(diff) * 0.35)))
                q_mkt = min(q_mkt, 6)
                q = self._clip_qty(side, q_mkt, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
                rem = abs(diff) - q
                if rem >= 1:
                    q2 = self._clip_qty(side, min(int(round(rem)), 4), pos + (q if side == "buy" else -q))
                    if q2 > 0:
                        price = bb if side == "buy" else ba
                        orders.append({"side": side, "type": "limit",
                                       "price": round(price, 2), "qty": q2})
            elif self.idle >= 2:
                # keep active: nudge one share toward target, or oscillate around it when aligned
                if abs(diff) > 0.1:
                    side = "buy" if diff > 0 else "sell"
                else:
                    side = "buy" if self.nudge_dir > 0 else "sell"
                    if pos > 0:
                        side = "sell"
                    elif pos < 0:
                        side = "buy"
                    self.nudge_dir = -self.nudge_dir
                q = self._clip_qty(side, 1, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})

            return orders[: self.max_orders]
        except Exception:
            return []
