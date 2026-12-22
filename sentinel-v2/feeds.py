"""Read-only data sources. Every outbound HTTP call is GET."""
from __future__ import annotations
import json, time, urllib.request, urllib.parse, datetime, threading, os, base64
from collections import deque
from statistics import median
from engine import Bar, asks_from_book, finite

KALSHI="https://external-api.kalshi.com/trade-api/v2"
COINBASE="https://api.exchange.coinbase.com"
KRAKEN="https://api.kraken.com/0/public"
SERIES="KXBTC15M"

def epoch(s):
    return datetime.datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()

def iso(ts):
    return datetime.datetime.fromtimestamp(ts,datetime.timezone.utc).isoformat()

def get_json(base,path,params=None,timeout=7):
    url=base+path+("?" + urllib.parse.urlencode(params) if params else "")
    req=urllib.request.Request(url,headers={"User-Agent":"SentinelV2-PaperResearch/2.0","Accept":"application/json"},method="GET")
    with urllib.request.urlopen(req,timeout=timeout) as r:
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
    def __init__(self,ledger):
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
        self.index_ticks={}
        self.last_market_check=0
        self.index_requested=bool(os.getenv("KALSHI_API_KEY_ID") and os.getenv("KALSHI_PRIVATE_KEY_PATH"))
        self.fee_multiplier=1.
        self.fee_note="Standard taker estimate (series fee not verified)"
    def set_error(self,k,e):
        with self.lock: self.errors[k]=str(e)[:220] if e else None
    def start(self):
        for name,fn,interval in (("coinbase",self.poll_coinbase,2),("kraken",self.poll_kraken,3),
                                 ("candles",self.poll_bars,30),("kalshi",self.poll_market,10),
                                 ("book",self.poll_book,.8),("fee",self.poll_fee,600)):
            threading.Thread(target=self.loop,args=(name,fn,interval),daemon=True).start()
        if self.index_requested:
            threading.Thread(target=self.index_loop,daemon=True).start()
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
        data=get_json(KALSHI,"/markets",{"series_ticker":SERIES,"status":"open","limit":100})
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
        raw=get_json(KALSHI,"/markets/"+urllib.parse.quote(market["ticker"],safe="")+"/orderbook",{"depth":10})
        finished=time.time()
        book=asks_from_book(raw)
        with self.lock:
            if self.market and self.market["ticker"]==market["ticker"]:
                self.book=book;self.book_time=finished;self.book_rtt=finished-started
    def poll_fee(self):
        data=get_json(KALSHI,"/series/"+SERIES)
        series=data.get("series",{})
        f=finite(series.get("fee_multiplier"))
        if f is not None and f>0:
            with self.lock:
                self.fee_multiplier=f; self.fee_note="Series multiplier; taker fees estimated"
    def get_outcome(self,ticker):
        m=get_json(KALSHI,"/markets/"+urllib.parse.quote(ticker,safe="")).get("market",{})
        return m.get("result") if m.get("status") in ("finalized","settled") and m.get("result") in ("yes","no") else None
    def index_loop(self):
        """Optional read-only authenticated WebSocket. Never subscribes to order channels."""
        while not self.stop.is_set():
            try:
                import websocket
                from cryptography.hazmat.primitives import hashes, serialization
                from cryptography.hazmat.primitives.asymmetric import padding
                with open(os.environ["KALSHI_PRIVATE_KEY_PATH"],"rb") as f:
                    key=serialization.load_pem_private_key(f.read(),password=None)
                stamp=str(int(time.time()*1000))
                path="/trade-api/ws/v2"
                sig=base64.b64encode(key.sign((stamp+"GET"+path).encode(),
                    padding.PSS(mgf=padding.MGF1(hashes.SHA256()),salt_length=padding.PSS.DIGEST_LENGTH),hashes.SHA256())).decode()
                headers=["KALSHI-ACCESS-KEY: "+os.environ["KALSHI_API_KEY_ID"],
                         "KALSHI-ACCESS-TIMESTAMP: "+stamp,"KALSHI-ACCESS-SIGNATURE: "+sig]
                ws=websocket.create_connection("wss://external-api-ws.kalshi.com"+path,header=headers,timeout=15)
                try:
                    ws.send(json.dumps({"id":1,"cmd":"subscribe","params":{"channels":["cfbenchmarks_value"],"index_ids":["BRTI"]}}))
                    while not self.stop.is_set():
                        packet=json.loads(ws.recv())
                        if packet.get("type")=="error": raise ValueError("Index subscription rejected")
                        if packet.get("type")!="cfbenchmarks_value": continue
                        msg=packet["msg"]
                        if msg.get("index_id")!="BRTI": continue
                        raw=msg["data"]; raw=json.loads(raw) if isinstance(raw,str) else raw
                        ts=float(raw["time"])/1000; value=float(raw["value"])
                        if value<=0 or abs(time.time()-ts)>15: continue
                        with self.lock:
                            now=time.time(); self.index_ticks[int(ts)]=value
                            self.index_ticks={k:v for k,v in self.index_ticks.items() if k>now-180}
                            self.errors["index"]=None
                finally: ws.close()
            except Exception as e:
                # Do not expose configuration paths or credentials to HTTP clients.
                self.set_error("index","Official index unavailable: "+type(e).__name__)
                self.stop.wait(10)
    def snapshot(self):
        now=time.time()
        with self.lock:
            venue={k:dict(v,age=round(now-v["ts"],2)) for k,v in self.venue.items()}
            fresh={k:v for k,v in venue.items() if 0<=v["age"]<=12}
            spot=fresh.get("coinbase",{}).get("price")
            idx_ts=max(self.index_ticks,default=0)
            index=self.index_ticks.get(idx_ts) if now-idx_ts<4 else None
            source="CF BRTI" if index else "Coinbase spot proxy"
            model_price=index if index else spot
            # Need both fresh, post-gap tapes; no stale/truncated feed signal.
            tape_ok=len(fresh)==2 and all(now>self.gaps_until[k] for k in ("coinbase","kraken"))
            if len(fresh)==2 and spot:
                tape_ok=tape_ok and abs(fresh["kraken"]["price"]/spot-1)<.002
            data_ok=(tape_ok and spot is not None and model_price is not None and not any(self.errors.get(k) for k in ("coinbase","kraken","candles","kalshi","book"))
                     and now-self.last_market_check<25 and now-self.book_time<3 and (self.book_rtt or 0)<2)
            if self.index_requested and not index: data_ok=False
            market=self.market.copy() if self.market else None
            final=None
            if market and index and market["close"]-now<60:
                a=int(market["close"])-60;b=int(now)
                final=[self.index_ticks[t] for t in range(a,b) if t in self.index_ticks]
            return {"now":now,"market":market,"book":{k:list(v) for k,v in self.book.items()},
                    "book_time":self.book_time,"book_rtt":self.book_rtt,"model_price":model_price,"spot":spot,
                    "source":source,"healthy":data_ok,"bars":list(self.bars),"tape":list(self.tape),
                    "venue":venue,"errors":dict(self.errors),"index":index,"known_final":final,
                    "fee_multiplier":self.fee_multiplier,"fee_note":self.fee_note,
                    "tape_ok":tape_ok}
