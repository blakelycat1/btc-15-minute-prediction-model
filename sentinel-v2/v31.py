"""Sentinel V3.1 CANDIDATE. Prediction-only scoring math; no orders, not wired into app.py.

What changes from V3 (and why), from an offline test on 68,000 Bitstamp 15-minute
windows (train 2025, test 2026) plus V3's own live component scores:
  1. Volatility-only: drop the momentum and order-flow drifts. In the live V3
     scoreboard (72 markets, Dec 23) volatility_only had the best Brier of all
     components; in the offline test a momentum drift never helped.
  2. Fat tails in the last 7 minutes: Student-t with 5 degrees of freedom,
     variance-matched to V3's normal. BTC one-minute moves are fat-tailed; the
     offline test lowered Brier at 6, 3 and 1 minute left. Above 7 minutes the
     sum of many moves is close to normal, so V3's normal is kept there.
Weights are fixed in advance, not fitted to Kalshi outcomes.
"""
from __future__ import annotations
import math
VERSION="3.1.0-candidate"
TAIL_SWITCH_S=420
DF=5
def normal_cdf(x):return .5*(1+math.erf(x/math.sqrt(2)))
def student5_cdf(x):
    """Exact Student-t CDF for 5 degrees of freedom."""
    th=math.atan(x/math.sqrt(5));c=math.cos(th)
    return .5+(th+math.sin(th)*c*(1+2/3*c*c))/math.pi
def tail_cdf(z,remaining):
    if remaining>TAIL_SWITCH_S:return normal_cdf(z)
    return student5_cdf(z*math.sqrt(DF/(DF-2)))   # same variance as the normal
def forecast(current,strike,remaining,sigma,prefix=None):
    """V3's settlement-average geometry with zero drift and V3.1 tails."""
    if not(current and strike and current>0 and strike>0 and 0<remaining<=900 and sigma and sigma>0):return None
    if remaining>=60:
        mu=current;variance=sigma*sigma*(remaining-60+20)
    else:
        if not isinstance(prefix,dict):return None
        n=prefix.get("count");avg=prefix.get("value")
        if type(n) is not int or not 1<=n<60 or not avg or avg<=0:return None
        m=60-n;mu=(avg*n+current*m)/60
        variance=sigma*sigma*m*(m+1)*(2*m+1)/(6*60**2)
    z=(mu-strike)/max(math.sqrt(variance),current*.00002)
    return max(.005,min(.995,tail_cdf(z,remaining)))
def from_v3_detail(d):
    """Recompute V3.1 from one archived V3 forecast row's detail JSON."""
    m=d.get("models") or {};rem=m.get("remaining",d.get("remaining"));cur=m.get("current");sig=m.get("sigma_second")
    prefix=None
    if rem is not None and 0<rem<60:
        n=m.get("prefix_count");exp=m.get("expected_settlement")
        if type(n) is int and 1<=n<60 and exp is not None and cur:
            k=60-n;eff=.3*(m.get("drift") or 0)+.2*(m.get("flow_drift") or 0)
            prefix={"count":n,"value":(exp*60-cur*k-eff*k*(k+1)/2)/n}   # undo V3's drift to recover the prefix average
    return forecast(cur,d.get("strike"),rem,sig,prefix)
