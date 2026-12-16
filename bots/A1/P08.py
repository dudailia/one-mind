import math
import numpy as np


class Strategy:
    """
    Ring jobber, Bombay 1992.

    Day to day he stands in the ring and makes a two-way price, jobbing the
    turn and keeping his book light.  What he really lives for is the whisper
    that an operator is buying.  On the floor that shows up as steady
    buyer-initiated prints, big lots being lifted, bids piling up under the
    market, and the price creeping up tick after tick.  When he hears it, he
    stops jobbing and loads up, leaning on the operator's buying and riding
    behind him.

    The moment the buying dries up, he dumps.  That means sellers hitting
    bids, the price slipping off its high, or the rumour going stale.  After
    a busted rumour he stays shy of the stock for a while.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.ema_fast = None
        self.ema_slow = None
        self.last_mid = None

        # rumour state
        self.heat = 0
        self.rumour = False
        self.rumour_steps = 0
        self.peak = 0.0
        self.cold_steps = 0
        self.dumping = False
        self.cooldown = 0

        # normal jobbing book limit
        self.job_cap = 35

        # per-tick order book
        self._orders = []
        self._buy_room = 0
        self._sell_room = 0

    # ------------------------------------------------------------------ utils
    def _rp(self, p):
        t = self.tick
        return round(round(p / t) * t, 2)

    def _floor(self, p):
        t = self.tick
        return round(math.floor(p / t + 1e-9) * t, 2)

    def _ceil(self, p):
        t = self.tick
        return round(math.ceil(p / t - 1e-9) * t, 2)

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _add(self, side, typ, qty, price=None):
        if len(self._orders) >= self.max_orders:
            return
        qty = int(min(qty, self.max_q))
        if side == "buy":
            qty = min(qty, self._buy_room)
        else:
            qty = min(qty, self._sell_room)
        if qty <= 0:
            return
        o = {"side": side, "type": typ, "qty": int(qty)}
        if typ == "limit":
            if price is None or price <= 0:
                return
            o["price"] = float(price)
        self._orders.append(o)
        if side == "buy":
            self._buy_room -= qty
        else:
            self._sell_room -= qty

    # ------------------------------------------------------------ the whisper
    def _read_floor(self, obs, mid, sig):
        vols = list(obs.get("trade_volumes") or [])[-30:]
        flow = 0.0
        big_flow = 0.0
        if len(vols) >= 3:
            v = np.array(vols, dtype=float)
            av = np.abs(v)
            tot = av.sum()
            if tot > 0:
                flow = float(v.sum() / tot)
                med = float(np.median(av))
                if med > 0:
                    big = av > 2.5 * med
                    big_flow = float(v[big].sum() / tot)
            # recent prints weigh more: is the operator still lifting right now?
            recent = v[-8:]
            rt = np.abs(recent).sum()
            if rt > 0:
                flow = 0.5 * flow + 0.5 * float(recent.sum() / rt)

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(q for _, q in bids[:5]) if bids else 0
        aq = sum(q for _, q in asks[:5]) if asks else 0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        mom = 0.0
        if self.ema_fast is not None and self.ema_slow is not None:
            mom = (self.ema_fast - self.ema_slow) / max(sig, self.tick)

        score = 1.3 * flow + 1.0 * big_flow + 0.6 * imb + 0.5 * math.tanh(mom / 2.0)
        return score, flow, imb

    # ------------------------------------------------------------- main loop
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        t = self.tick
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")

        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        if not self._ok(bb):
            bb = mid - t
        if not self._ok(ba):
            ba = mid + t
        if ba <= bb:
            bb, ba = mid - t, mid + t
        spread = ba - bb
        self.last_mid = mid

        # EMAs on mid
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += 0.25 * (mid - self.ema_fast)
            self.ema_slow += 0.04 * (mid - self.ema_slow)

        # how much does this scrip swing?
        tp = list(obs.get("trade_prices") or [])
        if len(tp) >= 5:
            d = np.diff(np.array(tp[-40:], dtype=float))
            sig = float(np.std(d)) * math.sqrt(10.0)
        else:
            sig = 0.0
        sig = max(sig, 2 * t, 0.001 * mid)

        score, flow, imb = self._read_floor(obs, mid, sig)

        if self.cooldown > 0:
            self.cooldown -= 1

        # ------------------------------------------------ rumour bookkeeping
        if score > 0.65:
            self.heat += 1
        elif score < 0.2:
            self.heat = max(0, self.heat - 2)
        else:
            self.heat = max(0, self.heat - 1)

        if not self.rumour and not self.dumping:
            if self.heat >= 3 and self.cooldown == 0 and mid >= self.ema_slow:
                self.rumour = True
                self.rumour_steps = 0
                self.peak = mid
                self.cold_steps = 0

        if self.rumour:
            self.rumour_steps += 1
            self.peak = max(self.peak, mid)
            if score < 0.0:
                self.cold_steps += 1
            else:
                self.cold_steps = max(0, self.cold_steps - 1)

            trail = max(3.0 * sig, 0.006 * self.peak)
            busted = (
                self.cold_steps >= 2            # buying has dried up
                or score < -0.6                 # sellers hammering the bids
                or mid < self.peak - trail      # slipped off the high
                or (self.rumour_steps > 400 and score < 0.5)  # stale tip
            )
            if busted:
                self.rumour = False
                self.heat = 0
                self.dumping = pos > 0
                self.cooldown = 60

        if self.dumping and pos <= 0:
            self.dumping = False

        self._orders = []
        self._buy_room = self.max_pos - pos
        self._sell_room = self.max_pos + pos
        add = self._add

        # ------------------------------------------------- dump: get out
        if self.dumping:
            urgency = 2 if (score < -0.3 or mid < self.peak - 4 * sig) else 1
            left = pos
            for _ in range(urgency):
                if left <= 0:
                    break
                q = min(self.max_q, left)
                add("sell", "market", q)
                left -= q
            if left > 0:
                px = self._rp(ba - t) if spread > t else self._rp(ba)
                add("sell", "limit", min(self.max_q, left), px)
            return self._orders

        # ----------------------------------- rumour: ride behind the operator
        if self.rumour:
            need = self.max_pos - pos
            if need > 0:
                if score > 0.9:
                    n_mkt = 2
                elif score > 0.5:
                    n_mkt = 1
                else:
                    n_mkt = 0
                for _ in range(n_mkt):
                    if need <= 0:
                        break
                    q = min(self.max_q, need)
                    add("buy", "market", q)
                    need -= q
                # stack bids under the market where the operator is buying
                lvl = [self._rp(bb + t) if spread > 2 * t else self._rp(bb),
                       self._rp(bb), self._rp(bb - t)]
                for px in lvl:
                    if need <= 0:
                        break
                    if px >= ba:
                        px = self._rp(ba - t)
                    q = min(self.max_q, need)
                    add("buy", "limit", q, px)
                    need -= q
            # skim a little into spikes once the book is heavy
            if pos > 0.6 * self.max_pos:
                hi = self._ceil(max(ba + t, mid + 2.5 * sig))
                add("sell", "limit", 5, hi)
                add("sell", "limit", 5, self._ceil(hi + sig))
            return self._orders

        # -------------------------------------------------- ordinary jobbing
        # Lean long when the whisper is just starting; lean shy after a bust.
        lean = 0.0
        if score > 0.35 and self.cooldown == 0:
            lean = 0.4 * sig
        elif self.cooldown > 0:
            lean = -0.2 * sig

        inv = pos / float(self.job_cap)
        reservation = mid + lean - inv * max(spread, 2 * t) * 1.5

        half = max(t, 0.5 * spread)
        bid_px = min(bb + t if spread > 2 * t else bb, reservation - half * 0.5)
        ask_px = max(ba - t if spread > 2 * t else ba, reservation + half * 0.5)
        bid_px = self._floor(bid_px)
        ask_px = self._ceil(ask_px)
        if bid_px >= ba:
            bid_px = self._rp(ba - t)
        if ask_px <= bb:
            ask_px = self._rp(bb + t)
        if ask_px <= bid_px:
            ask_px = self._rp(bid_px + t)

        base = 5
        bq = base
        aq = base
        # keep the jobbing book within limits
        if pos >= self.job_cap:
            bq = 0
            aq = self.max_q
        elif pos <= -self.job_cap:
            aq = 0
            bq = self.max_q
        else:
            if pos > 0:
                aq = min(self.max_q, base + int(abs(inv) * 5))
                bq = max(1, base - int(abs(inv) * 4))
            elif pos < 0:
                bq = min(self.max_q, base + int(abs(inv) * 5))
                aq = max(1, base - int(abs(inv) * 4))

        # leftover from a big ride beyond the jobbing book: work it off
        if pos > self.job_cap + 10:
            add("sell", "market", min(self.max_q, pos - self.job_cap))
        elif pos < -(self.job_cap + 10):
            add("buy", "market", min(self.max_q, -pos - self.job_cap))

        if bq > 0 and bid_px > 0:
            add("buy", "limit", bq, bid_px)
            add("buy", "limit", 3, self._rp(bid_px - 2 * t))
        if aq > 0 and ask_px > 0:
            add("sell", "limit", aq, ask_px)
            add("sell", "limit", 3, self._rp(ask_px + 2 * t))

        return self._orders
