import math
import numpy as np


class Strategy:
    """
    A merchant crude desk translated to one equity ticker (Houston, 2008 style).

    How the desk thinks:
      - "Prompt" is the microprice and fast EMA. "Deferred" is the slow EMA.
        The prompt-deferred spread is our curve.
      - Contango (prompt cheap vs. deferred, beyond the carry hurdle): buy
        barrels, put them in the tank, and wait for convergence.
        Backwardation (prompt rich): sell inventory out of storage, or go short.
        This is only done when the spread pays for storage. Inside the hurdle
        the desk just runs merchant flow.
      - Physical flow: signed trade volume and book imbalance show who is
        short barrels at the terminal. Lean slightly with tightness, and
        never fade a squeeze at full size.
      - Merchant margin: always quote both sides around fair value and
        skew the quotes to steer inventory toward the book target.
      - 2008 risk discipline: cut size when vol spikes. On a drawdown stop,
        hedge flat with paper (market orders), then sit out a cooldown.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # curve state
        self.ema_fast = None       # prompt
        self.ema_slow = None       # deferred
        self.dev_var = None        # variance of prompt-deferred spread
        # vol state
        self.last_mid = None
        self.var_short = None
        self.var_long = None
        # risk state
        self.peak_equity = None
        self.cooldown = 0
        self.stop_hits = 0
        self.target = 0.0

    # ------------------------------------------------------------------ utils
    def _rd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x)

    # --------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        if not (self._ok(mid) and mid > 0):
            return []
        have_book = self._ok(bb) and self._ok(ba) and bb > 0 and ba > bb
        if not have_book:
            bb = mid - self.tick
            ba = mid + self.tick

        # ---- prompt price: microprice from top of book
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        if bq + aq > 0 and have_book:
            micro = (bb * aq + ba * bq) / (bq + aq)
        else:
            micro = mid

        # ---- curve: prompt vs deferred
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.dev_var = (2 * self.tick) ** 2
            self.last_mid = mid
            self.var_short = 1e-6
            self.var_long = 1e-6
        self.ema_fast += 0.2 * (micro - self.ema_fast)
        self.ema_slow += 0.015 * (mid - self.ema_slow)
        dev = self.ema_fast - self.ema_slow
        self.dev_var += 0.02 * (dev * dev - self.dev_var)
        dev_sd = max(math.sqrt(max(self.dev_var, 0.0)), self.tick)
        z = dev / dev_sd  # >0 backwardation (prompt rich), <0 contango

        # ---- volatility regime
        r = math.log(mid / self.last_mid) if self.last_mid > 0 else 0.0
        self.last_mid = mid
        self.var_short += 0.1 * (r * r - self.var_short)
        self.var_long += 0.01 * (r * r - self.var_long)
        vol_ratio = math.sqrt(max(self.var_short, 1e-12) / max(self.var_long, 1e-12))
        risk_scale = float(np.clip(1.0 / max(vol_ratio, 1e-9), 0.35, 1.0))
        sigma_px = max(math.sqrt(max(self.var_short, 0.0)) * mid, self.tick)

        # ---- physical flow: who is short barrels
        tv = obs.get("trade_volumes") or []
        recent = tv[-20:]
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0
        bid_depth = sum(float(q) for _, q in bids[:3])
        ask_depth = sum(float(q) for _, q in asks[:3])
        book_imb = ((bid_depth - ask_depth) / (bid_depth + ask_depth)
                    if bid_depth + ask_depth > 0 else 0.0)
        tightness = 0.6 * flow + 0.4 * book_imb  # >0 prompt tight (buyers)

        # ---- risk: mark-to-market and drawdown stop
        equity = cash + pos * mid
        if self.peak_equity is None:
            self.peak_equity = equity
        self.peak_equity = max(self.peak_equity, equity)
        drawdown = self.peak_equity - equity
        stop_level = max(0.04 * self.max_pos * mid * 0.25, 200 * self.tick * 10)
        if self.cooldown == 0 and drawdown > stop_level and pos != 0:
            self.cooldown = 60
            self.stop_hits += 1
            self.peak_equity = equity  # reset after taking the hit
        if self.cooldown > 0:
            self.cooldown -= 1

        # ---- book target (inventory the desk wants to hold)
        hurdle = 1.0  # spread must pay for storage
        carry_pos = 0.0
        if abs(z) > hurdle:
            strength = min((abs(z) - hurdle) / 1.5, 1.0)
            carry_pos = -math.copysign(strength, z)  # contango -> long, backwardation -> short
            # don't fade a squeeze: if flow is ripping the same way as the dislocation, cut size
            if tightness * z > 0 and abs(tightness) > 0.45:
                carry_pos *= 0.4
        flow_pos = 0.25 * float(np.clip(tightness, -1, 1))
        raw_target = (0.75 * carry_pos + flow_pos) * self.max_pos * risk_scale
        # repeated stop-outs mean the desk trades smaller
        raw_target *= 1.0 / (1.0 + 0.25 * self.stop_hits)
        if self.cooldown > 0:
            raw_target = 0.0
        self.target += 0.3 * (raw_target - self.target)
        target = int(np.clip(round(self.target), -self.max_pos, self.max_pos))

        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos
        gap = target - pos

        # ---- paper hedge: aggressive fix when far off book or on stop
        urgent = (self.cooldown > 0 and pos != 0) or abs(gap) > 0.4 * self.max_pos
        if urgent and have_book:
            need = abs(gap)
            n_mkt = 2 if self.cooldown > 0 else 1
            for _ in range(n_mkt):
                if need <= 0 or len(orders) >= self.max_orders:
                    break
                q = min(self.max_qty, need)
                if gap > 0 and buy_room >= q:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    buy_room -= q
                    need -= q
                elif gap < 0 and sell_room >= q:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    sell_room -= q
                    need -= q
            if self.cooldown > 0:
                return orders  # flat-and-wait: no merchant quoting during cooldown

        # ---- merchant quoting around fair value, skewed to the book target
        fair = 0.7 * micro + 0.3 * self.ema_fast
        fair += 0.5 * tightness * sigma_px  # lean with physical tightness
        inv_err = (pos - target) / float(self.max_pos)
        reservation = fair - inv_err * max(4 * self.tick, 2.0 * sigma_px)
        half = max(self.tick, 0.5 * (ba - bb) if have_book else self.tick,
                   0.8 * sigma_px) * (1.0 + 0.5 * (1.0 - risk_scale))

        bid_px = min(self._floor(reservation - half), self._rd(bb + self.tick) if (ba - bb) > 2 * self.tick + 1e-9 else self._rd(bb))
        ask_px = max(self._ceil(reservation + half), self._rd(ba - self.tick) if (ba - bb) > 2 * self.tick + 1e-9 else self._rd(ba))
        bid_px = min(bid_px, self._rd(ba - self.tick))
        ask_px = max(ask_px, self._rd(bb + self.tick))
        if ask_px <= bid_px:
            ask_px = self._rd(bid_px + self.tick)

        # sizes: bigger on the side that moves us toward the target
        base = max(2, int(round(self.max_qty * 0.5 * risk_scale)))
        bid_q = base + (int(min(self.max_qty, max(0, gap))) // 2)
        ask_q = base + (int(min(self.max_qty, max(0, -gap))) // 2)
        # stop adding on the side that pushes inventory past the limit band
        if pos >= 0.85 * self.max_pos:
            bid_q = 0
        if pos <= -0.85 * self.max_pos:
            ask_q = 0

        bid_q = int(min(bid_q, self.max_qty, buy_room))
        ask_q = int(min(ask_q, self.max_qty, sell_room))
        if bid_q > 0 and bid_px > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": bid_q})
            buy_room -= bid_q
        if ask_q > 0 and ask_px > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": ask_q})
            sell_room -= ask_q

        # second layer: deeper resting barrels on the side we want to build
        if abs(gap) >= 5 and len(orders) < self.max_orders:
            q2 = int(min(self.max_qty, abs(gap) // 2))
            if gap > 0 and buy_room >= q2 > 0:
                p2 = self._rd(bid_px - max(self.tick, half))
                if p2 > 0:
                    orders.append({"side": "buy", "type": "limit", "price": float(p2), "qty": q2})
            elif gap < 0 and sell_room >= q2 > 0:
                p2 = self._rd(ask_px + max(self.tick, half))
                orders.append({"side": "sell", "type": "limit", "price": float(p2), "qty": q2})

        return orders[: self.max_orders]
