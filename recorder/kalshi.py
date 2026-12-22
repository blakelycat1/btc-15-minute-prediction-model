"""Read-only Kalshi helpers, copied unchanged from sentinel-v2/feeds.py. No order endpoints."""
from __future__ import annotations
import base64, datetime, re
from decimal import Decimal, InvalidOperation
from math import isfinite

def finite(x):
    try:
        f = float(x)
        return f if isfinite(f) else None
    except (ValueError, TypeError):
        return None

def index_auth_headers(key_id, pem, stamp, path="/trade-api/ws/v2"):
    """Sign only the read-only index handshake or BTC15M public market-data GET."""
    if path!="/trade-api/ws/v2" and not re.fullmatch(r"/trade-api/v2/(?:markets(?:/KXBTC15M-[A-Z0-9-]+(?:/orderbook)?)?|series/KXBTC15M|cfbenchmarks/values)",path):
        raise ValueError("Refusing to sign non-market-data path")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519, rsa, padding
    key=serialization.load_pem_private_key(pem,password=None)
    message=(str(stamp)+"GET"+path).encode()
    if isinstance(key,ed25519.Ed25519PrivateKey): sig=key.sign(message)
    elif isinstance(key,rsa.RSAPrivateKey):
        sig=key.sign(message,padding.PSS(mgf=padding.MGF1(hashes.SHA256()),salt_length=padding.PSS.DIGEST_LENGTH),hashes.SHA256())
    else: raise ValueError("Unsupported Kalshi signing key")
    return ["KALSHI-ACCESS-KEY: "+key_id,"KALSHI-ACCESS-TIMESTAMP: "+str(stamp),
            "KALSHI-ACCESS-SIGNATURE: "+base64.b64encode(sig).decode()]

class StreamBook:
    """Single-market, sequence-checked public order book, never order execution.
    Discard the whole book on a gap or malformed update; reconnect for a snapshot.
    """
    def __init__(self,ticker):
        self.ticker=ticker; self.sid=None; self.seq=None; self.levels=None
    @staticmethod
    def number(v):
        try:
            d=Decimal(str(v))
            if not d.is_finite(): raise ValueError("Non-finite price or size")
            return d
        except (InvalidOperation,TypeError): raise ValueError("Invalid price or size") from None
    def apply(self,packet,received):
        kind=packet.get("type")
        if kind=="error": raise ValueError("Orderbook subscription rejected")
        if kind not in ("orderbook_snapshot","orderbook_delta"): return None
        m=packet["msg"]; seq=packet.get("seq"); sid=packet.get("sid")
        if m.get("market_ticker")!=self.ticker or type(seq) is not int or type(sid) is not int:
            raise ValueError("Unexpected book market or sequence")
        if self.seq is not None and (sid!=self.sid or seq!=self.seq+1):
            raise ValueError("Orderbook sequence gap")
        # Require documented exchange send time for live post-signal verification.
        sent=finite(packet.get("sending_ts_ms"))
        if sent is None: raise ValueError("Missing book exchange timestamp")
        observed=sent/1000
        if kind=="orderbook_delta":
            changed=finite(m.get("ts_ms"))
            if changed is None: raise ValueError("Missing delta exchange timestamp")
            observed=min(observed,changed/1000)
        if not 0<=received-observed<2: raise ValueError("Stale or future book update")
        if kind=="orderbook_snapshot":
            new={}
            for side in ("yes","no"):
                levels=m.get(side+"_dollars_fp",[])
                if not isinstance(levels,list): raise ValueError("Invalid book levels")
                new[side]={}
                for pair in levels:
                    price,qty=map(self.number,pair)
                    if not 0<price<1 or qty<0: raise ValueError("Invalid book level")
                    if qty>0: new[side][price]=qty
            self.levels=new
        else:
            if self.levels is None: raise ValueError("Delta before book snapshot")
            side=m.get("side")
            if side not in ("yes","no"): raise ValueError("Invalid book side")
            price=self.number(m["price_dollars"]);delta=self.number(m["delta_fp"])
            if not 0<price<1: raise ValueError("Invalid delta price")
            qty=self.levels[side].get(price,Decimal(0))+delta
            if qty<0: raise ValueError("Negative book size")
            if qty: self.levels[side][price]=qty
            else: self.levels[side].pop(price,None)
        self.sid=sid; self.seq=seq
        # Translate opposite bids into asks, conservatively round DOWN whole contracts.
        book={side:sorted((float(1-p),int(q)) for p,q in self.levels[opp].items() if q>=1)[:10]
              for side,opp in (("yes","no"),("no","yes"))}
        # Multiple messages can describe one exchange action; crossed intermediate
        # states are never eligible. Keep sequence intact and wait for next update.
        if book["yes"] and book["no"] and book["yes"][0][0]+book["no"][0][0]<1-1e-9:
            return {"book":{},"received":received,"observed_after":observed,"delay":received-observed}
        return {"book":book,"received":received,"observed_after":observed,"delay":received-observed}

def epoch(s):
    return datetime.datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()
