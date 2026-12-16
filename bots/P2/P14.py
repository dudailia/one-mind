import math
import numpy as np


class Strategy:
    """
    Stairs up, elevator down; I wait for the elevator.

    Sit flat while the tape grinds higher on low volatility. Track how far
    price has stretched above its slow trend: that is the imbalance. When the
    stretched market breaks support with expanding volatility and sellers in
    control, short hard and size up as the drop continues. Cover on a trailing
    rebound, a reclaim of the broken level, or when the move runs out of time.
    No longs. This trader only makes money when things snap.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.max_hist = 600
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (20 + 1)
        self.a_slow = 2.0 / (200 + 1)

        # trade state
        self.in_trade = False
        self.entry_price = 0.0
        self.entry_step = 0
        self.low_since = 0.0
        self.stop_level = 0.0
        self.target = 0
        self.cooldown_until = -1
        self.last_mid = None

    # ------------------------------------------------------------------ utils
    def _clean_mid(self, obs):
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = float("nan")
        if not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            if len(tp) > 0:
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return None
        return mid

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _orders_to(self, target, obs, mid, urgent):
        pos = int(obs.get("position", 0))
        target = max(-self.max_pos, min(self.max_pos, int(target)))
        delta = target - pos
        if delta == 0:
            return []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        try:
            bb = float(bb)
        except Exception:
            bb = float("nan")
        try:
            ba = float(ba)
        except Exception:
            ba = float("nan")
        if not math.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if not math.isfinite(ba) or ba <= 0:
            ba = mid + self.tick

        cross = (4 if urgent else 1) * self.tick
        orders = []
        remaining = abs(delta)
        side = "buy" if delta > 0 else "sell"
        if side == "buy":
            price = self._round(ba + cross)
        else:
            price = self._round(max(self.tick, bb - cross))
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q
        return orders

    # ---------------------------------------------------------------- on_tick
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = self._clean_mid(obs)
        if mid is None:
            return []
        self.last_mid = mid
        pos = int(obs.get("position", 0))

        self.mids.append(mid)
        if len(self.mids) > self.max_hist:
            del self.mids[: len(self.mids) - self.max_hist]

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

        n = len(self.mids)
        if n < 60:
            # Not enough tape yet; only flatten anything left over.
            if pos != 0:
                return self._orders_to(0, obs, mid, True)
            return []

        arr = np.asarray(self.mids[-250:], dtype=float)
        rets = np.diff(np.log(arr))
        long_vol = float(np.std(rets[-200:])) if rets.size > 10 else 1e-4
        long_vol = max(long_vol, 1e-5)
        short_vol = float(np.std(rets[-15:])) if rets.size >= 15 else long_vol
        short_vol = max(short_vol, 1e-6)

        # order flow
        tv = obs.get("trade_volumes") or []
        tv = np.asarray(tv[-20:], dtype=float) if len(tv) else np.zeros(1)
        gross = float(np.sum(np.abs(tv)))
        flow = float(np.sum(tv)) / gross if gross > 0 else 0.0

        # ---- the stairs: how stretched was the climb?
        look_up = min(150, n)
        peak_recent = float(np.max(arr[-look_up:]))
        runup = math.log(peak_recent / max(self.ema_slow, 1e-9))
        runup_z = runup / (long_vol * math.sqrt(100.0))
        # calm climb: fraction of up moves on the way up, low vol
        climb = rets[-150:-20] if rets.size > 40 else rets
        up_frac = float(np.mean(climb > 0)) if climb.size else 0.5

        # ---- the elevator: breakdown signals
        hi40 = float(np.max(arr[-40:]))
        drop = math.log(mid / hi40)
        drop_z = drop / (long_vol * math.sqrt(40.0))
        support_win = arr[-80:-10] if arr.size >= 80 else arr[:-5]
        support = float(np.min(support_win)) if support_win.size else mid
        broke_support = mid < support
        vol_expand = short_vol > 1.3 * long_vol
        sellers = flow < -0.2
        fast_down = self.ema_fast < self.mids[-6] if n > 6 else False

        # ============================ manage open short
        if self.in_trade:
            self.low_since = min(self.low_since, mid)
            trail = max(2.5 * long_vol * math.sqrt(20.0), 4.0 * self.tick / mid)
            bounce = math.log(mid / self.low_since)
            gain = math.log(self.entry_price / mid)
            held = step - self.entry_step

            exit_now = False
            if mid >= self.stop_level:                      # broken level reclaimed
                exit_now = True
            elif gain > 0 and bounce > trail:               # elevator stopped
                exit_now = True
            elif held > 400:                                # time is up
                exit_now = True
            elif held > 30 and flow > 0.4 and mid > self.ema_fast and gain < 0:
                exit_now = True                             # buyers back, not working

            if exit_now:
                self.in_trade = False
                self.target = 0
                self.cooldown_until = step + 50
                return self._orders_to(0, obs, mid, True)

            # Press while it falls: new lows, sellers hitting, vol expanding.
            if mid <= self.low_since and sellers and vol_expand:
                self.target = max(-self.max_pos, self.target - 20)
            # Bank some once the move is large and flow turns.
            big_move = gain > 6.0 * long_vol * math.sqrt(40.0)
            if big_move and flow > 0.3 and self.target < -40:
                self.target = -40
            # Ratchet the stop down as price falls.
            new_stop = self.low_since * math.exp(max(3.0 * long_vol * math.sqrt(40.0), trail * 1.5))
            self.stop_level = min(self.stop_level, max(new_stop, self.low_since))

            urgent = abs(self.target - pos) >= 20
            return self._orders_to(self.target, obs, mid, urgent)

        # ============================ flat: wait for the elevator
        if pos != 0:
            # Stray inventory: no position without a thesis.
            return self._orders_to(0, obs, mid, False)

        if step < self.cooldown_until:
            return []

        trigger = (drop_z < -1.5) and broke_support and fast_down
        if not trigger:
            return []

        conviction = 0
        if runup_z > 1.5:
            conviction += 1          # it was stretched
        if up_frac > 0.52:
            conviction += 1          # it climbed the stairs calmly
        if vol_expand:
            conviction += 1          # volatility is waking up
        if sellers:
            conviction += 1          # sellers in control
        if drop_z < -2.5:
            conviction += 1          # violent break

        if conviction < 2:
            return []

        size = min(self.max_pos, 30 + 18 * conviction)
        self.in_trade = True
        self.target = -int(size)
        self.entry_price = mid
        self.entry_step = step
        self.low_since = mid
        # Stop: back above the recent high or a vol-scaled distance, whichever is closer.
        vol_stop = mid * math.exp(3.0 * long_vol * math.sqrt(40.0))
        self.stop_level = min(hi40, vol_stop) if hi40 > mid else vol_stop
        return self._orders_to(self.target, obs, mid, True)
