"""Auto trader on a paper account. PAPER ONLY: no exchange login, no order code, no real money.

From 12:00 PM ET on Dec 24, 2026 it bets every value-model paper bet (value.py). Before that it bet every 10-14 minute paper order
that filled, and the final-minute signal for one market. EARLY_UNTIL and FINAL_UNTIL switched those off; their bets stay in the account.
Each bet is a share of the balance: 10% at first, 3% for bets made from SMALLER_FROM on. There is no daily loss limit. Until STOP_UNTIL it stopped for the day after 3 losses, counting an
open bet as a possible loss; bets it skipped under that rule stay skipped.
The account is worked out from the saved bets and actual Kalshi results each time, so a restart cannot lose or repeat a bet.
"""
from __future__ import annotations
import datetime, math, zoneinfo
from finalminute import PRIMARY

NY = zoneinfo.ZoneInfo("America/New_York")
SINCE = {"early": 1798052400, "final": 1798056000, "value": 1798131600}     # markets closing after 2:00 PM and 3:00 PM ET, Dec 23, and 12:00 PM ET, Dec 24, 2026
EARLY_UNTIL = 1798131600                  # 10-14 minute orders switched off after the market that closed at 12:00 PM ET, Dec 24, 2026
FINAL_UNTIL = 1798056900                  # final-minute bets switched off after the market that closed at 3:15 PM ET, Dec 23, 2026
START = 100.
MAX_LOSSES = 3                            # in one New York day, not in a row, both signals together
STOP_UNTIL = 1798059600                   # the daily loss stop was removed at 4:00 PM ET, Dec 23, 2026; it still applies to bets before that
SMALLER_FROM = 1798141860                 # 2:51 PM ET, Dec 24, 2026: the main account went from 10% to 3% a bet. Its balance and past bets are unchanged
PLANS = {"main": ((0, .10), (SMALLER_FROM, .03)), "small": .03}       # share of the balance per bet, with start times if it changed
KINDS = ("early", "final", "value")

day = lambda t: datetime.datetime.fromtimestamp(t, NY).strftime("%Y-%m-%d")

def cost(n, price, kind):
    """Total paid. Resting early orders pay no fee; final-minute and value bets pay Kalshi's taker fee, rounded up to a cent."""
    return round(n * price + (math.ceil(7 * n * price * (1 - price) - 1e-9) / 100 if kind != "early" else 0), 2)

def contracts(budget, price, kind, size=None):
    n = math.floor(budget / price + 1e-9)
    if kind != "early": n = min(n, int(size or 0))     # cannot buy more than was for sale
    while n > 0 and cost(n, price, kind) > budget + .005: n -= 1
    return n

def account(signals, share, now, start=START, max_losses=MAX_LOSSES, stop_until=STOP_UNTIL):
    """signals: ticker, kind, t, close, side, price, size, minutes, result (yes, no or None), in any order."""
    steps = share if isinstance(share, tuple) else ((0, share),); at = lambda t: [x for a, x in steps if a <= t][-1]
    bal = low = start; losses, bets, open_, skipped = {}, [], [], 0
    def settle(until):
        nonlocal bal, low
        for b in sorted((b for b in open_ if b["close"] <= until and b["result"] in ("yes", "no")), key=lambda b: (b["close"], b["t"])):
            open_.remove(b); b["won"] = b["result"] == b["side"].lower(); b["pnl"] = round(b["contracts"] * b["won"] - b["cost"], 2)
            bal = round(bal + b["pnl"], 2); b["balance"] = bal; low = min(low, bal)
            if not b["won"]: losses[day(b["t"])] = losses.get(day(b["t"]), 0) + 1
    for s in sorted(signals, key=lambda s: (s["t"], s["kind"])):
        settle(s["t"]); d = day(s["t"]); cash = bal - sum(b["cost"] for b in open_)
        n = contracts(min(bal * at(s["t"]), cash), s["price"], s["kind"], s.get("size"))
        if n < 1 or s["t"] < stop_until and losses.get(d, 0) + sum(day(b["t"]) == d for b in open_) >= max_losses: skipped += 1; continue
        b = {**{k: s.get(k) for k in ("ticker", "kind", "t", "close", "minutes", "side", "price", "result")}, "contracts": n, "cost": cost(n, s["price"], s["kind"]), "won": None, "pnl": None, "balance": None}
        bets.append(b); open_.append(b)
    settle(math.inf); share = at(now); today = day(now); mine = [b for b in bets if day(b["t"]) == today]
    tally = lambda x: {"bets": len(x), "settled": sum(b["won"] is not None for b in x), "won": sum(b["won"] is True for b in x), "pnl": round(sum(b["pnl"] or 0 for b in x), 2)}
    return {"share": share, "balance": bal, "lowest": low, **{k: v for k, v in tally(bets).items() if k != "pnl"}, "skipped": skipped, "by": {k: tally([b for b in bets if b["kind"] == k]) for k in KINDS},
            "today": {"bets": len(mine), "won": sum(b["won"] is True for b in mine), "lost": losses.get(today, 0), "pnl": round(sum(b["pnl"] or 0 for b in mine), 2)},
            "status": "DONE FOR TODAY" if now < stop_until and losses.get(today, 0) >= max_losses else "OUT OF MONEY" if bal * share < .05 else "TRADING", "next_bet": round(bal * share, 2),
            "open": [b for b in open_ if b["close"] > now], "recent": bets[::-1][:12]}

def signals(store):
    early = store.run("""SELECT o.ticker, 'early' kind, o.filled t, o.close, o.side, o.price, o.size, o.minutes, m.result FROM early_orders o LEFT JOIN early_markets m ON m.ticker=o.ticker
                         WHERE o.filled IS NOT NULL AND o.close>? AND o.close<=?""", (SINCE["early"], EARLY_UNTIL))
    final = store.run("""SELECT b.ticker, 'final' kind, b.t, b.close, b.side, b.price, b.size, 0 minutes, m.result FROM bets b LEFT JOIN markets m ON m.ticker=b.ticker
                         WHERE b.delay=? AND b.close>? AND b.close<=?""", (PRIMARY, SINCE["final"], FINAL_UNTIL))
    value = store.run("""SELECT b.ticker, 'value' kind, b.t, b.close, b.side, b.price, b.size, b.minutes, m.result FROM value_bets b LEFT JOIN value_markets m ON m.ticker=b.ticker
                         WHERE b.close>?""", (SINCE["value"],)) if store.run("SELECT 1 FROM sqlite_master WHERE name='value_bets'") else []
    return early + final + value

def summary(store, now, live=None):
    x = signals(store)
    return {"paper_only": True, "since": SINCE, "final_until": FINAL_UNTIL, "early_until": EARLY_UNTIL, "start": START, "max_losses": MAX_LOSSES if now < STOP_UNTIL else None, "stop_until": STOP_UNTIL, **{k: account(x, s, now) for k, s in PLANS.items()}, "order": (live or {}).get("order") if (live or {}).get("counts") and now < EARLY_UNTIL else None}
