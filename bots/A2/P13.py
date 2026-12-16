import math
import numpy as np


class Strategy:
    """
    Moscow OTC, 1994. Prices mean nothing while they drift; the screen is noise
    the insiders print for each other. When the tape jolts and the jolt has teeth
    (one-sided aggression, outsized prints, a book leaning the same way), somebody
    knows. Get on fast with everything, take the money fast, and if the move
    unwinds, get out: the insider has already left.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.side = 0            # direction of the current "someone knows" bet
        self.target = 0          # desired position
        self.entry_mid = 0.0
        self.entry_step = 0
        self.trigger = 0.0       # size of the jolt that pulled us in (price units)
        self.peak = 0.0          # best favorable excursion since entry
        self.banked = False      # already grabbed half the profit
        self.cool_until = -1

        self.window = 5
        self.jolt_entry = 3.0
        self.max_hold = 60
        self.cooldown = 5

    # ------------------------------------------------------------------ helpers
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _orders(self, pos, target, obs, urgent):
        out = []
        diff = int(target - pos)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        spread = obs.get("spread")
        book_ok = (
            bb is not None and ba is not None and spread is not None
            and math.isfinite(bb) and math.isfinite(ba) and math.isfinite(spread)
            and ba > bb > 0
        )
        while diff != 0 and len(out) < self.maxn:
            q = min(abs(diff), self.maxq)
            if diff > 0:
                if urgent or not book_ok:
                    out.append({"side": "buy", "type": "market", "qty": q})
                else:
                    px = self._round(ba + spread + 3 * self.tick)
                    out.append({"side": "buy", "type": "limit", "price": px, "qty": q})
                diff -= q
            else:
                if urgent or not book_ok:
                    out.append({"side": "sell", "type": "market", "qty": q})
                else:
                    px = self._round(max(self.tick, bb - spread - 3 * self.tick))
                    out.append({"side": "sell", "type": "limit", "price": px, "qty": q})
                diff += q
        return out

    def _footprint(self, obs, mid):
        """Return (direction, jolt, move) if somebody seems to know, else (0, jolt, move)."""
        w = self.window
        hist = np.array(self.mids[-201:-w], dtype=float)
        if len(hist) < 10:
            return 0, 0.0, 0.0
        d = np.abs(np.diff(hist))
        noise = max(float(np.mean(d)), self.tick * 0.5)

        move = mid - self.mids[-1 - w]
        jolt = move / (noise * math.sqrt(w))
        sgn = 1 if move > 0 else (-1 if move < 0 else 0)
        if sgn == 0 or abs(jolt) < self.jolt_entry:
            return 0, jolt, move

        # Still pushing, not already snapping back
        if (mid - self.mids[-2]) * sgn < 0:
            return 0, jolt, move

        # Aggressor flow: who is hitting whom
        tv_all = obs.get("trade_volumes") or []
        tv = np.array(tv_all[-12:], dtype=float) if len(tv_all) else np.zeros(1)
        tot = float(np.sum(np.abs(tv)))
        agg = float(np.sum(tv)) / tot if tot > 0 else 0.0
        if agg * sgn < 0.35:
            return 0, jolt, move

        # Outsized prints: the man with the briefcase
        big = 0.0
        if len(tv_all) >= 5:
            allv = np.abs(np.array(tv_all, dtype=float))
            med = float(np.median(allv)) + 1e-9
            big = float(np.max(np.abs(tv[-5:]))) / med

        # Book leaning the same way
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bd = float(sum(q for _, q in bids)) if bids else 0.0
        ad = float(sum(q for _, q in asks)) if asks else 0.0
        imb = (bd - ad) / (bd + ad) if (bd + ad) > 0 else 0.0

        if big > 2.5 or imb * sgn > 0.15 or abs(jolt) > 5.0:
            return sgn, jolt, move
        return 0, jolt, move

    def _enter(self, sgn, move, mid, step):
        self.side = sgn
        self.target = sgn * self.maxpos
        self.entry_mid = mid
        self.entry_step = step
        self.trigger = max(abs(move), 3 * self.tick)
        self.peak = 0.0
        self.banked = False

    def _flat(self, step):
        self.side = 0
        self.target = 0
        self.banked = False
        self.peak = 0.0
        self.cool_until = step + self.cooldown

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            pos = int(obs.get("position", 0))
            mid = obs.get("mid")
            if mid is None or not math.isfinite(mid) or mid <= 0:
                if not self.mids:
                    return []
                mid = self.mids[-1]
            self.mids.append(float(mid))
            if len(self.mids) > 400:
                self.mids = self.mids[-300:]

            if len(self.mids) < 30:
                return []

            sig, jolt, move = self._footprint(obs, mid)
            urgent = False

            if self.side == 0:
                if pos != 0:
                    # leftover from partial fills; dump it
                    return self._orders(pos, 0, obs, True)
                if sig != 0 and step >= self.cool_until:
                    self._enter(sig, move, mid, step)
            else:
                fav = self.side * (mid - self.entry_mid)
                self.peak = max(self.peak, fav)

                tv_all = obs.get("trade_volumes") or []
                tv = np.array(tv_all[-8:], dtype=float) if len(tv_all) else np.zeros(1)
                tot = float(np.sum(np.abs(tv)))
                agg = float(np.sum(tv)) / tot if tot > 0 else 0.0

                if sig == -self.side:
                    # someone else knows more, and the other way: switch sides
                    self._enter(sig, move, mid, step)
                    urgent = True
                elif fav <= -0.6 * self.trigger:
                    # the move unwound; the insider is gone
                    self._flat(step)
                    urgent = True
                elif step - self.entry_step >= self.max_hold:
                    self._flat(step)
                    urgent = True
                elif fav >= 1.2 * self.trigger:
                    # more than we were owed; take it all
                    self._flat(step)
                    urgent = True
                elif self.banked and (fav < 0.5 * self.peak or agg * self.side < -0.3):
                    self._flat(step)
                    urgent = True
                elif not self.banked and self.peak >= 0.5 * self.trigger:
                    self.banked = True
                    self.target = self.side * (self.maxpos // 2)
                    urgent = True
                elif not self.banked and sig == self.side and abs(pos) < self.maxpos:
                    # still pushing: make sure we are fully on
                    self.target = self.side * self.maxpos

            if pos == self.target:
                return []
            return self._orders(pos, self.target, obs, urgent)
        except Exception:
            return []
