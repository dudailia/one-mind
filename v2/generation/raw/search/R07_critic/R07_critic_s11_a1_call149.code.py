# Strategy: Jump-diffusion decomposition trader that uses realized versus bipower variation to split FLSH mid returns into discontinuous jumps and continuous drift, fades the decaying jump component while following the volatility-normalized continuous drift, and blends the two by the measured jump share of variance, executing toward the target with market orders for large gaps and passive best-quote orders for small ones, while staying aware of the price band.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.rets = []
        self.win = 60
        self.hist_cap = 400

        self.jump_mem = 0.0          # decayed sum of jump returns
        self.jump_decay = 0.88
        self.cont_ema = 0.0          # EMA of continuous returns
        self.cont_alpha = 2.0 / (40 + 1)
        self.jump_share_ema = 0.2
        self.ref_ema = None          # proxy for exchange reference price
        self.ref_alpha = 2.0 / (300 + 1)

        self.last_pos = 0
        self.idle = 0
        self.prev_target = 0

    # ------------------------------------------------------------------
    def _vol_stats(self):
        r = self.rets[-self.win:]
        n = len(r)
        if n < 10:
            return None, None
        a = np.asarray(r, dtype=float)
        rv = float(np.mean(a * a))
        absr = np.abs(a)
        bv = (math.pi / 2.0) * float(np.mean(absr[1:] * absr[:-1]))
        return rv, bv

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid <= 0 or best_bid <= 0 or best_ask <= 0 or best_ask < best_bid:
            return []

        # reference price proxy
        tp = obs.get("trade_prices") or []
        px_for_ref = float(tp[-1]) if len(tp) > 0 else mid
        if self.ref_ema is None:
            self.ref_ema = px_for_ref
        else:
            self.ref_ema += self.ref_alpha * (px_for_ref - self.ref_ema)

        # returns
        if self.mids:
            prev = self.mids[-1]
            r = math.log(mid / prev) if prev > 0 else 0.0
            self.rets.append(r)
            if len(self.rets) > self.hist_cap:
                self.rets = self.rets[-self.hist_cap:]
        else:
            r = 0.0
        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]

        rv, bv = self._vol_stats()
        self.jump_mem *= self.jump_decay

        if rv is None:
            sigma = max(self.tick / mid, 1e-5)
            target = 0.0
            jump_share = self.jump_share_ema
        else:
            sigma = math.sqrt(max(bv, 1e-12))
            sigma = max(sigma, 0.25 * self.tick / mid)
            # classify latest return
            thresh = 3.2 * sigma
            if abs(r) > thresh:
                # excess over threshold treated as jump, remainder continuous
                j = r - math.copysign(thresh, r)
                c = math.copysign(thresh, r)
                self.jump_mem += j
            else:
                c = r
            self.cont_ema += self.cont_alpha * (c - self.cont_ema)

            js = max(0.0, (rv - bv) / rv) if rv > 1e-14 else 0.0
            self.jump_share_ema += 0.05 * (min(js, 1.0) - self.jump_share_ema)
            jump_share = self.jump_share_ema

        # signals
        fade_sig = math.tanh(-self.jump_mem / (2.0 * sigma))
        trend_t = self.cont_ema * math.sqrt(40.0) / sigma
        trend_sig = math.tanh(trend_t / 1.5)

        # short-horizon drift confirmation from tape sign
        tv = obs.get("trade_volumes") or []
        if len(tv) > 0:
            recent = np.asarray(tv[-15:], dtype=float)
            tot = float(np.sum(np.abs(recent)))
            tape = float(np.sum(recent)) / tot if tot > 0 else 0.0
        else:
            tape = 0.0

        w_fade = 0.35 + 0.9 * jump_share
        w_trend = 0.75 - 0.5 * jump_share
        s = w_fade * fade_sig + w_trend * trend_sig + 0.15 * tape * (1.0 if trend_sig * tape > 0 else 0.3)
        s = max(-1.0, min(1.0, s))

        target = s * self.max_pos

        # price-band awareness
        if self.ref_ema and self.ref_ema > 0:
            dev = (mid - self.ref_ema) / self.ref_ema
            if dev > 0.035 and target > 0:
                target *= max(0.0, (0.048 - dev) / 0.013)
            elif dev < -0.035 and target < 0:
                target *= max(0.0, (dev + 0.048) / 0.013)

        # smooth target slightly
        target = 0.7 * target + 0.3 * self.prev_target
        self.prev_target = target
        tgt = int(round(max(-self.max_pos, min(self.max_pos, target))))

        orders = []
        diff = tgt - pos
        spread = best_ask - best_bid
        tick = self.tick

        def rp(p):
            return round(round(p / tick) * tick, 2)

        if abs(diff) >= 4:
            q = self._clip_qty(abs(diff))
            if q > 0:
                orders.append({"side": "buy" if diff > 0 else "sell",
                               "type": "market", "qty": q})
            rem = abs(diff) - q
            if rem > 0:
                q2 = self._clip_qty(rem)
                if diff > 0:
                    px = best_bid + tick if spread > 1.5 * tick else best_bid
                    orders.append({"side": "buy", "type": "limit", "price": rp(px), "qty": q2})
                else:
                    px = best_ask - tick if spread > 1.5 * tick else best_ask
                    orders.append({"side": "sell", "type": "limit", "price": rp(px), "qty": q2})
        elif diff != 0:
            q = self._clip_qty(abs(diff))
            if self.idle >= 2:
                orders.append({"side": "buy" if diff > 0 else "sell",
                               "type": "market", "qty": q})
            else:
                if diff > 0:
                    px = best_bid + tick if spread > 1.5 * tick else best_bid
                    orders.append({"side": "buy", "type": "limit", "price": rp(px), "qty": q})
                else:
                    px = best_ask - tick if spread > 1.5 * tick else best_ask
                    orders.append({"side": "sell", "type": "limit", "price": rp(px), "qty": q})
        else:
            # at target: keep turning over via small passive two-sided quotes
            if pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": rp(best_bid), "qty": 2})
            if pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": rp(best_ask), "qty": 2})
            if self.idle >= 3:
                # nudge toward signal direction to avoid idling
                side = "buy" if (s > 0 and pos < self.max_pos) or pos <= -self.max_pos else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})

        # passive opposite-side liquidity when moving a lot, kept tiny and away from touch
        if abs(diff) >= 4 and len(orders) < self.max_orders:
            if diff > 0 and pos > -self.max_pos and len(asks) > 1:
                orders.append({"side": "sell", "type": "limit",
                               "price": rp(best_ask + 2 * tick), "qty": 1})
            elif diff < 0 and pos < self.max_pos and len(bids) > 1:
                orders.append({"side": "buy", "type": "limit",
                               "price": rp(best_bid - 2 * tick), "qty": 1})

        return orders[: self.max_orders]
