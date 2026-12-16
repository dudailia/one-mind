import math
import numpy as np


class Strategy:
    """
    Nervous 1994 Mexico City fund manager.
    "I would rather miss the rally than ride the crash."

    Long-only, small size. Builds a position slowly and patiently when the
    market has been calm for a while and drifting up. Dumps everything with
    market orders at the first sharp drop or volatility jump. After a scare,
    stays out until things have been quiet for a long stretch.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Conservative: never use the full limit.
        self.target = max(1, int(self.max_pos * 0.5))

        self.mids = []
        self.hist_len = 300

        # Windows
        self.short_win = 10
        self.long_win = 80
        self.drop_win = 5
        self.ma_win = 20

        # Panic thresholds
        self.drop_sigma = 2.0       # sharp drop vs long-run vol
        self.vol_jump = 1.7         # short vol / long vol
        self.dd_sigma = 3.0         # drawdown from recent peak
        self.spread_jump = 2.5      # spread blowout vs typical spread

        # Re-entry
        self.calm_needed = 40       # steps of calm required before coming back
        self.calm_count = 0
        self.in_panic = False
        self.panic_cooldown = 0

        self.spreads = []
        self.warmup = 30

    # ---------- helpers ----------
    def _std(self, arr):
        if len(arr) < 2:
            return 0.0
        return float(np.std(arr))

    def _sell_all(self, position):
        orders = []
        remaining = position
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": "sell", "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    def _cover_all(self, position):
        orders = []
        remaining = -position
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        position = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        spread = obs.get("spread")

        if mid is None or not math.isfinite(mid) or mid <= 0:
            # No clean price: a nervous manager just gets out.
            if position > 0:
                return self._sell_all(position)
            return []

        self.mids.append(float(mid))
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]
        if spread is not None and math.isfinite(spread) and spread > 0:
            self.spreads.append(float(spread))
            if len(self.spreads) > self.hist_len:
                self.spreads = self.spreads[-self.hist_len:]

        # Never hold a short: this manager does not bet against his own market.
        if position < 0:
            return self._cover_all(position)

        n = len(self.mids)
        if n < self.warmup:
            return []

        prices = np.array(self.mids, dtype=float)
        rets = np.diff(np.log(prices))
        if len(rets) < self.short_win + 2:
            return []

        long_rets = rets[-self.long_win:]
        short_rets = rets[-self.short_win:]
        long_vol = self._std(long_rets)
        short_vol = self._std(short_rets)
        floor_vol = max(long_vol, 1e-5)

        # --- Trouble detection ---
        trouble = False

        # 1. Sharp drop over the last few steps
        if n > self.drop_win:
            drop = math.log(prices[-1] / prices[-1 - self.drop_win])
            if drop < -self.drop_sigma * floor_vol * math.sqrt(self.drop_win):
                trouble = True

        # 2. Single-step shock
        if rets[-1] < -3.0 * floor_vol:
            trouble = True

        # 3. Volatility jump
        if len(long_rets) >= 30 and short_vol > self.vol_jump * floor_vol:
            trouble = True

        # 4. Drawdown from recent peak
        peak_win = prices[-30:]
        peak = float(np.max(peak_win))
        dd = math.log(prices[-1] / peak)
        if dd < -self.dd_sigma * floor_vol * math.sqrt(10):
            trouble = True

        # 5. Spread blowout (liquidity drying up = crisis brewing)
        if len(self.spreads) >= 30 and spread is not None:
            typical = float(np.median(self.spreads[-100:]))
            if typical > 0 and spread > self.spread_jump * typical:
                trouble = True

        # 6. Heavy one-sided selling in the tape
        tv = obs.get("trade_volumes") or []
        if len(tv) >= 20:
            recent = np.array(tv[-20:], dtype=float)
            tot = float(np.sum(np.abs(recent)))
            if tot > 0 and float(np.sum(recent)) / tot < -0.6:
                trouble = True

        if trouble:
            self.in_panic = True
            self.calm_count = 0
            if position > 0:
                return self._sell_all(position)
            return []

        # --- Calm accounting ---
        self.calm_count += 1
        if self.in_panic and self.calm_count >= self.calm_needed:
            self.in_panic = False

        if self.in_panic or self.calm_count < self.calm_needed:
            # Still shaken. If anything is left, quietly offload it.
            if position > 0:
                return self._sell_all(position)
            return []

        # --- Calm regime: cautious accumulation ---
        ma = float(np.mean(prices[-self.ma_win:]))
        ma_long = float(np.mean(prices[-min(n, 60):]))
        uptrend_ok = prices[-1] >= ma and ma >= ma_long * 0.999

        # Mild unease: price slipping below the moving average -> trim down
        if not uptrend_ok:
            if position > 0 and prices[-1] < ma * (1 - 1.0 * floor_vol):
                q = min(self.max_qty, position)
                if best_bid is not None and math.isfinite(best_bid):
                    return [{"side": "sell", "type": "limit",
                             "price": round(best_bid, 2), "qty": int(q)}]
                return [{"side": "sell", "type": "market", "qty": int(q)}]
            return []

        # Calm and drifting up: add slowly, patiently, never paying up.
        if position < self.target and best_bid is not None and math.isfinite(best_bid):
            q = min(5, self.max_qty, self.target - position)
            if q > 0:
                price = best_bid
                if best_ask is not None and math.isfinite(best_ask):
                    # Improve the bid by one tick only if it doesn't cross.
                    if best_ask - best_bid > 2 * self.tick:
                        price = best_bid + self.tick
                price = round(round(price / self.tick) * self.tick, 2)
                return [{"side": "buy", "type": "limit",
                         "price": price, "qty": int(q)}]

        return []
