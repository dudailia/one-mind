# Strategy: Spread-regime trader that takes liquidity with market orders in the direction of book/flow imbalance when the spread is tight relative to its recent history, and quotes inventory-skewed limit orders inside the spread when it is wide, with an inactivity fallback to keep trading.
import math
import numpy as np


class Strategy:
    def init_state(self):
        self.spread_hist = []
        self.mid_hist = []
        self.last_pos = 0
        self.idle_steps = 0
        self.step_count = 0

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hist_len = 200
        self.idle_limit = 2
        self.init_state()

    # ---------- helpers ----------
    def rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def clamp_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    def ref_band(self, obs, mid):
        tp = obs.get("trade_prices") or []
        if len(tp) > 0:
            ref = float(np.mean(tp))
        else:
            ref = mid
        lo = ref * 0.955
        hi = ref * 1.045
        return lo, hi

    def signal(self, obs, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        # Book imbalance with level decay
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            bq += float(lvl[1]) * (0.7 ** i)
        for i, lvl in enumerate(asks[:5]):
            aq += float(lvl[1]) * (0.7 ** i)
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Signed trade flow over recent trades
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if len(tv) > 0:
            recent = np.asarray(tv[-20:], dtype=float)
            tot = float(np.sum(np.abs(recent)))
            if tot > 0:
                flow = float(np.sum(recent)) / tot

        # Short-term momentum of mid
        mom = 0.0
        if len(self.mid_hist) >= 10:
            past = self.mid_hist[-10]
            if past > 0:
                vol = float(np.std(np.diff(self.mid_hist[-30:]))) if len(self.mid_hist) >= 12 else 0.0
                if vol > 0:
                    mom = math.tanh((mid - past) / (vol * math.sqrt(10.0)))

        s = 0.5 * imb + 0.35 * flow + 0.15 * mom
        return max(-1.0, min(1.0, s))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self.decide(obs)
        except Exception:
            return []

    def decide(self, obs):
        self.step_count += 1
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle_steps = 0
        else:
            self.idle_steps += 1
        self.last_pos = pos

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")
        valid_bid = best_bid is not None and isinstance(best_bid, (int, float)) and math.isfinite(best_bid) and best_bid > 0
        valid_ask = best_ask is not None and isinstance(best_ask, (int, float)) and math.isfinite(best_ask) and best_ask > 0

        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            if valid_bid and valid_ask:
                mid = 0.5 * (best_bid + best_ask)
            else:
                tp = obs.get("trade_prices") or []
                if len(tp) == 0:
                    return []
                mid = float(tp[-1])
        mid = float(mid)

        self.mid_hist.append(mid)
        if len(self.mid_hist) > self.hist_len:
            self.mid_hist.pop(0)

        lo, hi = self.ref_band(obs, mid)
        sig = self.signal(obs, mid)
        orders = []

        # If one side of the book is missing, the spread is effectively wide:
        # provide liquidity around mid.
        if not (valid_bid and valid_ask):
            half = 3 * self.tick
            bpx = self.rnd(min(max(mid - half, lo), hi))
            apx = self.rnd(min(max(mid + half, lo), hi))
            bq = self.clamp_qty(min(self.max_qty, self.max_pos - pos))
            sq = self.clamp_qty(min(self.max_qty, self.max_pos + pos))
            if bq > 0:
                orders.append({"side": "buy", "type": "limit", "price": bpx, "qty": bq})
            if sq > 0 and apx > bpx:
                orders.append({"side": "sell", "type": "limit", "price": apx, "qty": sq})
            return orders[: self.max_orders]

        best_bid = float(best_bid)
        best_ask = float(best_ask)
        spread = best_ask - best_bid
        if not math.isfinite(spread) or spread <= 0:
            spread = self.tick

        self.spread_hist.append(spread)
        if len(self.spread_hist) > self.hist_len:
            self.spread_hist.pop(0)

        med = float(np.median(self.spread_hist))
        ticks = spread / self.tick
        if ticks <= 2.0 + 1e-9:
            tight = True
        elif spread > 1.5 * med + 1e-12:
            tight = False
        else:
            tight = spread <= med + 1e-12

        # Inventory-aware target
        target = int(round(sig * self.max_pos * 0.8))
        target = max(-self.max_pos, min(self.max_pos, target))
        inv_frac = pos / float(self.max_pos)

        if tight:
            # ---- take liquidity ----
            diff = target - pos
            if abs(sig) < 0.08:
                # weak signal: lean inventory back toward flat
                diff = -int(math.copysign(min(abs(pos), self.max_qty // 2), pos)) if pos != 0 else 0
            if diff == 0:
                # still trade a little in the signal direction to stay active
                if sig >= 0 and pos < self.max_pos:
                    diff = 2
                elif sig < 0 and pos > -self.max_pos:
                    diff = -2
                else:
                    diff = -2 if pos > 0 else 2
            # Scale size with conviction, keep it bounded
            q = self.clamp_qty(max(1, min(abs(diff), int(round(3 + 7 * abs(sig))))))
            if diff > 0:
                q = self.clamp_qty(min(q, self.max_pos - pos))
                if q > 0 and best_ask <= hi:
                    orders.append({"side": "buy", "type": "market", "qty": q})
            else:
                q = self.clamp_qty(min(q, self.max_pos + pos))
                if q > 0 and best_bid >= lo:
                    orders.append({"side": "sell", "type": "market", "qty": q})
            # Passive quote on the opposite side at touch to earn spread back
            if pos > 0 and diff > 0:
                pass
            elif abs(pos) > self.max_pos * 0.5:
                if pos > 0:
                    px = self.rnd(min(max(best_ask, lo), hi))
                    sq = self.clamp_qty(min(self.max_qty // 2, pos))
                    if sq > 0:
                        orders.append({"side": "sell", "type": "limit", "price": px, "qty": sq})
                else:
                    px = self.rnd(min(max(best_bid, lo), hi))
                    bq = self.clamp_qty(min(self.max_qty // 2, -pos))
                    if bq > 0:
                        orders.append({"side": "buy", "type": "limit", "price": px, "qty": bq})
        else:
            # ---- provide liquidity inside the wide spread ----
            # Fair value shifted by signal and inventory
            fair = mid + sig * 0.25 * spread - inv_frac * 0.3 * spread
            half = max(self.tick, 0.3 * spread)
            bid_px = fair - half
            ask_px = fair + half
            # Stay strictly inside the spread (improve the touch)
            bid_px = min(bid_px, best_ask - self.tick)
            ask_px = max(ask_px, best_bid + self.tick)
            bid_px = max(bid_px, best_bid + self.tick) if best_bid + self.tick < best_ask - self.tick else best_bid
            ask_px = min(ask_px, best_ask - self.tick) if best_ask - self.tick > best_bid + self.tick else best_ask
            bid_px = self.rnd(min(max(bid_px, lo), hi))
            ask_px = self.rnd(min(max(ask_px, lo), hi))
            if ask_px <= bid_px:
                ask_px = self.rnd(bid_px + self.tick)

            base = self.max_qty
            bq = self.clamp_qty(round(base * max(0.0, 1.0 - inv_frac)))
            sq = self.clamp_qty(round(base * max(0.0, 1.0 + inv_frac)))
            bq = self.clamp_qty(min(bq, self.max_pos - pos))
            sq = self.clamp_qty(min(sq, self.max_pos + pos))
            if bq > 0:
                orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": bq})
            if sq > 0:
                orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": sq})

            # Second, deeper layer to catch sweeps
            bid2 = self.rnd(min(max(best_bid, lo), hi))
            ask2 = self.rnd(min(max(best_ask, lo), hi))
            bq2 = self.clamp_qty(min(self.max_qty // 2, self.max_pos - pos - bq))
            sq2 = self.clamp_qty(min(self.max_qty // 2, self.max_pos + pos - sq))
            if bq2 > 0 and bid2 < bid_px:
                orders.append({"side": "buy", "type": "limit", "price": bid2, "qty": bq2})
            if sq2 > 0 and ask2 > ask_px:
                orders.append({"side": "sell", "type": "limit", "price": ask2, "qty": sq2})

            # Inactivity fallback: if passive quotes haven't filled, take a small clip
            if self.idle_steps >= self.idle_limit:
                if pos > self.max_pos * 0.3 or (pos > 0 and sig < 0):
                    side = "sell"
                elif pos < -self.max_pos * 0.3 or (pos < 0 and sig > 0):
                    side = "buy"
                else:
                    side = "buy" if sig >= 0 else "sell"
                q = 3
                if side == "buy":
                    q = self.clamp_qty(min(q, self.max_pos - pos))
                    if q > 0 and best_ask <= hi:
                        orders.append({"side": "buy", "type": "market", "qty": q})
                else:
                    q = self.clamp_qty(min(q, self.max_pos + pos))
                    if q > 0 and best_bid >= lo:
                        orders.append({"side": "sell", "type": "market", "qty": q})

        return orders[: self.max_orders]
