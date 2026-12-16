# Strategy: Flow-unexplained price-move fader that estimates a rolling Kyle-lambda (price impact per unit of signed trade flow), isolates the part of recent mid moves NOT justified by order flow, and leans against that cumulative residual over a ~12-step horizon via passive touch quotes plus small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = None
        self.prev_mid = None
        self.dmids = []
        self.flows = []
        self.resids = []
        self.mid_hist = []
        self.W = 60
        self.H = 12
        self.last_pos = 0
        self.idle = 0
        self.target_s = 0.0

    def _new_trades(self, cur):
        prev = self.prev_trades
        if prev is None:
            return []
        n = len(cur)
        m = len(prev)
        for shift in range(0, n + 1):
            overlap = n - shift
            if overlap <= 0:
                return cur
            if overlap <= m and cur[:overlap] == prev[m - overlap:]:
                return cur[overlap:]
        return cur

    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = float(obs["mid"])
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid") or (bids[0][0] if bids else mid - self.tick))
        best_ask = float(obs.get("best_ask") or (asks[0][0] if asks else mid + self.tick))
        if not (best_ask > best_bid):
            best_bid = mid - self.tick
            best_ask = mid + self.tick
        spread = best_ask - best_bid

        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        k = min(len(tp), len(tv))
        cur = list(zip(tp[-k:] if k else [], tv[-k:] if k else []))
        new = self._new_trades(cur)
        self.prev_trades = cur
        flow = float(sum(v for _, v in new))

        # idle tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        self.mid_hist.append(mid)
        if len(self.mid_hist) > 300:
            self.mid_hist.pop(0)

        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            self.dmids.append(dm)
            self.flows.append(flow)
            if len(self.dmids) > self.W:
                self.dmids.pop(0)
                self.flows.pop(0)
            x = np.array(self.flows)
            y = np.array(self.dmids)
            sxx = float(np.dot(x, x))
            lam = float(np.dot(x, y)) / (sxx + 1e-9) if sxx > 0 else 0.0
            if lam < 0:
                lam = 0.0
            res = dm - lam * flow
            self.resids.append(res)
            if len(self.resids) > self.W:
                self.resids.pop(0)
        self.prev_mid = mid

        # compute target from cumulative flow-unexplained move
        z = 0.0
        if len(self.resids) >= 20:
            r = np.array(self.resids)
            sd = float(np.std(r)) + 1e-6
            cum = float(np.sum(r[-self.H:]))
            z = cum / (sd * math.sqrt(self.H))
        zc = max(-2.5, min(2.5, z))
        raw_target = -zc / 2.5 * self.maxpos * 0.9
        self.target_s = 0.6 * self.target_s + 0.4 * raw_target
        target = self.target_s

        # price-band awareness (reference ~ 300-step average)
        ref = float(np.mean(self.mid_hist))
        if mid > ref * 1.035 and target > 0:
            target *= 0.3
        if mid < ref * 0.965 and target < 0:
            target *= 0.3

        target = int(round(max(-self.maxpos, min(self.maxpos, target))))
        gap = target - pos
        orders = []

        # aggressive catch-up for large gaps
        mkt_done = 0
        if abs(gap) >= 20:
            q = min(self.maxq, abs(gap) // 2)
            if q > 0:
                orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": int(q)})
                mkt_done = q if gap > 0 else -q
        elif self.idle >= 2:
            if gap != 0:
                q = max(1, min(3, abs(gap)))
                side = "buy" if gap > 0 else "sell"
            else:
                q = 1
                if pos > 0:
                    side = "sell"
                elif pos < 0:
                    side = "buy"
                else:
                    side = "buy" if np.random.rand() < 0.5 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
            mkt_done = q if side == "buy" else -q

        rem = gap - mkt_done

        # passive quotes at / inside the touch
        improve = spread >= 2 * self.tick - 1e-9
        bpx = best_bid + self.tick if improve else best_bid
        apx = best_ask - self.tick if improve else best_ask
        if apx <= bpx:
            bpx, apx = best_bid, best_ask

        if rem > 0:
            bq = min(self.maxq, rem)
            sq = 1
        elif rem < 0:
            bq = 1
            sq = min(self.maxq, -rem)
        else:
            bq = 2
            sq = 2

        proj = pos + mkt_done
        bq = min(bq, self.maxpos - proj)
        sq = min(sq, self.maxpos + proj)
        if bq > 0 and len(orders) < self.maxo:
            orders.append({"side": "buy", "type": "limit", "price": self._r(bpx), "qty": int(bq)})
        if sq > 0 and len(orders) < self.maxo:
            orders.append({"side": "sell", "type": "limit", "price": self._r(apx), "qty": int(sq)})

        return orders[: self.maxo]
