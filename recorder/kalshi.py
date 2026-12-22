"""Read-only Kalshi helpers, copied unchanged from sentinel-v2/feeds.py. No order endpoints."""
from __future__ import annotations
import base64, datetime, re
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

def epoch(s):
    return datetime.datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()
