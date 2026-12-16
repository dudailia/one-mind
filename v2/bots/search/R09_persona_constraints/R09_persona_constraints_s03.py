# Strategy: A nervous long-only fund manager who scales a modest long position up and down in small steps according to a slow-smoothed queue imbalance at the best bid/ask, dumps everything quickly when price drops sharply, volatility jumps or the bid queue suddenly thins, and only rebuilds after a long calm period.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Position limits: low risk appetite, long only.
        self.cap = min(60, self.max_pos)
        self.base = 20

        # Imbalance smoothing: slow drives holding, fast detects queue shocks.
        self.imb_slow = 0.0
        self.imb_fast = 0.0
        self.a_slow = 1.0 / 400.0
        self.a_fast = 1.0 / 15.0

        # Price history.
        self.mids = []
        self.hist_len = 400

        # Risk state.
        self.panic = False
        self.calm_count = 0
        self.calm_needed = 250
        self.last_panic_step = -10**9

        # Activity control.
        self.jitter_dir = 1
        self.step_target = 0
        self.last_target_update = -10**9

    # ------------------------------------------------------------------
    def _queue_imbalance(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        tot = bq + aq
        if tot <= 0:
            return 0.0
        return (bq - aq) / tot

    def _vols(self):
        n = len(self.mids)
        if n < 30:
            return 0.0, 0.0
        arr = np.asarray(self.mids, dtype=float)
        arr = np.where(arr > 0, arr, np.nan)
        rets = np.diff(np.log(arr))
        rets = rets[np.isfinite(rets)]
        if rets.size < 25:
            return 0.0, 0.0
        short = float(np.std(rets[-20:]))
        long_ = float(np.std(rets[-300:]))
        return short, long_

    def _trouble(self):
        n = len(self.mids)
        if n < 40:
            return False
        short_vol, long_vol = self._vols()
        cur = self.mids[-1]
        # Sharp drop from recent high.
        window = self.mids[-40:]
        hi = max(window)
        drop = (cur - hi) / hi if hi > 0 else 0.0
        ref_vol = max(long_vol, 1e-5)
        drop_thresh = -max(0.006, 4.0 * ref_vol * math.sqrt(40.0))
        if drop < drop_thresh:
            return True
        # Volatility jump.
        if long_vol > 0 and short_vol > 2.2 * long_vol and n > 120:
            return True
        # Bid queue evaporating: crisis starting quietly in the book.
        if self.imb_fast < -0.55:
            return True
        return False

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))

        if mid > 0 and math.isfinite(mid):
            self.mids.append(mid)
            if len(self.mids) > self.hist_len:
                self.mids = self.mids[-self.hist_len:]

        qi = self._queue_imbalance(obs)
        self.imb_slow += self.a_slow * (qi - self.imb_slow)
        self.imb_fast += self.a_fast * (qi - self.imb_fast)

        # --- risk state machine --------------------------------------
        trouble = self._trouble()
        if trouble:
            if not self.panic:
                self.last_panic_step = step
            self.panic = True
            self.calm_count = 0
        else:
            if self.panic:
                self.calm_count += 1
                if self.calm_count >= self.calm_needed:
                    self.panic = False
                    self.calm_count = 0

        # --- target position -----------------------------------------
        if self.panic:
            target = 0
        else:
            # Slow-moving target, refreshed every 50 steps to keep holding horizon long.
            if step - self.last_target_update >= 50:
                raw = self.base + 80.0 * self.imb_slow
                if self.imb_slow < -0.25:
                    raw = 0.0
                self.step_target = int(max(0, min(self.cap, round(raw))))
                self.last_target_update = step
            target = self.step_target
            # Freshly back from a panic: rebuild cautiously.
            since = step - self.last_panic_step
            if since < 600:
                target = min(target, 10 + int(since / 20))

        orders = []
        diff = target - pos

        if self.panic and pos > 0:
            # "I would rather miss the rally than ride the crash."
            q = min(self.max_qty, pos)
            orders.append({"side": "sell", "type": "market", "qty": int(q)})
            return orders
        if pos < 0:
            q = min(self.max_qty, -pos)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            return orders

        if abs(diff) >= 2:
            # Small steps toward the target.
            q = min(3 if diff > 0 else 4, abs(diff), self.max_qty)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
        else:
            # Near target: breathe the position by one share to stay active.
            if step % 2 == 0:
                if self.panic:
                    # Flat and nervous: just dip a toe, 0 <-> 2 shares.
                    if pos <= 0:
                        orders.append({"side": "buy", "type": "market", "qty": 2})
                    else:
                        orders.append({"side": "sell", "type": "market", "qty": int(min(pos, 2))})
                else:
                    d = self.jitter_dir
                    if pos + d < 0:
                        d = 1
                    if pos + d > self.cap:
                        d = -1
                    side = "buy" if d > 0 else "sell"
                    orders.append({"side": side, "type": "market", "qty": 1})
                    self.jitter_dir = -d
            elif diff != 0:
                side = "buy" if diff > 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})

        return orders[: self.max_orders]
