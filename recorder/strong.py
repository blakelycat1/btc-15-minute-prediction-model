"""Candle model paper test. PAPER ONLY: it records what a bet would have cost. No order code.

The value model (value.py) with more inputs: volatility odds from Coinbase one-minute closes and from one-minute high-low ranges,
and four 5-minute candle readings (distance from the 50 average, RSI 14, 9 vs 21 average, last hour's move).
Rule frozen Dec 24, 2026: same checks and one-second price test as value.py, but it needs over 3 cents expected profit after fees.
The weights come from the last 120 days of markets. The backtest refitted them every 3 weeks, so a new entry in FITS is due
about every 3 weeks; an entry only ever applies to markets closing after its start time.
"""
from __future__ import annotations
import json, math, time, urllib.parse, urllib.request
import value
from finalminute import cdf, num
from early import MIX

SINCE = 1798146000                        # 4:00 PM ET, Dec 24, 2026
EDGE, TARGET = .03, 1400
FITS = [(0, -0.010163628960048767, {"m": -0.01786866837690394, "m3": 0.35171671114186687, "g_close": -0.307080362507691, "g_range": 0.5317617091618292, "prev": 0.007661792166108874, "dk": 0.016525854960358008, "db": -0.0028810477098507267, "c_ema50": -0.007548009008106482, "c_rsi14": -0.18853155532501284, "c_ema9_21": 0.053986878101126165, "c_ret60m": -0.002050262101060072})]
URL = "https://api.exchange.coinbase.com/products/BTC-USD/candles?"
KEEP = 1200                               # minutes of candles

def fetch(now, minutes):
    """Finished one-minute Coinbase candles: {start minute: (high, low, close)}."""
    out, end = {}, int(now // 60)
    iso = lambda k: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(k * 60))
    for a in range(end - minutes, end, 300):
        q = urllib.parse.urlencode({"granularity": 60, "start": iso(a), "end": iso(min(end, a + 299))})
        with urllib.request.urlopen(urllib.request.Request(URL + q, headers={"User-Agent": "sentinel-recorder/1"}), timeout=8) as r: rows = json.load(r)
        out.update({int(x[0]) // 60: (float(x[2]), float(x[1]), float(x[4])) for x in rows if int(x[0]) // 60 < end})
        time.sleep(.2)
    return out

def ema(x, alpha):
    """Weighted mean of all values, newest heaviest (same as pandas ewm)."""
    a = b = 0.
    for v in x: a, b = a * (1 - alpha) + v, b * (1 - alpha) + 1
    return a / b

def candles(bars, end):
    """The four 5-minute readings from the last finished 5-minute candle. `bars` is a list of one-minute bars ending at minute `end`."""
    x = bars[:len(bars) - end % 5]; x = x[len(x) % 5:]; g = [x[i:i + 5] for i in range(0, len(x), 5)]
    if len(g) < 100: return None
    c = [q[-1][2] for q in g]; atr = sum(max(b[0] for b in q) - min(b[1] for b in q) for q in g[-14:]) / 14
    d = [math.log(b / a) for a, b in zip(c, c[1:])]; up, dn = ema([max(v, 0) for v in d], 1 / 14), ema([max(-v, 0) for v in d], 1 / 14)
    l = d[-48:]; mean = sum(l) / 48; sd = math.sqrt(sum((v - mean) ** 2 for v in l) / 47)
    if not atr or not sd or not up + dn: return None
    clip = lambda v: min(5., max(-5., v)); e = lambda n: ema(c, 2 / (n + 1))
    return {"c_ema50": clip((c[-1] - e(50)) / atr), "c_rsi14": up / (up + dn) - .5, "c_ema9_21": clip((e(9) - e(21)) / atr), "c_ret60m": clip(math.log(c[-1] / c[-13]) / (sd * 12 ** .5))}

class Engine(value.Engine):
    name, edge = "strong", EDGE
    def __init__(self, store, since=SINCE): super().__init__(store, since); self.official = {}; self.own = {}; self.cur = None
    def refresh(self, now=None, get=fetch):
        now = now or time.time(); old = self.official; new = {**old, **get(now, 10 if old and max(old) > now // 60 - 8 else KEEP)}
        self.official = {k: v for k, v in new.items() if k >= now // 60 - KEEP - 480}     # swapped in one step: the sampler reads it
    def bars(self, end):
        """One-minute bars up to minute `end`. The newest may not be published yet: then my own recording fills in."""
        off, out, last, gaps = self.official, [], None, 0
        for k in range(end - KEEP, end):
            b = off.get(k) or self.own.get(k)
            if b: last = b[2]
            elif last is None: continue
            else: gaps += 1; b = (last, last, last)
            out.append(b)
        return out if len(out) >= 520 and gaps < 60 and (off.get(end - 1) or self.own.get(end - 1)) else None
    def row(self, r):
        k = int(float(r[0]) // 60); p = num(r[11]) if len(r) > 11 else None
        if self.cur and self.cur[0] != k:
            self.own[self.cur[0]] = tuple(self.cur[1:])
            for old in [x for x in self.own if x < k - KEEP]: del self.own[old]
            self.cur = None
        if p:
            if self.cur: self.cur[1] = max(self.cur[1], p); self.cur[2] = min(self.cur[2], p); self.cur[3] = p
            else: self.cur = [k, p, p, p]
        super().row(r)
    def estimate(self, h, end, strike, mid, o, prev, kalshi_move):
        b = self.bars(end); f = candles(b, end) if b else None
        if not f or len(self.basis) < 5: return None
        s = b[-1][2]; z = sorted(self.basis); n = len(z); base = (z[(n - 1) // 2] + z[n // 2]) / 2
        cl = [math.log(y[2] / x[2]) ** 2 for x, y in zip(b[-241:], b[-240:])]; rg = [math.log(x[0] / x[1]) ** 2 / (4 * math.log(2)) for x in b[-240:]]
        v = [sum(w * sum(q[-n:]) / n for n, w in MIX) for q in (cl, rg)]
        if min(v) <= 0: return None
        for name, q in zip(("g_close", "g_range"), v): f[name] = cdf((s + base - strike) / (s * math.sqrt(q * (h - 60 + 20.5) / 60))) - mid
        f.update(m=mid - .5, m3=(mid - .5) ** 3, prev=0. if prev is None else prev - .5, dk=kalshi_move or 0., db=(s / b[-2][2] - 1) / math.sqrt(v[0]) if h < value.CHECKS[0] else 0.)
        const, w = [x[1:] for x in FITS if x[0] < end * 60 + h][-1]
        self.inputs = f; return const + sum(w[k] * f[k] for k in w)

def settle(store, fetch_result, now=None): value.settle(store, fetch_result, now, "strong")
def summary(store, live=None): return value.summary(store, live, "strong", SINCE, TARGET)
