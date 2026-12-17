# Strategy: Block-absorption fader that watches unusually large individual prints, waits 3 steps, and only when the price fails to follow the block (absorbed by hidden liquidity) or the touch immediately refills, takes a fixed-lifetime contrarian bet against the block, holding a boxcar sum of live bets and working toward it with passive-first execution.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = []
        self.sizes = []
        self.pending = []      # (due_step, sign, weight, entry_mid)
        self.bets = []         # (expiry_step, signed_weight)
        self.score_ema = 1.0
        self.last_pos = None
        self.idle = 0
        self.prev_mid = None
        self.prev_bid = None
        self.prev_ask = None
        self.prev_bid_q = None
        self.prev_ask_q = None
        self.confirm_lag = 3
        self.bet_life = 12
        self.fast_life = 6

    def _count_new(self, cur):
        old = self.prev_trades
        if not old:
            return len(cur)
        L = len(old)
        for s in range(L + 1):
            m = L - s
            if m <= len(cur) and old[s:] == cur[:m]:
                return len(cur) - m
        return len(cur)

    def _clip_qty(self, side, qty, pos):
        room = self.max_pos - pos if side == "buy" else self.max_pos + pos
        return int(max(0, min(qty, self.max_q, room)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        tick = self.tick
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if mid is None or not np.isfinite(mid) or mid <= 0:
            mid = self.prev_mid
        if mid is None:
            return []
        if bb is None or not np.isfinite(bb) or bb <= 0:
            bb = mid - tick
        if ba is None or not np.isfinite(ba) or ba <= 0:
            ba = mid + tick
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        bid_q = float(bids[0][1]) if bids else 0.0
        ask_q = float(asks[0][1]) if asks else 0.0

        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        n = min(len(prices), len(vols))
        cur = [(float(prices[i]), float(vols[i])) for i in range(len(prices) - n, len(prices))] if n else []
        n_new = self._count_new(cur)
        new_trades = cur[len(cur) - n_new:] if n_new > 0 else []

        entry_mid = self.prev_mid if self.prev_mid is not None else mid
        thr = med = None
        if len(self.sizes) >= 30 and new_trades:
            arr = np.asarray(self.sizes, dtype=float)
            thr = float(np.percentile(arr, 80))
            med = float(np.median(arr))

        buy_block_w = 0.0
        sell_block_w = 0.0
        for p, v in new_trades:
            a = abs(v)
            if a <= 0:
                continue
            if thr is not None and a > thr and a > med:
                sgn = 1.0 if v > 0 else -1.0
                w = min(math.sqrt(a / max(med, 1e-9)), 4.0)
                self.pending.append((step + self.confirm_lag, sgn, w, entry_mid))
                if sgn > 0:
                    buy_block_w += w
                else:
                    sell_block_w += w
            self.sizes.append(a)
        if len(self.sizes) > 500:
            self.sizes = self.sizes[-500:]

        # Immediate refill: block hit the touch but the touch did not move and depth came back
        if self.prev_ask is not None and self.prev_ask_q is not None:
            if buy_block_w > 0 and ba <= self.prev_ask + 0.5 * tick and ask_q >= 0.6 * max(self.prev_ask_q, 1.0):
                self.bets.append((step + self.fast_life, -0.5 * buy_block_w))
            if sell_block_w > 0 and bb >= self.prev_bid - 0.5 * tick and bid_q >= 0.6 * max(self.prev_bid_q, 1.0):
                self.bets.append((step + self.fast_life, 0.5 * sell_block_w))

        # Delayed absorption check: price failed to follow the block -> fade it
        still = []
        for due, sgn, w, em in self.pending:
            if step >= due:
                move = sgn * (mid - em) / tick
                if move <= 0:
                    strength = w * (1.0 + min(-move, 3.0) * 0.3)
                    self.bets.append((step + self.bet_life, -sgn * strength))
            else:
                still.append((due, sgn, w, em))
        self.pending = still[-200:]

        # Expire bets (boxcar holding, no decay)
        self.bets = [(e, s) for e, s in self.bets if e > step][-300:]
        score = sum(s for _, s in self.bets)

        self.score_ema = 0.98 * self.score_ema + 0.02 * abs(score)
        scale = max(self.score_ema * 1.5, 1.0)
        target = int(round(self.max_pos * math.tanh(score / scale)))
        target = max(-self.max_pos, min(self.max_pos, target))

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        spread = ba - bb
        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, abs(diff), pos)
            if q > 0:
                if abs(diff) >= 8 or self.idle >= 2:
                    orders.append({"side": side, "type": "market", "qty": q})
                else:
                    if side == "buy":
                        px = bb + tick if spread > 1.5 * tick else bb
                    else:
                        px = ba - tick if spread > 1.5 * tick else ba
                    px = round(round(px / tick) * tick, 2)
                    orders.append({"side": side, "type": "limit", "price": px, "qty": q})
        elif self.idle >= 2:
            if pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if (step // 3) % 2 == 0 else "sell"
            q = self._clip_qty(side, 1, pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})

        self.prev_trades = cur
        self.prev_mid = mid
        self.prev_bid = bb
        self.prev_ask = ba
        self.prev_bid_q = bid_q
        self.prev_ask_q = ask_q
        return orders[: self.max_orders]
