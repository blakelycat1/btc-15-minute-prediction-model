"""Value model paper test. PAPER ONLY: it records what a bet would have cost. No order code.

Learned from about 35,000 Kalshi markets (Dec 2025 to Dec 24, 2026): how far Kalshi's price tends to be off, given
the price itself, the volatility odds from early.py, the previous market's direction and the last minute's moves.
Frozen rule (Dec 24, 2026), do not tune during the test:
  - at 14, 13, 12, 11, 10, 9 and 8 minutes left, estimate Kalshi's error from the weights below
  - paper-buy at the ask when the expected profit is over 2 cents after the spread and the taker fee
  - one bet per market. The price is read again 1 second later; it counts only if it rose 1 cent or less
Markets closing before SINCE were used to fit the model and are never counted.
"""
from __future__ import annotations
import math, time
import early
from finalminute import fee, num

SINCE = 1798131600                        # 12:00 PM ET, Dec 24, 2026
CHECKS = (840, 780, 720, 660, 600, 540, 480)
EDGE, SLIP, DELAY = .02, .0101, 1.0
BASE = -.002893956739047493
WEIGHTS = {"m": .07726150271848384, "m3": -.2288773695592071, "gap": .27521925238933237, "prev": -.018020350296921908,
           "dk": -.0371722384155712, "db": .0013268012622230678}
TARGET = 3000

def error(mid, odds, prev=None, kalshi_move=None, btc_move=None):
    """Expected true chance of YES minus Kalshi's middle price. Unknown inputs count as neutral."""
    x = {"m": mid - .5, "m3": (mid - .5) ** 3, "gap": odds - mid, "prev": 0. if prev is None else prev - .5, "dk": kalshi_move or 0., "db": btc_move or 0.}
    return BASE + sum(WEIGHTS[k] * x[k] for k in WEIGHTS)

def signal(bid, ask, e, edge=EDGE):
    """Side and expected profit, or None. Buying NO at 1-bid pays the same fee as YES at bid."""
    m = (bid + ask) / 2
    for side, v in (("YES", e - (ask - m) - fee(ask)), ("NO", -e - (m - bid) - fee(bid))):
        if v > edge: return side, v
    return None

class Engine(early.Engine):
    """Feed it recorder rows in order. Shares the price history and volatility odds of the 10-14 minute test.
    strong.py reuses everything here except `estimate`, the bar and the table names."""
    name, edge = "value", EDGE
    def __init__(self, store, since=SINCE):
        super().__init__(store, since); self.last_market = None
        store.run(f"CREATE TABLE IF NOT EXISTS {self.name}_markets(ticker TEXT PRIMARY KEY, close REAL, checks INTEGER, result TEXT)")
        store.run(f"CREATE TABLE IF NOT EXISTS {self.name}_bets(ticker TEXT PRIMARY KEY, close REAL, t REAL, minutes INTEGER, side TEXT, prob REAL, mid REAL, was REAL, price REAL, size INTEGER, fee REAL, expected REAL)")
        self.done = {r["ticker"] for r in store.run(f"SELECT ticker FROM {self.name}_markets")}
    def estimate(self, h, end, strike, mid, o, prev, kalshi_move):
        s0, s1 = self.closes.get(end - 1), self.closes.get(end)
        return error(mid, o, prev, kalshi_move, (s1 / s0 - 1) / math.sqrt(self.var(end)) if s0 and h < CHECKS[0] else None)
    def finish(self):
        m, self.m = self.m, None
        if not m: return
        at_open = self.closes.get(int(m["close"] - 900) // 60)
        if at_open: self.basis.append(m["strike"] - at_open)
        self.last_market = (m["close"], m["strike"])
        if m["checks"] and m["counts"]:
            self.store.run(f"INSERT OR IGNORE INTO {self.name}_markets VALUES(?,?,?,NULL)", (m["ticker"], m["close"], m["checks"])); self.done.add(m["ticker"])
    def row(self, r):
        now = float(r[0]); k = int(now // 60)
        if self.minute is not None and k != self.minute and self.px:
            self.closes[self.minute + 1] = self.px
            while len(self.closes) > 300: self.closes.popitem(last=False)
        self.minute = k; c = num(r[11]) if len(r) > 11 else None
        self.px = c or self.px if c or (self.px and k - max(self.closes, default=k) < 5) else None
        ticker, strike, close = r[1], num(r[2]), num(r[3])
        if self.m and self.m["ticker"] != ticker: self.finish()
        if not ticker or not strike or not close: self.live = {}; return
        if not self.m:
            p = self.last_market                                    # a market's target is the price the one before it settled at
            self.m = {"ticker": ticker, "strike": strike, "close": close, "checks": 0, "next": [h for h in CHECKS if h <= close - now + 2], "bet": None, "ask": None, "mids": {},
                      "prev": float(strike >= p[1]) if p and p[0] == close - 900 else None, "last": {}, "counts": close > self.since and ticker not in self.done}
        m = self.m; left = close - now; bid, ask = num(r[6]), num(r[8])
        price = {"YES": (ask, num(r[9])), "NO": (round(1 - bid, 4) if bid is not None else None, num(r[7]))}
        q = m["ask"]
        if q and now >= q["t"] + DELAY - .05:
            m["ask"] = None; a, size = price[q["side"]]
            if now < q["t"] + 5 and a is not None and 0 < a < 1 and a <= q["was"] + SLIP and (size or 0) >= 1:
                m["bet"] = {"side": q["side"], "price": a, "minutes": q["minutes"]}
                if m["counts"]:
                    self.store.run(f"INSERT OR IGNORE INTO {self.name}_bets VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (ticker, close, now, q["minutes"], q["side"], q["prob"], q["mid"], q["was"], a, int(size), round(fee(a), 6), round(q["expected"], 4)))
        while m["next"] and left <= m["next"][0]:
            h = m["next"].pop(0)
            if left < h - 5: continue                               # arrived late: skip this check, never backdate it
            end = int(round((close - h) / 60)); o = self.odds(end, strike, h); mid = (bid + ask) / 2 if bid is not None and ask is not None else None
            if mid is not None: m["mids"][h] = mid
            if o is None: m["last"] = {"note": "Collecting price history"}; continue
            before = m["mids"].get(h + 60); e = self.estimate(h, end, strike, mid, o, m["prev"], mid - before if before is not None else None) if mid is not None else None
            if mid is not None and e is None: m["last"] = {"note": "Collecting candle history"}; continue
            m["checks"] += 1; m["last"] = {"minutes": h // 60, "mid": mid}
            if mid is None: continue
            p = min(.99, max(.01, mid + e)); m["last"]["prob"] = round(p, 4)
            if m["bet"] or m["ask"] or not (ask > bid and bid > .05 and ask < .95): continue
            g = signal(bid, ask, e, self.edge)
            if g: m["ask"] = {"t": now, "side": g[0], "was": price[g[0]][0], "prob": round(p, 4), "mid": mid, "minutes": h // 60, "expected": g[1]}
        self.live = {"ticker": ticker, "left": round(left, 1), "counts": m["counts"], **m["last"], "bet": m["bet"], "state": "CHECKING" if m["next"] else "DONE"}

def settle(store, fetch, now=None, name="value"):
    for m in store.run(f"SELECT ticker FROM {name}_markets WHERE result IS NULL AND close<?", ((now or time.time()) - 5,)):
        r = fetch(m["ticker"])
        if r in ("yes", "no"): store.run(f"UPDATE {name}_markets SET result=? WHERE ticker=? AND result IS NULL", (r, m["ticker"]))

def summary(store, live=None, name="value", since=SINCE, target=TARGET):
    ms = {m["ticker"]: m["result"] for m in store.run(f"SELECT * FROM {name}_markets WHERE close>?", (since,))}
    bets = store.run(f"SELECT * FROM {name}_bets WHERE close>? ORDER BY t DESC", (since,)); x = []
    for b in bets:
        b["result"] = ms.get(b["ticker"]); b["won"] = b["pnl"] = None
        if b["result"]: b["won"] = b["result"] == b["side"].lower(); b["pnl"] = round(b["won"] - b["price"] - b["fee"], 4); x.append(b["pnl"])
    n = len(x); out = {"bets": len(bets), "settled": n}
    if n:
        mean = sum(x) / n; out.update(won=sum(bool(b["won"]) for b in bets), total=round(sum(x), 4), avg=round(mean, 4))
        if n >= 30: s = 1.96 * math.sqrt(sum((v - mean) ** 2 for v in x) / (n - 1) / n); out.update(low=round(mean - s, 4), high=round(mean + s, 4))
    verdict = f"Too early: {n:,} of {target:,} bets" if n < target else "Holding up" if out["low"] > 0 else "Losing" if out["high"] < 0 else "Not proven"
    return {"paper_only": True, "since": since, "target": target, "verdict": verdict, "markets": len(ms), "book": out, "live": live or {}, "recent": bets[:12]}
