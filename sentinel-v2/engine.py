"""Pure calculations for Sentinel's experimental paper-only research systems."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
from math import erf, sqrt, log, isfinite
from statistics import median, stdev, mean
from typing import Iterable

VERSION = "2.2.0-brti-execution"
STRATEGIES = ("combined", "trend", "breakout", "sweep", "order_flow")
LABELS = {"combined":"Sentinel confluence", "trend":"Trend continuation",
          "breakout":"Breakout confirmation", "sweep":"Liquidity sweep",
          "order_flow":"Order flow"}
CHECKS = ("History", "BTC trend", "Market structure", "Sweep / follow-through",
          "Taker pressure", "Volume", "Contract price", "Net edge")

def finite(x):
    try:
        f = float(x)
        return f if isfinite(f) else None
    except (ValueError, TypeError):
        return None

def normal_cdf(x):
    return 0.5 * (1 + erf(x / sqrt(2)))

def settlement_probability(current: float, strike: float, remaining: float,
                           sigma_min: float, known_final: list[float] | None = None,
                           *, known_window: dict | None = None):
    """Approximate arithmetic Brownian settlement average; sigma_min is USD/sqrt(min).
    During final minute, require actual preceding 1-second samples. No zero-vol certainty.
    """
    if not (current > 0 and strike > 0 and remaining > 0 and sigma_min > 0):
        return None
    t = remaining
    sigma = sigma_min / sqrt(60)
    if t >= 60:
        mu = current
        variance = sigma*sigma*(t-60+60/3)
    elif known_window is not None:
        # Official observed quarter-hour window: forecast only its unobserved ticks.
        n=known_window.get("count");avg=finite(known_window.get("value"))
        if type(n) is not int or not 1<=n<60 or avg is None or avg<=0: return None
        m=60-n
        mu=(avg*n + current*m)/60
        variance=sigma*sigma*m*(m+1)*(2*m+1)/(6*60**2)
    else:
        n = 60 - int(t)
        if known_final is None or len(known_final) != n:
            return None
        mu = (sum(known_final) + int(t) * current)/60
        variance = sigma*sigma*max(t, 1)**3/(3*60**2)
    # Modest noise floor protects against numerical false certainty.
    p = normal_cdf((mu-strike)/max(sqrt(variance), current*0.00002))
    return max(0.005,min(.995,p))

def fee_estimate(price: float, quantity: int, multiplier: float = 1.0):
    p = Decimal(str(price))
    m = Decimal(str(multiplier))
    raw = Decimal("0.07") * m * quantity * p * (1-p)
    return float(raw.quantize(Decimal("0.01"), rounding=ROUND_CEILING))

def asks_from_book(raw: dict):
    """Kalshi binary orderbooks contain bids; opposite-side bid => ask."""
    book = raw.get("orderbook_fp") or raw.get("orderbook") or {}
    result = {}
    for side, opposite in (("yes","no"),("no","yes")):
        dollar_key = opposite+"_dollars"
        levels = book.get(dollar_key, book.get(opposite, [])) or []
        asks = []
        for price, size in levels:
            p, q = finite(price), finite(size)
            if p is None or q is None:
                continue
            if dollar_key not in book:
                p /= 100
            ask = round(1-p,4)
            if 0 < ask < 1 and q >= 1:
                asks.append((ask,int(q)))
        result[side] = sorted(asks)
    return result

def estimate_fill(asks, probability, budget, *, ceiling=.70, min_edge=.05, multiplier=1.):
    """Conservative whole-contract partial fill at displayed book depth.
    Stop at first unprofitable/out-of-budget level. Fees rounded per level.
    """
    spent = fees = 0.0
    count = 0
    for ask, depth in sorted(asks):
        if not 0 < ask <= ceiling or probability-ask < min_edge or depth < 1:
            break
        qty = min(int(depth), int(max(0,budget-spent-fees)/ask))
        while qty > 0:
            f = fee_estimate(ask,qty,multiplier)
            if (spent+fees+qty*ask+f <= budget+1e-9 and
                    probability-(spent+fees+qty*ask+f)/(count+qty) >= min_edge):
                break
            qty -= 1
        if qty <= 0:
            break
        count += qty
        spent += ask*qty
        fees += f
    if not count:
        return None
    return {"quantity":count,"price":spent/count,"cost":round(spent,6),
            "fee":round(fees,2),"edge":probability-(spent+fees)/count}

# The exchange publishes a completed candle a moment after the minute turns.
CANDLE_PUBLISH_GRACE = 15

@dataclass(frozen=True)
class Bar:
    minute: int
    open: float
    high: float
    low: float
    close: float
    volume: float

def features(bars: Iterable[Bar], price: float, now: float, tape: list[dict]):
    # Only complete minute candles, exact contiguous history.
    ordered = sorted({b.minute:b for b in bars if b.minute < int(now//60)*60}.values(),key=lambda b:b.minute)
    end = int(now//60)*60-60
    # Just after rollover, keep using the last complete window until the newest
    # candle arrives. Bounded: a candle still missing after the grace is a real gap.
    if ordered and ordered[-1].minute == end-60 and now-(end+60) < CANDLE_PUBLISH_GRACE:
        end -= 60
    contiguous=[]
    for b in reversed(ordered):
        if b.minute != end -60*len(contiguous):
            break
        contiguous.append(b)
    contiguous.reverse()
    h = len(contiguous)
    f={"history": min(180,h), "trend": "neutral", "sigma_min":None,
       "return_1m":None,"return_5m":None,"return_15m":None,"return_60m":None,
       "support":None,"resistance":None,"breakout":"neutral","sweep":"neutral",
       "taker_buy":None,"volume_ratio":None,"tape_count":0,"notional_10s":0,
       "buy_notional":0,"sell_notional":0}
    for n in (1,5,15,60):
        if h >= n and contiguous[-n].close > 0:
            f[f"return_{n}m"]=(price/contiguous[-n].close-1)*100
    if h >= 180:
        closes=[b.close for b in contiguous[-61:]]
        rets=[log(b/a) for a,b in zip(closes,closes[1:]) if a>0 and b>0]
        if len(rets)>=30:
            f["sigma_min"]=max(price*.00005,stdev(rets)*price)
        r5=f["return_5m"]; r15=f["return_15m"]
        if r5 > .015 and r15 > .025: f["trend"]="yes"
        elif r5 < -.015 and r15 < -.025: f["trend"]="no"
        # Range uses 30 completed bars excluding latest 2 (no future data).
        prior=contiguous[-32:-2]
        hi=max(b.high for b in prior); lo=min(b.low for b in prior)
        f["support"]=lo; f["resistance"]=hi
        eps=price*.0001
        a,b=contiguous[-2:]
        # breakout then hold / retest of a range edge (two completed bars).
        if a.close>hi and b.low<=hi+2*eps and b.close>hi and price>hi:
            f["breakout"]="yes"
        elif a.close<lo and b.high>=lo-2*eps and b.close<lo and price<lo:
            f["breakout"]="no"
        # An excursion through prior support/resistance, close back inside, then confirm.
        if a.low<lo-eps and a.close>lo and b.close>a.close and price>lo:
            f["sweep"]="yes"
        elif a.high>hi+eps and a.close<hi and b.close<a.close and price<hi:
            f["sweep"]="no"
    recent=[t for t in tape if now-10 < t["ts"] <= now]
    old=[sum(t["notional"] for t in tape if now-10*(j+1)<t["ts"]<=now-10*j) for j in range(1,7)]
    b=sum(t["notional"] for t in recent if t["side"]=="buy")
    s=sum(t["notional"] for t in recent if t["side"]=="sell")
    f.update(tape_count=len(recent),notional_10s=b+s,buy_notional=b,sell_notional=s)
    if b+s>0: f["taker_buy"]=b/(b+s)
    if len(old)==6 and median(old)>0:
        f["volume_ratio"]=(b+s)/median(old)
    return f

def decide(f, p_yes, asks, remaining, healthy, multiplier=1., ceiling=.70, min_edge=.05):
    """All strategies are independent simulations; no quota or mandatory trade."""
    reports={}
    for strategy in STRATEGIES:
        candidates=[]
        for side,p in (("yes",p_yes),("no",None if p_yes is None else 1-p_yes)):
            ask = asks.get(side,[(None,0)])[0][0] if asks.get(side) else None
            edge=None if ask is None or p is None else p-ask-fee_estimate(ask,10,multiplier)/10
            trend=f["trend"]==side
            breakout=f["breakout"]==side
            sweep=f["sweep"]==side
            pressure=f["taker_buy"] is not None and (f["taker_buy"]>=.60 if side=="yes" else f["taker_buy"]<=.40)
            volume=f["volume_ratio"] is not None and f["volume_ratio"]>=1.2 and f["tape_count"]>=5
            structure=breakout or sweep
            checks={"History":f["history"]>=180,"BTC trend":trend,"Market structure":structure,
                    "Sweep / follow-through":structure,"Taker pressure":pressure,"Volume":volume,
                    "Contract price":ask is not None and ask<=ceiling,"Net edge":edge is not None and edge>=min_edge}
            # Keep the exact original gates, but record each side's distinct failure.
            required={"History":checks["History"],"Contract price":checks["Contract price"],
                      "Net edge":checks["Net edge"],"Feed ready":healthy,
                      "Entry window":65<remaining<870,"Taker pressure":pressure}
            extra={"combined":{"BTC trend":trend,"Market structure":structure,"Volume":volume},
                   "trend":{"BTC trend":trend},"breakout":{"Breakout confirmed":breakout},
                   "sweep":{"Sweep confirmed":sweep},"order_flow":{"Volume":volume}}[strategy]
            required.update(extra)
            failed=[name for name,passed in required.items() if not passed]
            # Diagnostic ONLY: how often a separate lower-edge rule would qualify.
            # It cannot initiate a simulated or real order and is not a return estimate.
            shadow_3pp=all(v for k,v in required.items() if k!="Net edge") and edge is not None and edge>=.03
            candidates.append(dict(side=side,probability=p,ask=ask,edge=edge,checks=checks,
                                   failed_gates=failed,shadow_3pp_eligible=bool(shadow_3pp),eligible=not failed))
        eligible=[c for c in candidates if c["eligible"]]
        best=max(eligible or candidates,key=lambda c:-2 if c["edge"] is None else c["edge"])
        reports[strategy]={**best,"signal":best["side"].upper() if eligible else "WAIT",
                           "sides":{c["side"]:{k:c[k] for k in ("probability","ask","edge","failed_gates","shadow_3pp_eligible","eligible")} for c in candidates}}
    return reports
