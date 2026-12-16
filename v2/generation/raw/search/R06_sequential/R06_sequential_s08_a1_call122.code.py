# Strategy: Price-volume divergence trader that follows a medium-horizon (~40-step) volatility-normalized mid move when traded volume is surging relative to its slow baseline and fades the same move when volume is drying up, executing via joined passive limits and marketable limits with a small cyclical target dither to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_prices = []
        self.prev_vols = []
        self.mids = []
        self.trade_hist = []          # recent new trade prices for band reference
        self.vol_fast = None
        self.vol_slow = None
        self.last_pos = 0
        self.idle = 0
        self.H = 40
        self.mid_keep = 220
        self.target_scale = 0.8 * self.max_pos

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _count_new(self, cp, cv):
        pp, pv = self.prev_prices, self.prev_vols
        n_c, n_p = len(cp), len(pp)
        if n_p == 0:
            return n_c
        for n in range(0, n_c + 1):
            k = n_c - n
            if k > n_p:
                continue
            if k == 0:
                return n_c
            if cp[:k] == pp[n_p - k:] and cv[:k] == pv[n_p - k:]:
                return n
        return n_c

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])

        best_bid = float(bids[0][0]) if bids else (mid - self.tick if mid > 0 else 0.0)
        best_ask = float(asks[0][0]) if asks else (mid + self.tick if mid > 0 else 0.0)
        if not (mid > 0) or not math.isfinite(mid):
            if best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            elif tp:
                mid = float(tp[-1])
            else:
                return []
        if not (best_bid > 0):
            best_bid = mid - self.tick
        if not (best_ask > 0) or best_ask <= best_bid:
            best_ask = best_bid + self.tick

        # ----- new trades & volume clock -----
        n_new = self._count_new(tp, tv)
        new_vol = 0.0
        if n_new > 0:
            for i in range(len(tp) - n_new, len(tp)):
                new_vol += abs(float(tv[i]))
                self.trade_hist.append(float(tp[i]))
            if len(self.trade_hist) > 300:
                self.trade_hist = self.trade_hist[-300:]
        self.prev_prices = tp
        self.prev_vols = tv

        if self.vol_fast is None:
            self.vol_fast = new_vol
            self.vol_slow = max(new_vol, 1e-6)
        else:
            self.vol_fast += (new_vol - self.vol_fast) / 8.0
            self.vol_slow += (new_vol - self.vol_slow) / 120.0

        # ----- price move -----
        self.mids.append(mid)
        if len(self.mids) > self.mid_keep:
            self.mids = self.mids[-self.mid_keep:]

        conviction = 0.0
        if len(self.mids) > self.H + 5 and self.vol_slow > 1e-9:
            arr = np.asarray(self.mids, dtype=float)
            d = np.diff(arr)
            sig = float(np.std(d))
            if sig < self.tick * 0.25:
                sig = self.tick * 0.25
            move = (arr[-1] - arr[-1 - self.H]) / (sig * math.sqrt(self.H))
            ratio = self.vol_fast / self.vol_slow
            regime = max(-1.0, min(1.0, (ratio - 1.0) / 0.4))
            # surge -> follow, drought -> fade
            conviction = math.tanh(0.8 * move) * regime

        base = int(round(conviction * self.target_scale / 5.0)) * 5
        # cyclical dither (period 12 steps) keeps the book active
        dither = 4 if math.sin(2.0 * math.pi * step / 12.0) >= 0 else -4
        target = max(-self.max_pos, min(self.max_pos, base + dither))

        # ----- idle tracking -----
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # ----- price band -----
        if self.trade_hist:
            ref = float(np.mean(self.trade_hist))
        else:
            ref = mid
        lo_band = ref * (1 - 0.0495)
        hi_band = ref * (1 + 0.0495)

        def clip(p):
            return self._rp(min(hi_band, max(lo_band, p)))

        orders = []
        gap = target - pos

        if gap != 0:
            side = "buy" if gap > 0 else "sell"
            mag = abs(gap)
            if mag >= 15:
                # take aggressively through a marketable limit
                q = min(self.max_qty, mag)
                px = best_ask + self.tick if side == "buy" else best_bid - self.tick
                orders.append({"side": side, "type": "limit", "price": clip(px), "qty": int(q)})
                rem = mag - q
                if rem > 0:
                    q2 = min(self.max_qty, rem)
                    px2 = best_bid if side == "buy" else best_ask
                    orders.append({"side": side, "type": "limit", "price": clip(px2), "qty": int(q2)})
            else:
                # join the touch passively
                q = min(self.max_qty, mag)
                px = best_bid if side == "buy" else best_ask
                if best_ask - best_bid > 2.5 * self.tick:
                    px = px + self.tick if side == "buy" else px - self.tick
                orders.append({"side": side, "type": "limit", "price": clip(px), "qty": int(q)})
                if self.idle >= 2:
                    qa = min(2, mag)
                    pxa = best_ask if side == "buy" else best_bid
                    orders.append({"side": side, "type": "limit", "price": clip(pxa), "qty": int(qa)})
        else:
            if self.idle >= 2:
                # nudge to avoid idling: small cross toward the dither direction
                side = "buy" if dither > 0 and pos < self.max_pos else "sell"
                pxa = best_ask if side == "buy" else best_bid
                orders.append({"side": side, "type": "limit", "price": clip(pxa), "qty": 1})

        # position-limit sanity
        out = []
        proj = pos
        for o in orders[: self.max_orders]:
            q = int(o["qty"])
            if o["side"] == "buy":
                q = min(q, self.max_pos - proj)
                if q <= 0:
                    continue
                proj += q
            else:
                q = min(q, self.max_pos + proj)
                if q <= 0:
                    continue
                proj -= q
            o["qty"] = int(q)
            out.append(o)
        return out
