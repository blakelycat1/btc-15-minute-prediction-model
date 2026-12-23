"""Final-minute paper test. PAPER ONLY: it records what a bet would have cost. No order code.

Kalshi settles on the average BRTI over the last 60 seconds, so part of the answer is known early.
Frozen rule (Dec 23, 2026), do not tune during the test:
  - 60 to 30 seconds left, five checks a second
  - odds = seconds already counted + the current index for the rest, using the last 5 minutes of volatility
  - paper-buy a side when it is cheaper than those odds by more than 1 cent after the taker fee
  - one bet per market. The price is read again after 0.4 s and 1.0 s; it counts only if it moved 1 cent or less
The 1.0 s book is the one that decides the test. Markets closing before SINCE were used to find the rule.
"""
from __future__ import annotations
import bisect, collections, csv, gzip, json, math, sqlite3, threading, time, urllib.parse, urllib.request
from pathlib import Path

SINCE = 1798041600                        # 11:00 AM ET, Dec 23, 2026
WINDOW = (30., 60.)
EDGE = .01
SLIP = .0101
DELAYS = {"0.4": 2, "1.0": 5}             # samples of 0.2 s
PRIMARY = "1.0"
TARGET = 100

fee = lambda p: .07 * p * (1 - p)
cdf = lambda z: .5 * (1 + math.erf(z / math.sqrt(2)))

def num(x):
    try: return float(x)
    except (TypeError, ValueError): return None

def odds(times, values, now, close, strike, current):
    """Chance of YES from actual index values only. None when too much of the last 5 minutes is missing."""
    def at(ts):
        i = bisect.bisect_right(times, ts + 1e-6) - 1
        return values[i] if i >= 0 and ts - times[i] < 2 else None
    sec = int(now); left = close - now
    h = [v for v in (at(sec - 300 + k) for k in range(301)) if v is not None]
    if len(h) < 250 or not 0 < left < 60.001: return None
    q = [b - a for a, b in zip(h, h[5:])]
    var1 = sum(x * x for x in q) / len(q) / 5                       # per second
    known = [v for v in (at(close - 60 + k) for k in range(max(0, math.floor(60 - left) + 1))) if v is not None]
    n = 60 - len(known)
    sd = math.sqrt(max(var1 * sum((n - i) ** 2 for i in range(n)) / 3600, 1e-9))
    return min(.9995, max(.0005, cdf(((sum(known) + n * current) / 60 - strike) / sd)))

class Store:
    def __init__(self, path):
        self.path, self.lock = str(path), threading.RLock()
        with self.db() as c:
            c.executescript("""PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS markets(ticker TEXT PRIMARY KEY, close REAL, samples INTEGER, signals INTEGER, result TEXT);
            CREATE TABLE IF NOT EXISTS bets(ticker TEXT, delay TEXT, close REAL, t REAL, left_s REAL, side TEXT, prob REAL, signal_ask REAL,
              price REAL, size INTEGER, fee REAL, PRIMARY KEY(ticker, delay));""")
    def db(self):
        c = sqlite3.connect(self.path, timeout=10); c.row_factory = sqlite3.Row; return c
    def run(self, q, a=()):
        with self.lock:
            c = self.db()
            try:
                with c: return [dict(r) for r in c.execute(q, a).fetchall()]
            finally: c.close()

class Engine:
    """Feed it recorder rows in order. The live sampler and the replay of saved files use the same code."""
    def __init__(self, store, since=SINCE, skip=()):
        self.store, self.since, self.skip = store, since, set(skip)
        self.times, self.values = collections.deque(), collections.deque(); self.m = None; self.i = 0; self.live = {}
    def finish(self):
        m, self.m = self.m, None
        if m and m["samples"]: self.store.run("INSERT OR IGNORE INTO markets VALUES(?,?,?,?,NULL)", (m["ticker"], m["close"], m["samples"], m["signals"]))
    def row(self, r):
        self.i += 1; now = float(r[0]); price, stamp = num(r[4]), num(r[5])
        if price and stamp and (not self.times or stamp > self.times[-1]):
            self.times.append(stamp); self.values.append(price)
            while self.times[0] < now - 330: self.times.popleft(); self.values.popleft()
        ticker, strike, close = r[1], num(r[2]), num(r[3])
        if self.m and self.m["ticker"] != ticker: self.finish()
        if not ticker or not strike or not close: self.live = {}; return
        left = close - now; bid, ask = num(r[6]), num(r[8])
        asks = {"YES": (ask, num(r[9])), "NO": (round(1 - bid, 4) if bid is not None else None, num(r[7]))}
        self.live = {"ticker": ticker, "left": round(left, 1), "state": "WAITING" if left > WINDOW[1] else "DONE"}
        if close <= self.since or ticker in self.skip or left > WINDOW[1] or left < WINDOW[0] - 3: return
        m = self.m
        if not m: m = self.m = {"ticker": ticker, "close": close, "samples": 0, "signals": 0, "queue": {d: collections.deque() for d in DELAYS}, "filled": {}}
        for d, q in m["queue"].items():                              # price check after the delay
            while q and q[0][0] <= self.i:
                _, t, l, side, p, was = q.popleft(); a, size = asks[side]
                if d not in m["filled"] and a is not None and 0 < a < 1 and a <= was + SLIP:
                    m["filled"][d] = (side, a); q.clear()
                    self.store.run("INSERT OR IGNORE INTO bets VALUES(?,?,?,?,?,?,?,?,?,?,?)", (ticker, d, close, t, round(l, 2), side, round(p, 4), was, a, int(size or 0), round(fee(a), 6)))
        if left <= WINDOW[0]: self.live["filled"] = m["filled"].get(PRIMARY); return
        cur = self.values[-1] if self.values and now - self.times[-1] < 2 else None
        p = odds(list(self.times), list(self.values), now, close, strike, cur) if cur else None
        if p is None: self.live["state"] = "NO DATA"; return
        m["samples"] += 1; signal = None
        for side, prob in (("YES", p), ("NO", 1 - p)):
            a = asks[side][0]
            if a is not None and .01 < a < .99 and prob - a - fee(a) > EDGE:
                signal = side; m["signals"] += 1
                for d, k in DELAYS.items():
                    if d not in m["filled"]: m["queue"][d].append((self.i + k, now, left, side, prob, a))
        self.live.update(state="CHECKING", prob=round(p, 4), yes_ask=asks["YES"][0], no_ask=asks["NO"][0], signal=signal, filled=m["filled"].get(PRIMARY))

def replay(store, folder, now=None, since=SINCE):
    """Score markets already saved on disk that the live engine did not see. Never touches markets it did see."""
    now = now or time.time(); seen = {r["ticker"] for r in store.run("SELECT ticker FROM markets")}
    e = Engine(store, since, seen)
    for f in sorted(Path(folder).glob("ticks2_*.csv.gz")):
        if f.stat().st_mtime < since - 600: continue
        with gzip.open(f, "rt", newline="") as h:
            for r in csv.reader(h):
                if r and r[0] != "t" and len(r) >= 10 and (num(r[3]) or 0) < now: e.row(r)
        time.sleep(.05)
    e.finish()

def summary(store, live=None):
    ms = store.run("SELECT * FROM markets WHERE close>?", (SINCE,)); res = {m["ticker"]: m["result"] for m in ms}
    bets = store.run("SELECT * FROM bets WHERE close>? ORDER BY t DESC", (SINCE,)); books = {}
    for b in bets:
        b["result"] = res.get(b["ticker"]); b["won"] = b["pnl"] = None
        if b["result"]: b["won"] = b["result"] == b["side"].lower(); b["pnl"] = round(b["won"] - b["price"] - b["fee"], 4)
    for d in DELAYS:
        x = [b["pnl"] for b in bets if b["delay"] == d and b["pnl"] is not None]; n = len(x); o = {"bets": sum(b["delay"] == d for b in bets), "settled": n}
        if n:
            mean = sum(x) / n; o.update(won=sum(b["delay"] == d and bool(b["won"]) for b in bets), total=round(sum(x), 4), avg=round(mean, 4))
            if n >= 10: s = 1.96 * math.sqrt(sum((v - mean) ** 2 for v in x) / (n - 1) / n); o.update(low=round(mean - s, 4), high=round(mean + s, 4))
        books[d] = o
    p = books[PRIMARY]; n = p["settled"]
    verdict = f"Too early: {n} of {TARGET} bets" if n < TARGET else "Holding up" if p["low"] > 0 else "Losing" if p["high"] < 0 else "Not proven"
    return {"paper_only": True, "since": SINCE, "target": TARGET, "primary": PRIMARY, "verdict": verdict, "markets": len(ms), "books": books,
            "live": live or {}, "recent": [b for b in bets if b["delay"] == PRIMARY][:12]}

def settle(store, fetch, now=None):
    """Fill in actual Kalshi results. Nothing is graded from my own numbers."""
    for m in store.run("SELECT ticker FROM markets WHERE result IS NULL AND close<?", ((now or time.time()) - 5,)):
        r = fetch(m["ticker"])
        if r in ("yes", "no"): store.run("UPDATE markets SET result=? WHERE ticker=? AND result IS NULL", (r, m["ticker"]))
