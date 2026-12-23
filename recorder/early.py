"""10-14 minute paper test. PAPER ONLY: it records limit orders that were never sent. No order code.

Frozen rule (Dec 23, 2026), do not tune during the test:
  - at 14, 13, 12, 11 and 10 minutes left, work out the odds of YES from Coinbase's price, the strike and recent volatility
  - if Kalshi's middle price is off by more than 4 points (and less than 25), paper-place one limit order at the best bid
    of the cheap side. One order per market, cancelled after 60 seconds, held to settlement
  - it counts as filled only if the other side's price comes all the way to the order. Resting orders pay no fee in this series
Markets closing before SINCE were used to find the rule and are never counted.
"""
from __future__ import annotations
import collections, csv, gzip, math, time
from pathlib import Path
from finalminute import cdf, num

SINCE = 1798045200                        # 12:00 PM ET, Dec 23, 2026
CHECKS = (840, 780, 720, 660, 600)
GAP, MAX_GAP, WAIT = .04, .25, 60
MIX = ((10, .2), (30, .3), (60, .3), (240, .2))        # minutes of history, weight
TARGET = 1200

class Engine:
    """Feed it recorder rows in order; it needs about 4 hours of history before it can price a market."""
    def __init__(self, store, since=SINCE):
        self.store, self.since = store, since
        store.run("CREATE TABLE IF NOT EXISTS early_markets(ticker TEXT PRIMARY KEY, close REAL, checks INTEGER, result TEXT)")
        store.run("CREATE TABLE IF NOT EXISTS early_orders(ticker TEXT PRIMARY KEY, close REAL, t REAL, minutes INTEGER, side TEXT, prob REAL, mid REAL, price REAL, size INTEGER, filled REAL)")
        self.done = {r["ticker"] for r in store.run("SELECT ticker FROM early_markets")}
        self.closes = collections.OrderedDict(); self.minute = None; self.px = None; self.basis = collections.deque(maxlen=20); self.m = None; self.live = {}
    def var(self, end):
        """Weighted mean squared one-minute log move ending at minute `end`; a missing minute repeats the last price."""
        p, last = [], None
        for k in range(end - 240, end + 1): last = self.closes.get(k, last); p.append(last)
        if p[0] is None or sum(k in self.closes for k in range(end - 240, end + 1)) < 216: return None
        sq = [math.log(b / a) ** 2 for a, b in zip(p, p[1:])]
        return sum(w * sum(sq[-n:]) / n for n, w in MIX)
    def odds(self, end, strike, left):
        s, v = self.closes.get(end), self.var(end)
        if not s or not v or len(self.basis) < 5: return None
        b = sorted(self.basis); n = len(b); base = (b[(n - 1) // 2] + b[n // 2]) / 2
        return cdf((s + base - strike) / (s * math.sqrt(v * (left - 60 + 20.5) / 60)))
    def finish(self):
        m, self.m = self.m, None
        if not m: return
        at_open = self.closes.get(int(m["close"] - 900) // 60)
        if at_open: self.basis.append(m["strike"] - at_open)
        if m["checks"] and m["close"] > self.since and m["ticker"] not in self.done:
            self.store.run("INSERT OR IGNORE INTO early_markets VALUES(?,?,?,NULL)", (m["ticker"], m["close"], m["checks"])); self.done.add(m["ticker"])
    def row(self, r):
        now = float(r[0]); k = int(now // 60)
        if self.minute is not None and k != self.minute and self.px:
            self.closes[self.minute + 1] = self.px                  # last price of the minute that just ended
            while len(self.closes) > 300: self.closes.popitem(last=False)
        self.minute = k; c = num(r[11]) if len(r) > 11 else None
        self.px = c or self.px if c or (self.px and k - max(self.closes, default=k) < 5) else None
        ticker, strike, close = r[1], num(r[2]), num(r[3])
        if self.m and self.m["ticker"] != ticker: self.finish()
        if not ticker or not strike or not close: self.live = {}; return
        if not self.m: self.m = {"ticker": ticker, "strike": strike, "close": close, "checks": 0, "next": [h for h in CHECKS if h <= close - now + 2], "order": None, "last": {}}
        m = self.m; left = close - now; bid, ask = num(r[6]), num(r[8]); o = m["order"]
        if o and not o["filled"] and o["t"] < now <= o["t"] + WAIT:
            other = ask if o["side"] == "YES" else round(1 - bid, 4) if bid is not None else None
            if other is not None and other <= o["price"] + 1e-9:
                o["filled"] = now
                if o["counts"]: self.store.run("UPDATE early_orders SET filled=? WHERE ticker=?", (now, ticker))
        while m["next"] and left <= m["next"][0]:
            h = m["next"].pop(0)
            if left < h - 5: continue                               # arrived late: skip this check, never backdate it
            p = self.odds(int(round((close - h) / 60)), strike, h)
            if p is None: m["last"] = {"note": "Collecting price history"}; continue
            m["checks"] += 1; mid = (bid + ask) / 2 if bid is not None and ask is not None else None
            m["last"] = {"minutes": h // 60, "prob": round(p, 4), "mid": mid}
            if m["order"] or mid is None or not (ask > bid and bid > .05 and ask < .95) or not GAP < abs(p - mid) < MAX_GAP: continue
            yes = p > mid; price, size = (bid, num(r[7])) if yes else (round(1 - ask, 4), num(r[9]))
            m["order"] = {"side": "YES" if yes else "NO", "price": price, "t": now, "filled": None, "minutes": h // 60, "counts": close > self.since and ticker not in self.done}
            if m["order"]["counts"]:
                self.store.run("INSERT OR IGNORE INTO early_orders VALUES(?,?,?,?,?,?,?,?,?,NULL)", (ticker, close, now, h // 60, m["order"]["side"], round(p, 4), mid, price, int(size or 0)))
        o = m["order"]; self.live = {"ticker": ticker, "left": round(left, 1), "counts": close > self.since, **m["last"],
            "order": {"side": o["side"], "price": o["price"], "minutes": o["minutes"], "state": "FILLED" if o["filled"] else "RESTING" if now <= o["t"] + WAIT else "NOT FILLED"} if o else None,
            "state": "CHECKING" if m["next"] else "DONE"}

def catch_up(engine, folder, now=None):
    """Rebuild price history, and any counted market missed while offline, from the saved files."""
    now = now or time.time()
    for f in sorted(Path(folder).glob("ticks2_*.csv.gz")):
        if f.stat().st_mtime < now - 7 * 3600: continue
        with gzip.open(f, "rt", newline="") as h:
            for i, r in enumerate(csv.reader(h)):
                if r and r[0] != "t" and len(r) > 11: engine.row(r)
                if i % 2000 == 0: time.sleep(.01)                  # leave room for the recording

def settle(store, fetch, now=None):
    for m in store.run("SELECT ticker FROM early_markets WHERE result IS NULL AND close<?", ((now or time.time()) - 5,)):
        r = fetch(m["ticker"])
        if r in ("yes", "no"): store.run("UPDATE early_markets SET result=? WHERE ticker=? AND result IS NULL", (r, m["ticker"]))

def summary(store, live=None):
    ms = {m["ticker"]: m["result"] for m in store.run("SELECT * FROM early_markets WHERE close>?", (SINCE,))}
    os_ = store.run("SELECT * FROM early_orders WHERE close>? ORDER BY t DESC", (SINCE,)); x = []
    for o in os_:
        o["result"] = ms.get(o["ticker"]); o["won"] = o["pnl"] = None
        if o["filled"] and o["result"]: o["won"] = o["result"] == o["side"].lower(); o["pnl"] = round(o["won"] - o["price"], 4); x.append(o["pnl"])
    n = len(x); out = {"orders": len(os_), "filled": sum(bool(o["filled"]) for o in os_), "settled": n}
    if n:
        mean = sum(x) / n; out.update(won=sum(bool(o["won"]) for o in os_), total=round(sum(x), 4), avg=round(mean, 4))
        if n >= 30: s = 1.96 * math.sqrt(sum((v - mean) ** 2 for v in x) / (n - 1) / n); out.update(low=round(mean - s, 4), high=round(mean + s, 4))
    verdict = f"Too early: {n:,} of {TARGET:,} fills" if n < TARGET else "Holding up" if out["low"] > 0 else "Losing" if out["high"] < 0 else "Not proven"
    return {"paper_only": True, "since": SINCE, "target": TARGET, "verdict": verdict, "markets": len(ms), "book": out, "live": live or {}, "recent": os_[:12]}
