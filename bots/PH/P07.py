import math
import numpy as np


class Strategy:
    """
    FLSH news-spike fader.

    Belief: news jumps overshoot because everyone hits at once, so the first
    spike is usually wrong. Fade it. If the price then re-extends through the
    spike extreme with signed flow behind it, ride the second move with the
    spike's direction.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.lookback = 20        # window for the spike baseline
        self.short_win = 4        # window for the fast move
        self.spike_ticks = 8      # net move that counts as a news spike
        self.confirm_ticks = 2    # re-extension beyond spike extreme to confirm
        self.stop_ticks = 6       # adverse move that stops out the fade
        self.ride_stop_ticks = 4  # adverse move that stops out the ride
        self.max_hold = 30        # steps before a forced exit
        self.cooldown_len = 10
        self.hold_size = max(1, self.max_pos // 2)

        self.mids = []
        self.phase = "flat"       # flat -> faded -> ridden -> flat
        self.s = 0                # spike direction: +1 up, -1 down
        self.peak = 0.0           # spike extreme (fixed during fade)
        self.entry_mid = 0.0
        self.entry_step = 0
        self.cooldown = 0

    # ------------------------------------------------------------------
    def _signed_flow(self, vols, n):
        if not vols:
            return 0.0
        return float(sum(vols[-n:]))

    def _toward(self, target, obs, position):
        target = max(-self.max_pos, min(self.max_pos, int(target)))
        diff = target - position
        if diff == 0:
            return []
        mid = float(obs.get("mid", 0.0) or 0.0)
        side = "buy" if diff > 0 else "sell"
        qty = min(abs(diff), self.max_qty)
        if side == "buy":
            px = obs.get("best_ask") or (mid + self.tick)
        else:
            px = obs.get("best_bid") or (mid - self.tick)
        return [{
            "side": side,
            "type": "limit",
            "price": round(float(px), 2),
            "qty": int(qty),
        }]

    def _go_flat(self, obs, position):
        self.phase = "flat"
        self.s = 0
        self.cooldown = self.cooldown_len
        return self._toward(0, obs, position)

    # ------------------------------------------------------------------
    def _on_tick_impl(self, obs: dict) -> list:
        step = int(obs.get("step", 0) or 0)
        mid = float(obs.get("mid", 0.0) or 0.0)
        if mid <= 0.0:
            return []
        pos = int(obs.get("position", 0) or 0)
        vols = [float(v) for v in (obs.get("trade_volumes") or [])]
        tick = self.tick

        self.mids.append(mid)
        if len(self.mids) > 300:
            del self.mids[:-300]
        if self.cooldown > 0:
            self.cooldown -= 1

        if len(self.mids) <= self.lookback:
            return self._toward(0, obs, pos)

        base = self.mids[-self.lookback - 1]
        fast = self.mids[-self.short_win - 1]
        flow5 = self._signed_flow(vols, 5)
        flow10 = self._signed_flow(vols, 10)

        # ---- flat: look for a news spike and fade it -------------------
        if self.phase == "flat":
            spiked = (
                abs(mid - base) >= self.spike_ticks * tick
                and abs(mid - fast) >= 0.5 * self.spike_ticks * tick
            )
            if self.cooldown == 0 and spiked:
                self.s = 1 if mid > base else -1
                self.peak = mid
                self.entry_mid = mid
                self.entry_step = step
                self.phase = "faded"
                # The first print is always wrong: lean against the spike.
                return self._toward(-self.s * self.hold_size, obs, pos)
            return self._toward(0, obs, pos)

        s = self.s

        # ---- faded: wait for the second move to confirm -----------------
        if self.phase == "faded":
            confirmed = (
                s * (mid - self.peak) >= self.confirm_ticks * tick
                and s * flow5 > 0
            )
            if confirmed:
                self.phase = "ridden"
                self.entry_mid = mid
                self.entry_step = step
                return self._toward(s * self.hold_size, obs, pos)

            if s * (mid - self.entry_mid) >= self.stop_ticks * tick:
                # The spike kept running without confirmation. Fade was wrong.
                return self._go_flat(obs, pos)

            if step - self.entry_step > self.max_hold:
                return self._go_flat(obs, pos)

            return self._toward(-s * self.hold_size, obs, pos)

        # ---- ridden: stay with the confirmed second move ----------------
        if self.phase == "ridden":
            adverse_px = s * (mid - self.entry_mid) <= -self.ride_stop_ticks * tick
            adverse_flow = s * flow10 < 0
            timed_out = step - self.entry_step > 2 * self.max_hold
            if adverse_px or adverse_flow or timed_out:
                return self._go_flat(obs, pos)
            return self._toward(s * self.hold_size, obs, pos)

        return self._go_flat(obs, pos)

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        try:
            orders = self._on_tick_impl(obs)
        except Exception:
            # Never let an exception disable the strategy mid-session.
            return []
        return orders[: self.max_orders]
