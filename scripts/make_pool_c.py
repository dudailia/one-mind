"""Write pool C: 40 bots implemented by the ONE MIND author (with Claude Code) from named,
human-designed strategy families in the literature. The *designs* are human; the code is ours.

Design of the pool (fixed before any behavioral data from any pool existed):
- 8 families x 5 parameter settings. Families and sources:
    MOM  time-series momentum (Moskowitz, Ooi & Pedersen 2012; Jegadeesh & Titman 1993)
    MAX  moving-average crossover (Brock, Lakonishok & LeBaron 1992)
    BRK  channel breakout, Donchian / "Turtle" rules (Donchian 1960; Faith 2007)
    MRV  Bollinger-band z-score mean reversion (Bollinger 2001; Avellaneda & Lee 2010 s-score)
    RSI  RSI contrarian (Wilder 1978)
    VAL  fundamentalist / value anchor, price vs a slow anchor (Chiarella & Iori 2002; Lux & Marchesi 1999)
    MMK  inventory-skewed market making (Avellaneda & Stoikov 2008; Ho & Stoll 1981)
    OFI  order-flow / book imbalance (Cont, Kukanov & Stoikov 2014; Chordia & Subrahmanyam 2004)
- Parameters are spread roughly log-uniformly across the ranges commonly used for each family,
  rescaled to simulator steps (lookbacks from ~10 to ~600 steps).
- Bots never see the fundamental value (it is not in the observation); VAL uses a slow EMA of the
  mid as its value anchor.
- Execution is the same for every directional bot: move toward the target position with a market
  order of at most max_order_qty per step. Market makers post limit quotes every step.

Run: uv run python scripts/make_pool_c.py   (overwrites bots/C/*.py deterministically)
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "bots" / "C"

COMMON = '''
class Strategy:
    def __init__(self, params):
        self.maxpos = int(params["max_position"])
        self.maxq = int(params["max_order_qty"])
        self.tick = float(params["tick_size"])
        self.mids = []
        self.target = 0
        self.setup()

    def push(self, mid, keep):
        self.mids.append(mid)
        if len(self.mids) > keep:
            del self.mids[0]

    def toward(self, obs, target):
        gap = int(target) - int(obs["position"])
        if gap == 0:
            return []
        q = min(self.maxq, abs(gap))
        return [{"side": "buy" if gap > 0 else "sell", "type": "market", "qty": q}]
'''

FAMILIES: dict[str, tuple[str, str, list[dict]]] = {
    "MOM": ("Time-series momentum: long if the return over the lookback is positive, short if negative.",
            '''
    def setup(self):
        self.L = {L}
        self.thr = {thr}

    def on_tick(self, obs):
        self.push(obs["mid"], self.L + 1)
        if len(self.mids) <= self.L:
            return []
        r = self.mids[-1] / self.mids[0] - 1.0
        if r > self.thr:
            self.target = self.maxpos
        elif r < -self.thr:
            self.target = -self.maxpos
        return self.toward(obs, self.target)
''', [dict(L=15, thr=0.0005), dict(L=40, thr=0.001), dict(L=100, thr=0.0015), dict(L=250, thr=0.002),
      dict(L=600, thr=0.003)]),
    "MAX": ("Moving-average crossover: long when the fast MA is above the slow MA, short when below.",
            '''
    def setup(self):
        self.F = {F}
        self.S = {S}

    def on_tick(self, obs):
        self.push(obs["mid"], self.S)
        if len(self.mids) < self.S:
            return []
        fast = sum(self.mids[-self.F:]) / self.F
        slow = sum(self.mids) / self.S
        self.target = self.maxpos if fast > slow else -self.maxpos
        return self.toward(obs, self.target)
''', [dict(F=5, S=20), dict(F=10, S=50), dict(F=20, S=100), dict(F=50, S=200), dict(F=100, S=500)]),
    "BRK": ("Donchian channel breakout: long above the N-step high, short below the N-step low; hold until the opposite break.",
            '''
    def setup(self):
        self.N = {N}

    def on_tick(self, obs):
        mid = obs["mid"]
        if len(self.mids) >= self.N:
            hi = max(self.mids)
            lo = min(self.mids)
            if mid > hi:
                self.target = self.maxpos
            elif mid < lo:
                self.target = -self.maxpos
        self.push(mid, self.N)
        return self.toward(obs, self.target)
''', [dict(N=20), dict(N=55), dict(N=110), dict(N=220), dict(N=450)]),
    "MRV": ("Bollinger z-score mean reversion: short above +k sd, long below -k sd, exit inside +-0.5 sd.",
            '''
    def setup(self):
        self.L = {L}
        self.k = {k}

    def on_tick(self, obs):
        self.push(obs["mid"], self.L)
        if len(self.mids) < self.L:
            return []
        m = sum(self.mids) / self.L
        v = sum((x - m) ** 2 for x in self.mids) / self.L
        sd = math.sqrt(v) if v > 0 else 0.0
        if sd <= 0:
            return self.toward(obs, self.target)
        z = (self.mids[-1] - m) / sd
        if z > self.k:
            self.target = -self.maxpos
        elif z < -self.k:
            self.target = self.maxpos
        elif abs(z) < 0.5:
            self.target = 0
        return self.toward(obs, self.target)
''', [dict(L=20, k=1.5), dict(L=50, k=2.0), dict(L=100, k=1.5), dict(L=200, k=2.0), dict(L=400, k=2.5)]),
    "RSI": ("RSI contrarian: buy when RSI < lo, sell when RSI > hi, flatten when RSI crosses 50.",
            '''
    def setup(self):
        self.n = {n}
        self.lo = {lo}
        self.hi = 100 - {lo}
        self.prev = None
        self.up = 0.0
        self.dn = 0.0
        self.count = 0

    def on_tick(self, obs):
        mid = obs["mid"]
        if self.prev is not None:
            d = mid - self.prev
            a = 1.0 / self.n
            self.up = (1 - a) * self.up + a * max(d, 0.0)
            self.dn = (1 - a) * self.dn + a * max(-d, 0.0)
            self.count += 1
        self.prev = mid
        if self.count < self.n or self.up + self.dn == 0:
            return self.toward(obs, self.target)
        rsi = 100.0 * self.up / (self.up + self.dn)
        if rsi < self.lo:
            self.target = self.maxpos
        elif rsi > self.hi:
            self.target = -self.maxpos
        elif (self.target > 0 and rsi > 50) or (self.target < 0 and rsi < 50):
            self.target = 0
        return self.toward(obs, self.target)
''', [dict(n=7, lo=25), dict(n=14, lo=30), dict(n=28, lo=30), dict(n=56, lo=35), dict(n=112, lo=40)]),
    "VAL": ("Fundamentalist: value anchor is a slow EMA of the mid; position proportional to the discount to the anchor.",
            '''
    def setup(self):
        self.a = 1.0 - 0.5 ** (1.0 / {H})
        self.band = {band}
        self.anchor = None
        self.count = 0

    def on_tick(self, obs):
        mid = obs["mid"]
        self.count += 1
        if self.anchor is None:
            self.anchor = mid
        self.anchor = (1 - self.a) * self.anchor + self.a * mid
        if self.count < 50:
            return []
        dev = mid / self.anchor - 1.0
        frac = max(-1.0, min(1.0, -dev / self.band))
        self.target = int(round(frac * self.maxpos))
        return self.toward(obs, self.target)
''', [dict(H=200, band=0.005), dict(H=500, band=0.01), dict(H=1000, band=0.01), dict(H=2000, band=0.015),
      dict(H=4000, band=0.02)]),
    "MMK": ("Inventory-skewed market maker: quotes both sides around the mid, shifting quotes against inventory.",
            '''
    def setup(self):
        self.half = {half}
        self.skew = {skew}
        self.size = {size}

    def on_tick(self, obs):
        mid = obs["mid"] / self.tick
        pos = obs["position"]
        r = mid - self.skew * pos
        bid = math.floor(r - self.half)
        ask = math.ceil(r + self.half)
        if ask <= bid:
            ask = bid + 1
        out = []
        if pos < self.maxpos:
            out.append({{"side": "buy", "type": "limit", "price": bid * self.tick, "qty": self.size}})
        if pos > -self.maxpos:
            out.append({{"side": "sell", "type": "limit", "price": ask * self.tick, "qty": self.size}})
        return out
''', [dict(half=1, skew=0.05, size=5), dict(half=2, skew=0.05, size=10), dict(half=3, skew=0.1, size=10),
      dict(half=5, skew=0.1, size=10), dict(half=8, skew=0.2, size=10)]),
    "OFI": ("Order-flow imbalance: trade with the recent signed flow (trade-based) or with top-of-book depth imbalance.",
            '''
    def setup(self):
        self.mode = "{mode}"
        self.W = {W}
        self.thr = {thr}

    def on_tick(self, obs):
        if self.mode == "trades":
            v = obs["trade_volumes"][-self.W:]
            tot = sum(abs(x) for x in v)
            imb = sum(v) / tot if tot > 0 else 0.0
        else:
            b = sum(q for _, q in obs["bids"][: self.W])
            a = sum(q for _, q in obs["asks"][: self.W])
            imb = (b - a) / (b + a) if b + a > 0 else 0.0
        if imb > self.thr:
            self.target = self.maxpos
        elif imb < -self.thr:
            self.target = -self.maxpos
        elif abs(imb) < self.thr / 3:
            self.target = 0
        return self.toward(obs, self.target)
''', [dict(mode="trades", W=10, thr=0.4), dict(mode="trades", W=25, thr=0.3), dict(mode="trades", W=50, thr=0.2),
      dict(mode="book", W=1, thr=0.5), dict(mode="book", W=5, thr=0.3)]),
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    i = 0
    for fam, (desc, body, settings) in FAMILIES.items():
        for prm in settings:
            i += 1
            hdr = (f'"""Pool C bot C{i:02d} - family {fam}. {desc}\n'
                   f'Parameters: {prm}. Coded by the ONE MIND author from a published human design\n'
                   f'(see scripts/make_pool_c.py for sources). Not generated by a model."""\n\nimport math\n')
            src = hdr + COMMON + body.format(**prm)
            (OUT / f"C{i:02d}.py").write_text(src)
    print(f"wrote {i} bots to {OUT}")


if __name__ == "__main__":
    main()
