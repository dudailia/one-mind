# Strategy: Liquidity-conditioned momentum that follows mid moves made while the book is deep and tight, fades moves made while the book is thin or the spread is wide (illiquid, transient moves), smoothed over ~15 steps, residualized online by RLS against book imbalance, signed tape flow, 5-step and 30-step returns and the 240-step price z-score, and steered to a volatility-normalized target with passive and market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.prev_mid = None
        self.prev_L = 0.0
        self.var_r = None
        self.spr_ema = None
        self.depth_ema = None
        self.sig = 0.0

        # RLS state: features = [const, imb, flow, ret5, ret30, z240]
        self.nf = 6
        self.theta = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.995
        self.res_var = 1e-4

        self.prev_trades = []
        self.flow_ema = 0.0
        self.flow_scale = 1.0

        self.prev_pos = 0
        self.since_change = 0

    # ---------- helpers ----------
    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        m, q = len(cur), len(prev)
        new = []
        if q == 0:
            new = cur[-5:] if m else []
        else:
            found = m
            for n in range(0, m + 1):
                k = m - n
                if k == 0:
                    found = m
                    break
                if k > q:
                    continue
                c = min(k, 10)
                if cur[k - c:k] == prev[q - c:q]:
                    found = n
                    break
            new = cur[m - found:] if found > 0 else []
        self.prev_trades = cur
        return new

    def _rls(self, x, y):
        Px = self.P.dot(x)
        denom = self.lam + float(x.dot(Px))
        if denom <= 1e-12:
            return y
        k = Px / denom
        err = y - float(self.theta.dot(x))
        self.theta = self.theta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        # keep P bounded
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e6:
            self.P = np.eye(self.nf) * 10.0
        return err

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is None or (isinstance(best_bid, float) and math.isnan(best_bid)):
            best_bid = mid - self.tick
        if best_ask is None or (isinstance(best_ask, float) and math.isnan(best_ask)):
            best_ask = mid + self.tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        if mid <= 0:
            mid = 0.5 * (best_bid + best_ask)
        spread = float(obs.get("spread", best_ask - best_bid) or (best_ask - best_bid))
        spread = max(spread, self.tick)
        pos = int(obs.get("position", 0))

        # activity tracking
        if pos != self.prev_pos:
            self.since_change = 0
        else:
            self.since_change += 1
        self.prev_pos = pos

        # ---- tape ----
        new = self._new_trades(list(obs.get("trade_prices") or []),
                               list(obs.get("trade_volumes") or []))
        flow = float(sum(v for _, v in new))
        self.flow_scale = 0.98 * self.flow_scale + 0.02 * max(abs(flow), 1.0)
        flow_n = flow / max(self.flow_scale, 1e-9)

        # ---- book liquidity ----
        bq = sum(float(q) for _, q in bids[:5])
        aq = sum(float(q) for _, q in asks[:5])
        depth = max(bq + aq, 1.0)
        b1 = float(bids[0][1]) if bids else 0.0
        a1 = float(asks[0][1]) if asks else 0.0
        imb = (b1 - a1) / max(b1 + a1, 1.0)

        if self.spr_ema is None:
            self.spr_ema = spread
            self.depth_ema = depth
        self.spr_ema = 0.99 * self.spr_ema + 0.01 * spread
        self.depth_ema = 0.99 * self.depth_ema + 0.01 * depth
        L = math.log(spread / max(self.spr_ema, 1e-9)) - 0.5 * math.log(depth / max(self.depth_ema, 1e-9))
        L = max(-2.0, min(2.0, L))

        # ---- price history ----
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        rn = 0.0
        if self.prev_mid is not None and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
            if self.var_r is None:
                self.var_r = max(r * r, 1e-8)
            self.var_r = 0.98 * self.var_r + 0.02 * max(r * r, 1e-10)
            rn = r / math.sqrt(self.var_r)
            rn = max(-4.0, min(4.0, rn))
        self.prev_mid = mid

        # liquidity-conditioned move: follow liquid moves, fade illiquid ones
        Lavg = 0.5 * (L + self.prev_L)
        self.prev_L = L
        cond = -math.tanh(1.5 * Lavg)
        self.sig = (1.0 - 1.0 / 15.0) * self.sig + (1.0 / 15.0) * cond * rn

        # ---- control factors ----
        n = len(self.mids)
        vol = math.sqrt(self.var_r) if self.var_r else 1e-3

        def ret(k):
            if n > k and self.mids[-1 - k] > 0:
                return math.log(self.mids[-1] / self.mids[-1 - k]) / (vol * math.sqrt(k))
            return 0.0

        r5 = max(-4.0, min(4.0, ret(5)))
        r30 = max(-4.0, min(4.0, ret(30)))
        z = 0.0
        if n >= 40:
            w = np.array(self.mids[-240:])
            sd = float(w.std())
            if sd > 1e-9:
                z = (mid - float(w.mean())) / sd
        z = max(-4.0, min(4.0, z))
        x = np.array([1.0, imb, max(-4.0, min(4.0, flow_n)), r5, r30, z])

        resid = self._rls(x, self.sig)
        self.res_var = 0.99 * self.res_var + 0.01 * resid * resid
        s = resid / math.sqrt(max(self.res_var, 1e-12))

        step = int(obs.get("step", 0))
        if step < 30:
            target = int(round(np.random.choice([-1, 1]) * 3)) if self.since_change >= 2 else pos
        else:
            target = int(round(self.max_pos * 0.8 * math.tanh(0.7 * s)))
        target = max(-self.max_pos, min(self.max_pos, target))

        # ---- execution ----
        orders = []
        gap = target - pos

        def add(side, typ, qty, price=None):
            qty = int(min(qty, self.max_qty))
            if side == "buy":
                qty = min(qty, self.max_pos - pos)
            else:
                qty = min(qty, self.max_pos + pos)
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = round(price / self.tick) * self.tick
            orders.append(o)

        if abs(gap) >= 1:
            side = "buy" if gap > 0 else "sell"
            ag = abs(gap)
            if ag > 25 or self.since_change >= 2:
                mq = min(ag, self.max_qty if ag > 25 else 3)
                add(side, "market", mq)
                rest = ag - mq
            else:
                rest = ag
            if rest > 0:
                if side == "buy":
                    px = best_bid + (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = min(px, best_ask - self.tick) if best_ask - self.tick >= best_bid else best_bid
                else:
                    px = best_ask - (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = max(px, best_bid + self.tick) if best_bid + self.tick <= best_ask else best_ask
                add(side, "limit", rest, px)
        elif self.since_change >= 2:
            # keep active: small nudge, reducing inventory if any
            if pos > 0:
                add("sell", "market", 1)
            elif pos < 0:
                add("buy", "market", 1)
            else:
                add("buy" if s >= 0 else "sell", "market", 1)

        return orders
