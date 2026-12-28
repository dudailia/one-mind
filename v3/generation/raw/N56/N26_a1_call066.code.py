import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term alpha,
    markout-based quote width, and a guard against fast directional moves."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.horizon = 5
        self.soft_pos = 0.7 * self.max_pos

        # Online ridge regression (recursive least squares with forgetting)
        self.nf = 5
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 0.05
        self.forget = 0.999
        self.pred_cov = 0.0
        self.pred_var = 0.0
        self.feat_hist = []
        self.pred_hist = []
        self.n_updates = 0

        # Price and volatility state
        self.n = 0
        self.mids = []
        self.var_fast = (1.0 * self.tick) ** 2
        self.var_slow = (1.0 * self.tick) ** 2
        self.ema_fast = None
        self.ema_slow = None

        # Trade flow state
        self.prev_tape = None
        self.flow = 0.0
        self.flow_abs = 1.0

        # Fill markouts
        self.last_pos = 0
        self.pending_fills = []
        self.adverse = None

    # ---------- helpers ----------

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _new_flow(self, prices, vols):
        tape = list(zip(prices, vols))
        prev = self.prev_tape
        self.prev_tape = tape
        if prev is None or not tape:
            return 0.0, 0.0
        new = tape
        for k in range(len(prev) + 1):
            tail = prev[k:]
            if len(tail) <= len(tape) and tape[:len(tail)] == tail:
                new = tape[len(tail):]
                break
        signed = float(sum(v for _, v in new))
        total = float(sum(abs(v) for _, v in new))
        return signed, total

    def _learn(self, mid):
        h = self.horizon
        if len(self.feat_hist) <= h:
            return
        x = self.feat_hist[-h - 1]
        pred = self.pred_hist[-h - 1]
        past_mid = self.mids[-h - 1]
        scale = max(math.sqrt(self.var_slow * h), self.tick)
        y = (mid - past_mid) / self.tick
        cap = 5.0 * scale / self.tick
        y = max(-cap, min(cap, y))

        # Out-of-sample calibration of earlier predictions
        self.pred_cov = 0.995 * self.pred_cov + 0.005 * pred * y
        self.pred_var = 0.995 * self.pred_var + 0.005 * pred * pred

        Px = self.P @ x
        denom = self.forget + float(x @ Px)
        gain = Px / denom
        self.w = self.w + gain * (y - float(self.w @ x))
        self.P = (self.P - np.outer(gain, Px)) / self.forget
        self.P = 0.5 * (self.P + self.P.T)
        if float(np.trace(self.P)) > 5.0:
            self.P *= 5.0 / float(np.trace(self.P))
        if not np.all(np.isfinite(self.w)):
            self.w = np.zeros(self.nf)
            self.P = np.eye(self.nf) * 0.05
        self.n_updates += 1

    def _update_markouts(self, mid, pos, spread):
        if self.adverse is None:
            self.adverse = 0.15 * spread
        prior = 0.15 * spread
        self.adverse += 0.002 * (prior - self.adverse)

        change = pos - self.last_pos
        if change != 0 and len(self.mids) >= 2:
            side = 1 if change > 0 else -1
            # Reference is the mid seen when the filled order was sent
            self.pending_fills.append((self.n, side, self.mids[-2]))
        self.last_pos = pos

        keep = []
        for t, side, ref in self.pending_fills:
            if self.n - t >= self.horizon:
                loss = -side * (mid - ref)
                lim = 5.0 * max(spread, self.tick)
                loss = max(-lim, min(lim, loss))
                self.adverse += 0.04 * (loss - self.adverse)
            else:
                keep.append((t, side, ref))
        self.pending_fills = keep

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or ba is None or not bids or not asks:
            return []
        bb, ba = float(bb), float(ba)
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb or bb <= 0:
            return []

        mid = 0.5 * (bb + ba)
        spread = ba - bb
        self.n += 1

        # Volatility
        if self.mids:
            d = mid - self.mids[-1]
            self.var_fast += 0.2 * (d * d - self.var_fast)
            d2 = min(d * d, 16.0 * self.var_slow + tick * tick)
            rate = 0.05 if self.n < 60 else 0.01
            self.var_slow += rate * (d2 - self.var_slow)
        self.var_slow = max(self.var_slow, (0.1 * tick) ** 2)
        sig_fast = math.sqrt(max(self.var_fast, 0.0))
        sig_slow = math.sqrt(self.var_slow)

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        self.ema_fast += 0.25 * (mid - self.ema_fast)
        self.ema_slow += 0.03 * (mid - self.ema_slow)

        # Trade flow
        signed, total = self._new_flow(
            obs.get("trade_prices") or [], obs.get("trade_volumes") or []
        )
        self.flow = 0.7 * self.flow + 0.3 * signed
        self.flow_abs = 0.98 * self.flow_abs + 0.02 * total

        # Learn from the prediction made `horizon` steps ago
        self._learn(mid)
        self._update_markouts(mid, pos, spread)

        # Features
        q_b, q_a = float(bids[0][1]), float(asks[0][1])
        imb1 = (q_b - q_a) / max(q_b + q_a, 1.0)
        d_b = sum(float(q) for _, q in bids[:5])
        d_a = sum(float(q) for _, q in asks[:5])
        imb5 = (d_b - d_a) / max(d_b + d_a, 1.0)
        f_flow = math.tanh(self.flow / max(self.flow_abs, 1.0))
        unit = max(sig_slow, 0.5 * tick)
        f_mom = math.tanh((mid - self.ema_fast) / (2.0 * unit))
        f_rev = math.tanh((mid - self.ema_slow) / (6.0 * unit))
        x = np.array([imb1, imb5, f_flow, f_mom, f_rev])

        raw = float(self.w @ x)
        self.feat_hist.append(x)
        self.pred_hist.append(raw)
        if len(self.feat_hist) > 50:
            self.feat_hist = self.feat_hist[-20:]
            self.pred_hist = self.pred_hist[-20:]

        # Shrink the forecast by its measured out-of-sample reliability
        trust = 0.0
        if self.n_updates > 40 and self.pred_var > 1e-9:
            trust = self.pred_cov / (self.pred_var + 0.02)
            trust = max(0.0, min(1.0, trust))
        alpha = trust * raw * tick
        alpha_cap = max(2.0 * spread, 3.0 * sig_slow * math.sqrt(self.horizon))
        alpha = max(-alpha_cap, min(alpha_cap, alpha))
        fair = mid + alpha

        # Fast directional move detection
        look = min(10, len(self.mids) - 1)
        z = 0.0
        if self.n > 30 and look > 0:
            move = mid - self.mids[-1 - look]
            z = move / (sig_slow * math.sqrt(look) + tick)
        stressed = self.n > 30 and sig_fast > 3.0 * sig_slow + 0.5 * tick
        falling = z < -3.5
        rising = z > 3.5

        # Inventory-adjusted reservation price
        inv = pos / float(self.max_pos)
        skew_scale = max(1.2 * spread, 2.0 * tick, 2.0 * sig_slow)
        reserve = fair - inv * skew_scale

        half = max(0.5 * tick, self.adverse + 0.3 * tick)
        half = min(half, max(3.0 * spread, 5.0 * tick))
        if stressed:
            half += sig_fast

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        took_buy = False
        took_sell = False

        # Take liquidity only when the calibrated edge clears the cost
        take_edge = 0.5 * tick + 0.25 * sig_slow
        if self.n_updates > 100 and not stressed:
            if reserve - ba > take_edge and pos < self.soft_pos and not falling:
                q = int(min(self.max_qty, max(1.0, q_a), buy_cap))
                if q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ba, 6), "qty": q})
                    buy_cap -= q
                    took_buy = True
            elif bb - reserve > take_edge and pos > -self.soft_pos and not rising:
                q = int(min(self.max_qty, max(1.0, q_b), sell_cap))
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(bb, 6), "qty": q})
                    sell_cap -= q
                    took_sell = True

        # Cut large positions that are on the wrong side of a fast move
        risk_pos = 0.3 * self.max_pos
        if falling and pos > risk_pos and not took_sell and not took_buy:
            q = int(min(self.max_qty, pos))
            orders.append({"side": "sell", "type": "market", "qty": q})
            sell_cap -= q
            took_sell = True
        elif rising and pos < -risk_pos and not took_buy and not took_sell:
            q = int(min(self.max_qty, -pos))
            orders.append({"side": "buy", "type": "market", "qty": q})
            buy_cap -= q
            took_buy = True

        # Passive quotes
        improve = tick if spread > 2.5 * tick else 0.0
        bid = min(self._floor(reserve - half), round(bb + improve, 6),
                  round(ba - tick, 6))
        ask = max(self._ceil(reserve + half), round(ba - improve, 6),
                  round(bb + tick, 6))

        quote_buy = not took_sell
        quote_sell = not took_buy
        if (falling or stressed) and pos >= 0 and z < 0:
            quote_buy = False
        if (rising or stressed) and pos <= 0 and z > 0:
            quote_sell = False
        if pos >= self.soft_pos:
            quote_buy = False
        if pos <= -self.soft_pos:
            quote_sell = False

        if self.n < 10:
            base = max(1, self.max_qty // 2)
        else:
            base = self.max_qty
        step = max(tick, self._ceil(0.5 * sig_slow))
        levels = 1 if stressed else 3

        for i in range(levels):
            if quote_buy and buy_cap > 0 and len(orders) < self.max_orders:
                size = base
                if pos > 0:
                    size = int(round(base * max(0.2, 1.0 - pos / self.soft_pos)))
                q = int(min(max(1, size), buy_cap, self.max_qty))
                price = round(bid - i * step, 2)
                if q > 0 and price > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": price, "qty": q})
                    buy_cap -= q
            if quote_sell and sell_cap > 0 and len(orders) < self.max_orders:
                size = base
                if pos < 0:
                    size = int(round(base * max(0.2, 1.0 + pos / self.soft_pos)))
                q = int(min(max(1, size), sell_cap, self.max_qty))
                price = round(ask + i * step, 2)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": price, "qty": q})
                    sell_cap -= q

        return orders[:self.max_orders]
