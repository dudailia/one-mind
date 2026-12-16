import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Trades small and often: hard inventory cap well inside the limit
        self.cap = min(40, self.max_pos)
        self.mom_qty = 10
        self.fade_qty = 6
        self.scalp_qty = 2

        # Momentum leg
        self.mom_tp = 3
        self.mom_sl = 4
        self.mom_time = 25
        # Scalp leg
        self.scalp_tp = 2
        self.scalp_sl = 3
        self.scalp_time = 15
        # Fade leg
        self.fade_time = 30
        self.fade_min_size = 5
        self.fade_window = 15

        # Burst detection
        self.win = 3
        self.burst_intensity = 1.8
        self.burst_imb = 0.5
        self.dry_ratio = 0.5
        self.warmup = 20

        # State
        self.prev_trades = []
        self.vols = []
        self.flows = []
        self.mids = []
        self.base = None
        self.prev_pos = 0
        self.prev_cash = None
        self.avg = 0.0
        self.mode = None
        self.pending = None
        self.pending_fade = None
        self.entry_step = 0
        self.fade_tp_ticks = 2.0
        self.fade_stop = None
        self.burst = None
        self.cool_until = -1

    # ---------- helpers ----------
    def rnd(self, p):
        return round(round(p / self.tick) * self.tick, 8)

    def count_new(self, prev, cur):
        if not prev:
            return len(cur)
        n = len(prev)
        m = len(cur)
        for k in range(0, n + 1):
            ov = n - k
            if ov <= m and prev[k:] == cur[:ov]:
                return m - ov
        return m

    def market(self, side, qty, orders):
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_q)
            orders.append({"side": side, "type": "market", "qty": q})
            qty -= q

    def limit(self, side, price, qty, orders):
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_q)
            orders.append({"side": side, "type": "limit", "price": self.rnd(price), "qty": q})
            qty -= q

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        t = self.tick
        if bb is None or not math.isfinite(bb) or bb <= 0:
            bb = mid - t
        if ba is None or not math.isfinite(ba) or ba <= 0:
            ba = mid + t
        bb = float(bb)
        ba = float(ba)
        if not math.isfinite(mid) or mid <= 0:
            mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        # ---- fill / average cost tracking ----
        if self.prev_cash is None:
            self.prev_cash = cash
        dq = pos - self.prev_pos
        if dq != 0:
            px = (self.prev_cash - cash) / dq
            if not math.isfinite(px) or px <= 0 or abs(px - mid) > 50 * t + 0.05 * mid:
                px = mid
            if self.prev_pos == 0 or (self.prev_pos * pos < 0):
                self.avg = px
            elif abs(pos) > abs(self.prev_pos):
                self.avg = (self.avg * abs(self.prev_pos) + px * abs(dq)) / abs(pos)
            # reducing: avg unchanged
            if self.prev_pos == 0 or self.prev_pos * pos < 0:
                self.entry_step = step
                self.mode = self.pending if self.pending else "scalp"
                if self.mode == "fade" and self.pending_fade is not None:
                    self.fade_tp_ticks, self.fade_stop = self.pending_fade
        if pos == 0:
            if self.prev_pos != 0:
                self.cool_until = step + 3
            self.mode = None
        self.prev_pos = pos
        self.prev_cash = cash
        self.pending = None
        self.pending_fade = None

        # ---- tape reading: new trades this step ----
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        cur = list(zip([float(x) for x in tp], [float(x) for x in tv]))
        nnew = self.count_new(self.prev_trades, cur)
        self.prev_trades = cur
        new = cur[-nnew:] if nnew > 0 else []
        v = sum(abs(x[1]) for x in new)
        f = sum(x[1] for x in new)
        self.vols.append(v)
        self.flows.append(f)
        self.mids.append(mid)
        if len(self.vols) > 300:
            self.vols = self.vols[-300:]
            self.flows = self.flows[-300:]
            self.mids = self.mids[-300:]

        if self.base is None:
            self.base = v if v > 0 else 1.0
        # baseline from activity before the latest window
        self.base = 0.95 * self.base + 0.05 * v
        base = max(self.base, 1e-9)

        warm = len(self.mids) > self.warmup
        W = self.win
        vol3 = sum(self.vols[-W:])
        flow3 = sum(self.flows[-W:])
        intensity = vol3 / (W * base)
        imb = flow3 / vol3 if vol3 > 0 else 0.0
        move = (mid - self.mids[-W - 1]) / t if len(self.mids) > W else 0.0
        dried = vol3 < self.dry_ratio * W * base

        burst_dir = 0
        if warm and intensity > self.burst_intensity:
            if imb > self.burst_imb and move >= 1:
                burst_dir = 1
            elif imb < -self.burst_imb and move <= -1:
                burst_dir = -1

        # track the big houses' burst: anchor, extreme
        if burst_dir != 0:
            if self.burst is None or self.burst["dir"] != burst_dir or step - self.burst["step"] > self.fade_window:
                anchor = self.mids[-W - 1] if len(self.mids) > W else mid
                self.burst = {"dir": burst_dir, "anchor": anchor, "extreme": mid, "step": step}
            else:
                self.burst["step"] = step
        if self.burst is not None:
            d = self.burst["dir"]
            if (mid - self.burst["extreme"]) * d > 0:
                self.burst["extreme"] = mid
            if step - self.burst["step"] > self.fade_window:
                self.burst = None

        orders = []
        if not warm:
            return orders

        # ---------------- flat ----------------
        if pos == 0:
            if step < self.cool_until:
                return orders
            if burst_dir != 0:
                # trade with the burst
                self.pending = "momentum"
                self.market("buy" if burst_dir > 0 else "sell", self.mom_qty, orders)
                return orders
            fs = self._fade_setup(mid)
            if fs is not None:
                fdir, tp_ticks, stop = fs
                self.pending = "fade"
                self.pending_fade = (tp_ticks, stop)
                if fdir > 0:
                    px = bb + t if spread > 1.5 * t else bb
                    self.limit("buy", px, self.fade_qty, orders)
                else:
                    px = ba - t if spread > 1.5 * t else ba
                    self.limit("sell", px, self.fade_qty, orders)
                return orders
            # quiet tape: small passive scalp inside a wide spread
            recent_burst = self.burst is not None and step - self.burst["step"] <= 5
            if spread >= 2 * t - 1e-9 and not recent_burst and intensity < 1.2:
                self.pending = "scalp"
                if spread >= 3 * t - 1e-9:
                    bpx, apx = bb + t, ba - t
                else:
                    bpx, apx = bb, ba
                self.limit("buy", bpx, self.scalp_qty, orders)
                self.limit("sell", apx, self.scalp_qty, orders)
            return orders

        # ---------------- in a position ----------------
        s = 1 if pos > 0 else -1
        exit_side = "sell" if s > 0 else "buy"
        pnl_t = (mid - self.avg) / t * s
        held = step - self.entry_step
        mode = self.mode or "scalp"
        exit_now = False
        reverse = None

        if abs(pos) > self.cap:
            self.market(exit_side, abs(pos) - self.cap, orders)

        if mode == "momentum":
            if pnl_t >= self.mom_tp:
                exit_now = True
            elif pnl_t <= -self.mom_sl:
                exit_now = True
            elif held >= self.mom_time:
                exit_now = True
            elif burst_dir == -s:
                exit_now = True
            elif dried and held >= 3:
                exit_now = True
                fs = self._fade_setup(mid)
                if fs is not None and fs[0] == -s:
                    reverse = fs
            if not exit_now:
                self.limit(exit_side, self.avg + s * self.mom_tp * t, abs(pos), orders)

        elif mode == "fade":
            stop_hit = self.fade_stop is not None and (mid - self.fade_stop) * s <= 0
            if pnl_t >= self.fade_tp_ticks:
                exit_now = True
            elif stop_hit or pnl_t <= -max(self.scalp_sl + 1, 4):
                exit_now = True
            elif held >= self.fade_time:
                exit_now = True
            elif burst_dir == -s:
                exit_now = True
            if not exit_now:
                tgt = self.avg + s * max(2.0, round(self.fade_tp_ticks)) * t
                self.limit(exit_side, tgt, abs(pos), orders)

        else:  # scalp
            if pnl_t >= self.scalp_tp:
                exit_now = True
            elif pnl_t <= -self.scalp_sl:
                exit_now = True
            elif held >= self.scalp_time:
                exit_now = True
            elif burst_dir == -s:
                exit_now = True
            elif burst_dir == s:
                # burst going our way: promote to momentum management
                self.mode = "momentum"
            if not exit_now:
                tgt = self.avg + s * self.scalp_tp * t
                if s > 0:
                    tgt = max(tgt, bb + t)
                else:
                    tgt = min(tgt, ba - t)
                self.limit(exit_side, tgt, abs(pos), orders)

        if exit_now:
            orders = []
            qty = abs(pos)
            if reverse is not None:
                fdir, tp_ticks, stop = reverse
                self.pending = "fade"
                self.pending_fade = (tp_ticks, stop)
                qty += min(self.fade_qty, self.cap)
            self.market(exit_side, qty, orders)
            if reverse is None:
                self.cool_until = step + 3
        return orders

    def _fade_setup(self, mid):
        """Burst done, volume dried: lean against the move back toward the anchor."""
        b = self.burst
        if b is None:
            return None
        t = self.tick
        d = b["dir"]
        size = (b["extreme"] - b["anchor"]) * d / t
        if size < self.fade_min_size:
            return None
        W = self.win
        vol3 = sum(self.vols[-W:])
        if vol3 >= self.dry_ratio * W * max(self.base, 1e-9):
            return None
        retrace = (b["extreme"] - mid) * d / t
        if retrace > 0.35 * size or retrace < -1:
            return None
        tp_ticks = max(2.0, 0.4 * size)
        stop = b["extreme"] + d * 3 * t
        return (-d, tp_ticks, stop)
