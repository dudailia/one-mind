# Strategy: Slow anchor-reversion trader that tracks its own ~300-step average of recent trade prices (a proxy for the exchange reference price), converts the mid's volatility-normalised deviation from that anchor into a contrarian target inventory, and works toward it with passive touch-joining limits, escalating to market orders only for large gaps or after short idle spells.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.anchor_len = 300
        self.dev_len = 300
        self.warmup = 40
        self.anchor_buf = []
        self.dev_buf = []
        self.last_pos = None
        self.idle = 0
        self.parity = 1

    def _clip_qty(self, side, qty, pos):
        qty = int(min(qty, self.max_qty))
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        return max(0, int(qty))

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0))
            pos = int(obs.get("position", 0))
            best_bid = float(obs.get("best_bid", mid))
            best_ask = float(obs.get("best_ask", mid))
        except Exception:
            return []
        if not (mid > 0) or math.isnan(mid) or math.isinf(mid):
            return []
        if not (best_bid > 0) or math.isnan(best_bid):
            best_bid = mid - self.tick
        if not (best_ask > 0) or math.isnan(best_ask):
            best_ask = mid + self.tick
        if best_ask <= best_bid:
            best_bid = mid - self.tick / 2.0
            best_ask = mid + self.tick / 2.0

        # idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # anchor sample: mean of the most recent trade prints (fallback mid)
        tp = obs.get("trade_prices") or []
        sample = mid
        if len(tp) > 0:
            recent = [float(p) for p in tp[-10:] if p is not None and p > 0]
            if recent:
                sample = sum(recent) / len(recent)
        self.anchor_buf.append(sample)
        if len(self.anchor_buf) > self.anchor_len:
            self.anchor_buf.pop(0)
        anchor = float(np.mean(self.anchor_buf))

        dev = math.log(mid / anchor) if anchor > 0 else 0.0
        self.dev_buf.append(dev)
        if len(self.dev_buf) > self.dev_len:
            self.dev_buf.pop(0)

        n = len(self.dev_buf)
        if n >= 10:
            sd = float(np.std(self.dev_buf))
        else:
            sd = 0.0
        sd = max(sd, 0.5 * self.tick / mid)
        z = dev / sd

        ramp = min(1.0, n / float(self.warmup))
        target = -self.max_pos * math.tanh(z / 1.5) * ramp
        # deadband on tiny deviations to avoid churning on noise
        if abs(z) < 0.25:
            target *= abs(z) / 0.25
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        gap = target - pos
        orders = []
        tick = self.tick
        spread = best_ask - best_bid

        if gap != 0:
            side = "buy" if gap > 0 else "sell"
            agap = abs(gap)
            if agap >= 20 or (self.idle >= 2 and agap >= 1):
                # aggressive leg for large gaps / to stay active
                q = self._clip_qty(side, max(1, min(agap // 2 if agap >= 20 else agap, self.max_qty)), pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
                rest = agap - q
                if rest > 0:
                    pos_after = pos + (q if side == "buy" else -q)
                    q2 = self._clip_qty(side, rest, pos_after)
                    if q2 > 0:
                        px = best_bid if side == "buy" else best_ask
                        orders.append({"side": side, "type": "limit",
                                       "price": round(px, 2), "qty": q2})
            else:
                # passive: join or improve the touch on our side
                q = self._clip_qty(side, agap, pos)
                if q > 0:
                    if side == "buy":
                        px = best_bid + tick if spread >= 2.5 * tick else best_bid
                    else:
                        px = best_ask - tick if spread >= 2.5 * tick else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": q})
        else:
            if self.idle >= 2:
                # at target but idle: small alternating nudge to keep inventory breathing
                side = "buy" if self.parity > 0 else "sell"
                if self._clip_qty(side, 1, pos) == 0:
                    side = "sell" if side == "buy" else "buy"
                q = self._clip_qty(side, 1, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
                self.parity = -self.parity
            else:
                # light two-sided passive quotes around target
                qb = self._clip_qty("buy", 2, pos)
                qs = self._clip_qty("sell", 2, pos)
                if qb > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(best_bid, 2), "qty": qb})
                if qs > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(best_ask, 2), "qty": qs})

        return orders[: self.max_orders]
