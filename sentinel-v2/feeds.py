"""Read-only data sources. Every outbound HTTP call is GET."""
from __future__ import annotations
import json, time, urllib.request, urllib.parse, datetime, threading, os, base64, re
from collections import deque
from statistics import median
from engine import Bar, asks_from_book, finite

KALSHI="https://external-api.kalshi.com/trade-api/v2"
COINBASE="https://api.exchange.coinbase.com"
KRAKEN="https://api.kraken.com/0/public"
SERIES="KXBTC15M"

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

def parse_brti_packet(packet,now):
    """Validate the documented upstream tick and separately labeled average metadata."""
    try:
        if packet.get("type")!="cfbenchmarks_value": return None
        msg=packet["msg"]
        if msg["index_id"]!="BRTI": return None
        raw=msg["data"];raw=json.loads(raw) if isinstance(raw,str) else raw
        if raw.get("id")!="BRTI" or raw.get("type")!="value": return None
        stamp=finite(raw["time"]);value=finite(raw["value"])
        if stamp is None or value is None or value<=0 or not 0<=now-stamp/1000<4: return None
        def window(name):
            data=msg.get(name)
            if not isinstance(data,dict): return None
            avg=finite(data.get("value"));count=data.get("window_size");start=finite(data.get("window_start_ts_ms"));end=finite(data.get("window_end_ts_exclusive"))
            if avg is None or avg<=0 or type(count) is not int or not 1<=count<=60 or start is None or end is None or end<start: return None
            return {"value":avg,"count":count,"start_ms":start,"end_ms":end}
        return {"timestamp":stamp/1000,"value":value,"transport":"WS","rolling":window("avg_60s_data"),
                "quarter":window("last_60s_windowed_average_15min")}
    except (KeyError,TypeError,ValueError,AttributeError): return None

def parse_brti_rest(response,now):
    """Official BRTI PER_SECOND history, as observed via Kalshi's permitted passthrough."""
    try:
        data=response["data"]
        if data.get("error") or not isinstance(data.get("payload"),list): return None
        ticks={}
        for item in data["payload"]:
            stamp=finite(item.get("time"));value=finite(item.get("value"))
            if (stamp is None or value is None or value<=0 or stamp%1000!=0 or
                not 0<=now-stamp/1000<=120 or item.get("repeatOfPreviousValue")): continue
            ticks[int(stamp)]=value
        if not ticks: return None
        last=max(ticks)
        if now-last/1000>=4: return None
        def average(keys,start,end):
            values=[ticks[k] for k in keys if k in ticks]
            return {"value":sum(values)/len(values),"count":len(values),"start_ms":start,"end_ms":end} if values else None
        rolling=average(range(last-60000,last,1000),last-60000,last)
        close=((last-1)//900000+1)*900000;start=close-60000
        quarter=average(range(start+1000,last+1000,1000),start,last) if start<last<=close else None
        return {"timestamp":last/1000,"value":ticks[last],"transport":"REST","rolling":rolling,"quarter":quarter}
    except (KeyError,TypeError,ValueError,AttributeError): return None

def epoch(s):
    return datetime.datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()

def iso(ts):
    return datetime.datetime.fromtimestamp(ts,datetime.timezone.utc).isoformat()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def get_json(base,path,params=None,timeout=7,auth=None):
    url=base+path+("?" + urllib.parse.urlencode(params) if params else "")
    headers={"User-Agent":"SentinelV2-PaperResearch/2.1","Accept":"application/json"}
    if auth is not None:
        if base!=KALSHI: raise ValueError("Refusing to send Kalshi signature to another host")
        headers.update(auth)
    req=urllib.request.Request(url,headers=headers,method="GET")
    opener=urllib.request.build_opener(NoRedirect()).open if auth is not None else urllib.request.urlopen
    with opener(req,timeout=timeout) as r:
        return json.load(r)

def parse_market(m, now):
    ticker=m.get("ticker","")
    if not ticker.startswith(SERIES+"-"): return None
    if m.get("status") not in ("active","open"): return None
    if m.get("market_type","binary")!="binary": return None
    try:
        opening=epoch(m["open_time"]); closing=epoch(m["close_time"])
    except (KeyError,TypeError,ValueError): return None
    strike=finite(m.get("floor_strike"))
    # Do not parse a guess from a market title; skip missing official strike.
    if not strike or strike<=0 or not opening<=now<closing: return None
    if not 840<=closing-opening<=960: return None
    return {"ticker":ticker,"strike":strike,"open":opening,"close":closing,
            "rule":m.get("rules_primary",""),"status":m.get("status"),"strike_type":m.get("strike_type")}

class LiveFeeds:
    """Two public spot venues + authenticated BRTI when optional credentials are configured.
    Spot proxy is clearly separate from official settlement.
    """
    def __init__(self,ledger,require_brti=False):
        self.ledger=ledger
        self.lock=threading.RLock()
        self.stop=threading.Event()
        self.bars=ledger.load_bars()
        self.tape=deque(maxlen=60000)
        self.seen={"coinbase":{},"kraken":{}}
        self.last_id=None
        self.kraken_cursor=None
        self.gaps_until={"coinbase":0.,"kraken":0.}
        self.venue={}
        self.errors={}
        self.market=None
        self.book={}
        self.book_time=0
        self.book_rtt=None
        self.index_latest=None
        self.last_market_check=0
        self.index_requested=bool(require_brti or os.getenv("KALSHI_API_KEY_ID") or os.getenv("KALSHI_PRIVATE_KEY_PATH"))
        self.index_configured=bool(os.getenv("KALSHI_API_KEY_ID") and os.getenv("KALSHI_PRIVATE_KEY_PATH"))
        self.fee_multiplier=1.
        self.fee_note="Standard taker estimate (series fee not verified)"
    def set_error(self,k,e):
        with self.lock: self.errors[k]=str(e)[:220] if e else None
    def market_get(self,path,params=None):
        if not self.index_configured:
            if self.index_requested: raise ValueError("Official data credentials not configured")
            return get_json(KALSHI,path,params)
        try:
            with open(os.environ["KALSHI_PRIVATE_KEY_PATH"],"rb") as key:
                headers=index_auth_headers(os.environ["KALSHI_API_KEY_ID"],key.read(),int(time.time()*1000),"/trade-api/v2"+path)
        except Exception as e:
            raise ValueError("Official market-data signing unavailable: "+type(e).__name__) from None
        return get_json(KALSHI,path,params,auth=dict(h.split(": ",1) for h in headers))
    def start(self):
        for name,fn,interval in (("coinbase",self.poll_coinbase,2),("kraken",self.poll_kraken,3),
                                 ("candles",self.poll_bars,30),("kalshi",self.poll_market,10),
                                 ("book",self.poll_book,.8),("fee",self.poll_fee,600)):
            threading.Thread(target=self.loop,args=(name,fn,interval),daemon=True).start()
        if self.index_configured:
            threading.Thread(target=self.index_loop,daemon=True).start()
            threading.Thread(target=self.index_rest_loop,daemon=True).start()
        elif self.index_requested:
            self.set_error("index","Official BRTI unavailable: configure key ID and secret file path")
    def loop(self,name,fn,interval):
        backoff=interval
        while not self.stop.is_set():
            start=time.monotonic()
            try:
                fn()
                self.set_error(name,None);backoff=interval
            except Exception as e:
                self.set_error(name,e)
                if name in self.gaps_until:
                    with self.lock: self.gaps_until[name]=time.time()+75
                backoff=min(30,max(interval,backoff*2))
            self.stop.wait(max(.05,backoff-(time.monotonic()-start)))
    def ingest(self,name,trades,received,gap=False):
        with self.lock:
            if gap:
                self.gaps_until[name]=received+75
                # Exclude prior incomplete tape coverage.
                self.tape=deque((t for t in self.tape if t["venue"]!=name),maxlen=60000)
            for t in sorted(trades,key=lambda t:t["ts"]):
                if t["ts"]>received+2 or t["ts"]<received-180: continue
                if t["id"] in self.seen[name]: continue
                self.seen[name][t["id"]]=t["ts"]
                self.tape.append(t)
                if name not in self.venue or t["ts"]>=self.venue[name]["ts"]:
                    self.venue[name]={"price":t["price"],"ts":t["ts"],"received":received}
            self.seen[name]={i:ts for i,ts in self.seen[name].items() if ts>received-300}
            self.tape=deque((t for t in self.tape if t["ts"]>received-90),maxlen=60000)
    def poll_coinbase(self):
        data=get_json(COINBASE,"/products/BTC-USD/trades",{"limit":1000})
        if not isinstance(data,list) or not data: raise ValueError("No Coinbase trades")
        now=time.time(); ts=[]
        ids={int(x["trade_id"]) for x in data}
        newest=max(ids)
        # If preceding trade not found in the latest response, the tape may have missed fills.
        gap=self.last_id is not None and self.last_id not in ids and newest>self.last_id
        if self.last_id is None: gap=True
        for x in data:
            p=float(x["price"]); q=float(x["size"])
            if p<=0 or q<=0 or x["side"] not in ("buy","sell"): continue
            # Coinbase side refers to maker; invert to aggressive/taker.
            ts.append(dict(id=str(x["trade_id"]),ts=epoch(x["time"]),price=p,notional=p*q,
                           side="buy" if x["side"]=="sell" else "sell",venue="coinbase"))
        self.ingest("coinbase",ts,now,gap)
        self.last_id=newest
    def poll_kraken(self):
        params={"pair":"XBTUSD","count":1000}
        if self.kraken_cursor: params["since"]=self.kraken_cursor
        data=get_json(KRAKEN,"/Trades",params)
        if data.get("error"): raise ValueError("Kraken: "+str(data["error"]))
        obj=data["result"]
        trades=next((v for k,v in obj.items() if k!="last"),[])
        now=time.time(); ts=[]
        for x in trades:
            p=float(x[0]); q=float(x[1]); stamp=float(x[2])
            if p<=0 or q<=0 or x[3] not in ("b","s"): continue
            ident=str(x[6]) if len(x)>6 else "|".join(map(str,x))
            ts.append(dict(id=ident,ts=stamp,price=p,notional=p*q,
                           side="buy" if x[3]=="b" else "sell",venue="kraken"))
        gap=self.kraken_cursor is None or len(trades)>=1000
        self.ingest("kraken",ts,now,gap)
        self.kraken_cursor=obj.get("last")
    def poll_bars(self):
        end=int(time.time()//60)*60
        data=get_json(COINBASE,"/products/BTC-USD/candles",
                      {"granularity":60,"start":iso(end-240*60),"end":iso(end)})
        bars=[]
        for t,l,h,o,c,v in data:
            if int(t)<end and min(l,h,o,c)>0: bars.append(Bar(int(t),float(o),float(h),float(l),float(c),float(v)))
        if not bars: raise ValueError("No completed Coinbase candles")
        self.ledger.store_bars(bars)
        with self.lock: self.bars=self.ledger.load_bars()
    def poll_market(self):
        now=time.time()
        data=self.market_get("/markets",{"series_ticker":SERIES,"status":"open","limit":100})
        markets=[p for m in data.get("markets",[]) if (p:=parse_market(m,now))]
        market=min(markets,key=lambda m:m["close"]) if markets else None
        with self.lock:
            if (market or {}).get("ticker")!=(self.market or {}).get("ticker"):
                self.book={};self.book_time=0
            self.market=market
            self.last_market_check=time.time()
    def poll_book(self):
        with self.lock: market=self.market.copy() if self.market else None
        if not market: return
        started=time.time()
        raw=self.market_get("/markets/"+urllib.parse.quote(market["ticker"],safe="")+"/orderbook",{"depth":10})
        finished=time.time()
        book=asks_from_book(raw)
        with self.lock:
            if self.market and self.market["ticker"]==market["ticker"]:
                self.book=book;self.book_time=finished;self.book_rtt=finished-started
    def poll_fee(self):
        data=self.market_get("/series/"+SERIES)
        series=data.get("series",{})
        f=finite(series.get("fee_multiplier"))
        if f is not None and f>0:
            with self.lock:
                self.fee_multiplier=f; self.fee_note="Series multiplier; taker fees estimated"
    def get_outcome(self,ticker):
        m=self.market_get("/markets/"+urllib.parse.quote(ticker,safe="")).get("market",{})
        return m.get("result") if m.get("status") in ("finalized","settled") and m.get("result") in ("yes","no") else None
    def index_loop(self):
        """Optional read-only authenticated WebSocket. Never subscribes to order channels."""
        while not self.stop.is_set():
            try:
                import websocket
                with open(os.environ["KALSHI_PRIVATE_KEY_PATH"],"rb") as f:
                    pem=f.read()
                stamp=int(time.time()*1000)
                path="/trade-api/ws/v2"
                headers=index_auth_headers(os.environ["KALSHI_API_KEY_ID"],pem,stamp)
                del pem
                ws=websocket.create_connection("wss://external-api-ws.kalshi.com"+path,header=headers,timeout=15)
                try:
                    ws.send(json.dumps({"id":1,"cmd":"subscribe","params":{"channels":["cfbenchmarks_value"],"index_ids":["BRTI"]}}))
                    while not self.stop.is_set():
                        packet=json.loads(ws.recv())
                        if packet.get("type")=="error": raise ValueError("Index subscription rejected")
                        tick=parse_brti_packet(packet,time.time())
                        if tick is None: continue
                        with self.lock:
                            if self.index_latest and tick["timestamp"]<=self.index_latest["timestamp"]: continue
                            self.index_latest=tick
                            self.errors["index_ws"]=None
                finally: ws.close()
            except Exception as e:
                # Do not expose configuration paths or credentials to HTTP clients.
                with self.lock:
                    if self.index_latest and self.index_latest.get("transport")=="WS": self.index_latest=None
                status=getattr(e,"status_code",None)
                self.set_error("index_ws","Official WS unavailable: "+type(e).__name__+(f" HTTP {status}" if isinstance(status,int) else ""))
                if status in (401,403): return # explicit auth denial; no retries on this transport
                self.stop.wait(30)
    def index_rest_loop(self):
        # Separately documented official read API; use only if WS is not producing fresh values.
        # Never substitute spot or fabricated ticks. No redirects or non-read paths are signed.
        self.stop.wait(8)
        delay=2.
        while not self.stop.is_set():
            with self.lock:
                fresh_ws=self.index_latest and self.index_latest.get("transport")=="WS" and 0<=time.time()-self.index_latest["timestamp"]<4
            if fresh_ws:
                self.stop.wait(2);continue
            try:
                result=self.market_get("/cfbenchmarks/values",{"id":"BRTI","maxResolution":"PER_SECOND"})
                tick=parse_brti_rest(result,time.time())
                if tick is None: raise ValueError("Official REST values stale or incomplete")
                with self.lock:
                    if not self.index_latest or tick["timestamp"]>self.index_latest["timestamp"]:
                        self.index_latest=tick
                    self.errors["index_rest"]=None
                delay=2.
            except Exception as e:
                status=getattr(e,"code",None)
                self.set_error("index_rest","Official REST unavailable: "+type(e).__name__+(f" HTTP {status}" if isinstance(status,int) else ""))
                if status in (401,403): return # explicit entitlement/auth denial
                delay=min(60,max(8,delay*2))
            self.stop.wait(delay)
    def snapshot(self):
        now=time.time()
        with self.lock:
            venue={k:dict(v,age=round(now-v["ts"],2)) for k,v in self.venue.items()}
            fresh={k:v for k,v in venue.items() if 0<=v["age"]<=12}
            spot=fresh.get("coinbase",{}).get("price")
            recent=self.index_latest if self.index_latest and 0<=now-self.index_latest["timestamp"]<4 else None
            index=recent["value"] if recent else None
            source="CF BRTI ("+recent["transport"]+")" if index else "CF BRTI unavailable" if self.index_requested else "Coinbase spot proxy"
            model_price=index if self.index_requested else spot
            # Need both fresh, post-gap tapes; no stale/truncated feed signal.
            tape_ok=len(fresh)==2 and all(now>self.gaps_until[k] for k in ("coinbase","kraken"))
            if len(fresh)==2 and spot:
                tape_ok=tape_ok and abs(fresh["kraken"]["price"]/spot-1)<.002
            data_ok=(tape_ok and spot is not None and model_price is not None and not any(self.errors.get(k) for k in ("coinbase","kraken","candles","kalshi","book"))
                     and now-self.last_market_check<25 and now-self.book_time<3 and (self.book_rtt or 0)<2)
            if self.index_requested and not index: data_ok=False
            market=self.market.copy() if self.market else None
            final=None
            if market and recent and 0<market["close"]-now<60:
                q=recent["quarter"]
                # Kalshi's window excludes the start boundary and includes the close tick.
                start=market["close"]-60
                if q and abs(q["start_ms"]/1000-start)<.001 and q["count"]==int(recent["timestamp"])-int(start):
                    final=q
            return {"now":now,"market":market,"book":{k:list(v) for k,v in self.book.items()},
                    "book_time":self.book_time,"book_rtt":self.book_rtt,"model_price":model_price,"spot":spot,
                    "source":source,"healthy":data_ok,"bars":list(self.bars),"tape":list(self.tape),
                    "venue":venue,"errors":dict(self.errors),"index":index,"index_age":now-recent["timestamp"] if recent else None,
                    "index_rolling":recent["rolling"] if recent else None,"known_final":None,"known_window":final,
                    "fee_multiplier":self.fee_multiplier,"fee_note":self.fee_note,
                    "tape_ok":tape_ok}
