"""Auto trader on a paper account. PAPER ONLY: no exchange login, no order code, no real money.

It bets every 10-14 minute paper order that fills, sized as a share of the balance, and stops for the day after 3 losses.
The account is worked out from the saved fills and actual Kalshi results each time, so a restart cannot lose or repeat a bet.
"""
from __future__ import annotations
import datetime, math, zoneinfo

NY = zoneinfo.ZoneInfo("America/New_York")
SINCE = 1798052400                        # 2:00 PM ET, Dec 23, 2026: markets closing after this
START = 100.
MAX_LOSSES = 3                            # in one New York day, not in a row
PLANS = {"main": .10, "small": .03}       # share of the balance per bet

day = lambda t: datetime.datetime.fromtimestamp(t, NY).strftime("%Y-%m-%d")

def account(fills, share, now, start=START, max_losses=MAX_LOSSES):
    """fills: oldest first, each with ticker, filled, side, price, minutes, result (yes, no or None)."""
    bal = low = start; losses, bets, skipped, wins = {}, [], 0, 0
    for f in fills:
        d = day(f["filled"]); n = math.floor(bal * share / f["price"] + 1e-9)
        if losses.get(d, 0) >= max_losses or n < 1: skipped += 1; continue
        b = {"ticker": f["ticker"], "t": f["filled"], "minutes": f["minutes"], "side": f["side"], "price": f["price"], "contracts": n, "cost": round(n * f["price"], 2), "won": None, "pnl": None, "balance": None}
        if f["result"] in ("yes", "no"):
            b["won"] = f["result"] == f["side"].lower(); b["pnl"] = round(n * (b["won"] - f["price"]), 2); bal = round(bal + b["pnl"], 2); b["balance"] = bal; low = min(low, bal); wins += b["won"]
            if not b["won"]: losses[d] = losses.get(d, 0) + 1
        bets.append(b)
    today = day(now); mine = [b for b in bets if day(b["t"]) == today]; settled = sum(b["won"] is not None for b in bets)
    return {"share": share, "balance": bal, "lowest": low, "bets": len(bets), "settled": settled, "won": wins, "skipped": skipped,
            "today": {"bets": len(mine), "won": sum(b["won"] is True for b in mine), "lost": losses.get(today, 0), "pnl": round(sum(b["pnl"] or 0 for b in mine), 2)},
            "status": "DONE FOR TODAY" if losses.get(today, 0) >= max_losses else "OUT OF MONEY" if bal * share < .05 else "TRADING", "next_bet": round(bal * share, 2), "recent": bets[::-1][:12]}

def summary(store, now, live=None):
    fills = store.run("""SELECT o.ticker, o.filled, o.side, o.price, o.minutes, m.result FROM early_orders o LEFT JOIN early_markets m ON m.ticker=o.ticker
                         WHERE o.filled IS NOT NULL AND o.close>? ORDER BY o.filled""", (SINCE,))
    return {"paper_only": True, "since": SINCE, "start": START, "max_losses": MAX_LOSSES, **{k: account(fills, s, now) for k, s in PLANS.items()}, "order": (live or {}).get("order") if (live or {}).get("counts") else None}
