import math
import numpy as np


class Strategy:
    """
    'Everyone in my building bought, how can it fall?'

    A retired teacher trading with friends in a 2015-style boom. They treat the
    tape as the building's group chat. When buyer-initiated trades dominate and
    the price is climbing, the chat is buzzing and they pile in, borrowing on
    margin when the excitement gets loud. They never short. On ordinary dips
    they hold, and on deep dips where selling dries up they buy more, because
    'the authorities will step in'. Only two things make them sell. A margin
    call forces them back down to their own-money level. If the whole building
    is dumping and losses are severe, they capitulate fully, stay away
    nursing the wound, and come back only when the chat is roaring again.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Own savings vs. borrowed money
        self.savings_pos = int(round(self.max_pos * 0.5))
        self.margin_pos = self.max_pos

        self.mids = []
        self.heat = 0.0          # smoothed group-chat mood (flow imbalance)
        self.avg_cost = 0.0
        self.last_pos = 0
        self.last_ask = None
        self.last_mid = None
        self.cooldown = 0        # steps of licking wounds after capitulation
        self.scarred = 0.0       # extra excitement needed to come back
        self.support_used_at = -999

    # ----------------------------------------------------------------- helpers
    def _sigma(self):
        n = len(self.mids)
        if n < 6:
            return 0.002
        arr = np.array(self.mids[-60:], dtype=float)
        arr = arr[arr > 0]
        if len(arr) < 6:
            return 0.002
        r = np.diff(np.log(arr))
        s = float(np.std(r))
        if not np.isfinite(s) or s <= 0:
            return 0.002
        return s

    def _update_cost(self, pos, mid):
        delta = pos - self.last_pos
        if pos <= 0:
            self.avg_cost = 0.0
        elif delta > 0:
            fill = self.last_ask if self.last_ask is not None else mid
            if self.last_pos <= 0:
                self.avg_cost = fill
            else:
                self.avg_cost = (self.avg_cost * self.last_pos + fill * delta) / pos
        self.last_pos = pos

    def _buy_orders(self, qty, best_ask, aggressive):
        orders = []
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            if aggressive:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
            else:
                px = round(best_ask, 2)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
            qty -= q
        return orders

    def _sell_orders(self, qty):
        orders = []
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            orders.append({"side": "sell", "type": "market", "qty": int(q)})
            qty -= q
        return orders

    # ----------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if best_bid and best_ask and best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        if best_ask is None or not np.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + self.tick

        self._update_cost(pos, mid)
        self.mids.append(float(mid))
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        self.last_mid = mid

        # ---- read the group chat (signed trade flow) ----
        vols = list(obs.get("trade_volumes", []) or [])
        recent = vols[-20:]
        gross = sum(abs(v) for v in recent)
        imb = (sum(recent) / gross) if gross > 0 else 0.0
        self.heat = 0.75 * self.heat + 0.25 * imb

        last5 = vols[-6:]
        g5 = sum(abs(v) for v in last5)
        short_imb = (sum(last5) / g5) if g5 > 0 else 0.0

        if len(self.mids) < 15:
            self.last_ask = best_ask
            return []

        sigma = self._sigma()
        lookback = 10
        past = self.mids[-lookback - 1]
        mom_ret = math.log(mid / past) if past > 0 else 0.0
        z = mom_ret / (sigma * math.sqrt(lookback) + 1e-12)
        excitement = 0.6 * self.heat + 0.4 * math.tanh(z / 2.0)

        # The fear from the last crash slowly fades.
        self.scarred *= 0.995

        orders = []

        # ---- margin call / capitulation checks (only when holding) ----
        margin_th = max(0.015, 7.0 * sigma)
        panic_th = 2.0 * margin_th
        loss = (self.avg_cost - mid) / self.avg_cost if (pos > 0 and self.avg_cost > 0) else 0.0

        if pos > 0 and loss > panic_th and self.heat < -0.35:
            # The whole building is selling. Get out of everything.
            self.cooldown = 40
            self.scarred = 0.25
            self.last_ask = best_ask
            return self._sell_orders(pos)

        if pos > self.savings_pos and loss > margin_th:
            # The broker calls. Borrowed shares must go, whether they like it or not.
            self.last_ask = best_ask
            return self._sell_orders(pos - self.savings_pos)

        if self.cooldown > 0:
            self.cooldown -= 1
            # Even while hurting, a roaring chat can drag them back early.
            if excitement < 0.55 + self.scarred:
                self.last_ask = best_ask
                return []
            self.cooldown = 0

        # ---- decide how much to own ----
        target = pos  # default: hold through whatever happens
        hot = 0.35 + self.scarred
        warm = 0.15 + self.scarred * 0.5

        if excitement > hot:
            target = max(target, self.margin_pos)       # borrow, everyone's in
            aggressive = True
        elif excitement > warm:
            target = max(target, self.savings_pos)      # own money only
            aggressive = False
        else:
            aggressive = False

        # ---- 'the authorities will support the market' dip buying ----
        window = self.mids[-40:]
        hi = max(window)
        drop = (hi - mid) / hi if hi > 0 else 0.0
        dip_th = max(0.02, 4.0 * sigma * math.sqrt(20))
        if (drop > dip_th and short_imb > 0.2 and self.heat > -0.5
                and step - self.support_used_at > 8 and loss < margin_th * 0.8):
            add = 20 if pos < self.savings_pos else 10
            target = max(target, min(self.margin_pos, pos + add))
            self.support_used_at = step
            aggressive = False

        target = min(self.max_pos, max(0, target))
        need = target - pos
        if need > 0:
            orders.extend(self._buy_orders(need, best_ask, aggressive))

        self.last_ask = best_ask
        return orders
