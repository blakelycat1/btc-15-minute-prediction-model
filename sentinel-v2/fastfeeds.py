"""V3 public trade feeds and read-only authenticated fast BRTI. No order actions."""
from __future__ import annotations
import json, os, time, threading
from collections import deque
from statistics import median
from feeds import index_auth_headers, epoch, finite

CONFIG={
 "coinbase":("wss://ws-feed.exchange.coinbase.com",{"type":"subscribe","product_ids":["BTC-USD"],"channels":["matches","heartbeat"]}),
 "kraken":("wss://ws.kraken.com/v2",{"method":"subscribe","params":{"channel":"trade","symbol":["BTC/USD"],"snapshot":False}}),
 "brti5":("wss://external-api-ws.kalshi.com/trade-api/ws/v2",{"id":1,"cmd":"subscribe","params":{"channels":["cfbenchmarks_value_5hz"],"index_ids":["BRTI"]}}),
}

def parse_fast_index(packet,now):
    if packet.get("type")!="cfbenchmarks_value_5hz": return None
    try:
        m=packet["msg"]
        raw=json.loads(m["data"]) if isinstance(m.get("data"),str) else m["data"]
        ts=finite(m["source_ts_ms"]); price=finite(m["value_usd"])
        if (m["index_id"]!="BRTI" or raw["id"]!="BRTI" or raw["type"]!="value" or
            ts is None or price is None or price<=0 or finite(raw["time"])!=ts or
            finite(raw["value"]) is None or abs(float(raw["value"])-price)>1e-6 or not 0<=now-ts/1000<2): return None
        return (ts/1000,price)
    except (TypeError,ValueError,KeyError,AttributeError): return None

def parse_trade_packet(name,p):
    if name=="coinbase":
        if p.get("type")!="match" or p.get("product_id")!="BTC-USD": return []
        data=[p]
    elif name=="kraken":
        if p.get("channel")!="trade" or p.get("type")!="update": return []
        data=p.get("data",[])
    else: return []
    out=[]
    for m in data:
        if name=="kraken" and m.get("symbol")!="BTC/USD": continue
        raw_side=m.get("side")
        if raw_side not in ("buy","sell"): raise ValueError("Invalid trade side")
        price=finite(m["price"]);qty=finite(m["size"] if name=="coinbase" else m["qty"])
        ts=epoch(m["time"] if name=="coinbase" else m["timestamp"])
        ident=int(m["trade_id"])
        if price is None or qty is None or min(price,qty)<=0: raise ValueError("Invalid trade size")
        side=("sell" if raw_side=="buy" else "buy") if name=="coinbase" else raw_side
        out.append((ident,ts,price,price*qty,side))
    return sorted(out)

class FastFeeds:
    def __init__(self,wake):
        self.wake=wake;self.stop=threading.Event();self.lock=threading.RLock()
        self.tape={name:deque(maxlen=30000) for name in ("coinbase","kraken")}
        self.index_ticks=deque(maxlen=5000);self.last_id={};self.last_price={}
        self.ready_after={name:float("inf") for name in self.tape}
        self.errors={};self.coinbase_heartbeat_ahead=0;self.connections={name:False for name in CONFIG}
    def start(self):
        for name in CONFIG: threading.Thread(target=self.run_stream,args=(name,),daemon=True).start()
    def reset(self,name):
        with self.lock:
            self.connections[name]=False
            if name=="coinbase":self.coinbase_heartbeat_ahead=0
            if name in self.tape:
                self.tape[name].clear();self.last_id.pop(name,None);self.last_price.pop(name,None)
                self.ready_after[name]=float("inf")
            else: self.index_ticks.clear()
        self.wake.set()
    def ingest(self,name,packet,now):
        if name=="brti5":
            if packet.get("type")=="error": raise ValueError("5Hz subscription rejected")
            tick=parse_fast_index(packet,now)
            if tick:
                with self.lock:
                    if not self.index_ticks or tick[0]>self.index_ticks[-1][0]:
                        self.index_ticks.append(tick);self.connections[name]=True;self.errors[name]=None
                self.wake.set()
            return
        if (name=="coinbase" and packet.get("type")=="error") or (name=="kraken" and packet.get("success") is False):
            raise ValueError("Trade subscription rejected")
        if name=="coinbase" and packet.get("type")=="heartbeat" and packet.get("product_id")=="BTC-USD":
            with self.lock:
                last=self.last_id.get(name)
                ahead=last is not None and int(packet.get("last_trade_id",last))>last
                self.coinbase_heartbeat_ahead=self.coinbase_heartbeat_ahead+1 if ahead else 0
                if self.coinbase_heartbeat_ahead>=2:
                    self.tape[name].clear();self.last_id.pop(name,None);self.ready_after[name]=float("inf")
            return
        trades=parse_trade_packet(name,packet)
        if not trades:return
        with self.lock:
            last=self.last_id.get(name)
            for ident,ts,price,size,side in trades:
                if last is not None and ident<=last:continue
                # Coinbase/Kraken trade IDs are monotonic per product. Treat an
                # apparent missed ID conservatively, never join partial tape.
                if last is None or ident!=last+1:
                    self.tape[name].clear();self.ready_after[name]=now+75
                last=ident;self.last_id[name]=ident
                if not 0<=now-ts<15:
                    self.tape[name].clear();self.ready_after[name]=now+75;continue
                if len(self.tape[name])==self.tape[name].maxlen and now-self.tape[name][0][0]<70:
                    self.tape[name].clear();self.ready_after[name]=now+75
                self.tape[name].append((ts,size,side))
                self.last_price[name]=(ts,price)
            self.connections[name]=True;self.errors[name]=None
            while self.tape[name] and now-self.tape[name][0][0]>85:self.tape[name].popleft()
        self.wake.set()
    def run_stream(self,name):
        import websocket
        delay=1.
        while not self.stop.is_set():
            self.reset(name)
            try:
                url,request=CONFIG[name];headers=[]
                if name=="brti5":
                    with open(os.environ["KALSHI_PRIVATE_KEY_PATH"],"rb") as f:
                        headers=index_auth_headers(os.environ["KALSHI_API_KEY_ID"],f.read(),int(time.time()*1000))
                ws=websocket.create_connection(url,header=headers,timeout=10)
                try:
                    ws.send(json.dumps(request));ws.settimeout(3)
                    last_packet=time.monotonic()
                    while not self.stop.is_set():
                        try:packet=json.loads(ws.recv())
                        except websocket.WebSocketTimeoutException:
                            if time.monotonic()-last_packet>15:raise ValueError("Stream timed out")
                            continue
                        last_packet=time.monotonic()
                        self.ingest(name,packet,time.time())
                        delay=1.
                finally:ws.close()
            except Exception as e:
                status=getattr(e,"status_code",None)
                # No raw upstream payment/account fields, header, or credential logging.
                with self.lock:self.errors[name]=type(e).__name__+(f" HTTP {status}" if isinstance(status,int) else "")
                if status in (401,403):
                    self.reset(name);return
                delay=min(30.,max(2.,delay*2))
            finally:self.reset(name)
            self.stop.wait(delay)
    def snapshot(self,now):
        # aggregate the last 70 seconds into seven disjoint 10-second buckets in
        # one pass (no full-tape copy). Wait after any sequence gap or reconnect.
        with self.lock:
            venues={k:{"connected":self.connections[k],
                       "age":now-self.last_price[k][0] if k in self.last_price else None,
                       "price":self.last_price[k][1] if k in self.last_price else None,
                       "warming":now<self.ready_after[k]} for k in self.tape}
            ok=all(v["connected"] and not v["warming"] and v["age"] is not None and 0<=v["age"]<12 for v in venues.values())
            bins=[0.]*7;buy=sell=0.;count=0
            for trades in self.tape.values():
                for stamp,notional,side in reversed(trades):
                    age=now-stamp
                    if age>=70:break
                    if age<0:continue
                    bucket=int(age//10);bins[bucket]+=notional
                    if bucket==0:
                        count+=1
                        if side=="buy":buy+=notional
                        else:sell+=notional
            fast=self.index_ticks[-1] if self.index_ticks and 0<=now-self.index_ticks[-1][0]<1.5 else None
            prices=list(self.index_ticks)[-200:] if fast else []
            ratio=bins[0]/median(bins[1:]) if median(bins[1:])>0 else None
            return {"venues":venues,"tape_healthy":bool(ok),"buy_share":buy/(buy+sell) if buy+sell else None,
                    "volume_ratio":ratio,"trade_count":count,"fast_index":fast,"fast_ticks":prices,
                    "fast_connected":self.connections["brti5"],"errors":dict(self.errors)}
