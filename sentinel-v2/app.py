#!/usr/bin/env python3
"""Sentinel V2 — paper-only HTTP dashboard and forward research service."""
from __future__ import annotations
import argparse, json, os, time, threading, logging, zipfile, io, base64, hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from engine import features, settlement_probability, decide, estimate_fill, LABELS, STRATEGIES, VERSION, fee_estimate
from ledger import Ledger
from feeds import LiveFeeds
from demo import DemoFeeds

BASE=Path(__file__).resolve().parent
POLL=.2
PROBES=(250,500,1000,3000,5000)
HEARTBEAT_SECONDS=30

def telemetry_snapshot(state,session_start):
    """Compact, mode-tagged, read-only evidence for remote forward-test reports."""
    market=state.get("market") or {}
    now=state.get("now") or 0
    accounts=state.get("accounts",{})
    fields=("closed","wins","open","pnl","locked")
    trade_fields=("id","strategy","ticker","side","created","close_ts","settled","result","pnl","cost","fee","quantity","source")
    changes=[{k:t.get(k) for k in trade_fields} for t in state.get("trades",[])
             if max(t.get("created") or 0,t.get("settled") or 0)>=now-120]
    return {"mode":state.get("mode"),"prediction_only":True,"session_start":session_start,"now":now,
            "status":state.get("status"),"healthy":bool(state.get("healthy")),
            "source":state.get("source"),"official_index":state.get("index") is not None,
            "brti":state.get("index"),"index_age":state.get("index_age"),"index_rolling":state.get("index_rolling"),
            "ticker":market.get("ticker"),"strike":market.get("strike"),"spot":state.get("price"),
            "history":state.get("features",{}).get("history"),"book_age":state.get("book_age"),
            "version":state.get("version"),"book_transport":state.get("book_transport"),
            "decision_counts":state.get("decision_counts",{}),
            "venue_ages":{k:v.get("age") for k,v in state.get("venue",{}).items()},
            "feed_errors":{k:str(v)[:150] for k,v in state.get("errors",{}).items() if v},
            "research_error":bool(state.get("error")),
            "accounts":{k:{f:v.get(f) for f in fields} for k,v in accounts.items()},
            "recent_trade_changes":changes}

class Research:
    def __init__(self,feed,ledger,mode,risk=10):
        self.feed=feed;self.ledger=ledger; self.mode=mode; self.risk=risk
        self.prediction_only=True
        self.lock=threading.RLock(); self.state={"mode":mode,"status":"STARTING","version":VERSION}
        self.pending={}; self.last_events={}; self.last_settle=0
        self.cooldown={};self.stop=threading.Event();self.last_snapshot_key=None; self.sampled_ready=set(); self.decision_counts={k:{"signals":0,"fills":0,"rejections":{},"shadow_3pp_minutes":0} for k in STRATEGIES}
        self.session_start=time.time();self.last_heartbeat=0.
    def start(self):
        self.feed.start()
        threading.Thread(target=self.run,daemon=True).start()
        threading.Thread(target=self.settlement_loop,daemon=True).start()
    def run(self):
        while not self.stop.is_set():
            try: self.tick()
            except Exception as e:
                logging.exception("Research loop")
                with self.lock:
                    self.state={**self.state,"status":"DATA ERROR","error":type(e).__name__+": "+str(e)[:150],
                                "healthy":False,"reports":{},"updated_wall":time.time()}
            if time.monotonic()-self.last_heartbeat>=HEARTBEAT_SECONDS:
                self.last_heartbeat=time.monotonic()
                try:
                    logging.info("SENTINEL_V2_HEARTBEAT %s",json.dumps(
                        telemetry_snapshot(self.get(),self.session_start),separators=(",",":"),allow_nan=False))
                except Exception:
                    logging.exception("Heartbeat unavailable")
            self.stop.wait(POLL)
    def settlement_loop(self):
        while not self.stop.is_set():
            try:
                with self.lock: now=self.state.get("now",0)
                if now:
                    for record in self.ledger.unresolved(self.mode,now):
                        result=self.feed.get_outcome(record["ticker"])
                        if result:
                            self.ledger.settle(self.mode,record["ticker"],result,now)
                            self.ledger.audit(self.mode,now,record["ticker"],"all","SETTLED",{"result":result})
            except Exception as e: logging.warning("Settlement pending: %s",type(e).__name__)
            self.stop.wait(2 if self.mode=="demo" else 15)
    def tick(self):
        s=self.feed.snapshot(); now=s["now"]; market=s["market"]; price=s["spot"]
        model_price=s["model_price"]; healthy=bool(s["healthy"] and market and price and model_price)
        remaining=market["close"]-now if market else 0
        ticker=market["ticker"] if market else None
        f=features(s["bars"],price,now,s["tape"]) if price else features([],1,now,[])
        p=None
        if market and f["sigma_min"] and model_price:
            p=settlement_probability(model_price,market["strike"],remaining,f["sigma_min"],s["known_final"],known_window=s.get("known_window"))
        reports=decide(f,p,s["book"],remaining,healthy,s["fee_multiplier"])
        budget_by={strategy:self.ledger.account(self.mode,strategy) for strategy in STRATEGIES}
        # Preserve one unavailable sample AND one recovered/ready sample per minute.
        # A minute boundary alone must not lock all research observations to missing history.
        snapshot_key=(ticker,int(now//60))
        if snapshot_key!=self.last_snapshot_key:
            self.last_snapshot_key=snapshot_key; self.sampled_ready=set()
        ready=bool(healthy and f["history"]>=180 and p is not None)
        if ticker and ready not in self.sampled_ready:
            self.ledger.audit(self.mode,now,ticker,"all","OBSERVATION" if ready else "OBSERVATION_UNREADY",
                {"source":s["source"],"healthy":healthy,"sample_ready":ready,
                "p_yes":p,"model_price":model_price,"remaining":remaining,"features":f,
                "reports":reports,"market":market,"asks":s["book"],"fee_multiplier":s["fee_multiplier"],
                "book_transport":s.get("book_transport","synthetic" if self.mode=="demo" else "REST")})
            self.sampled_ready.add(ready)
            if ready:
                for strategy,report in reports.items():
                    if any(x["shadow_3pp_eligible"] for x in report["sides"].values()):
                        self.decision_counts[strategy]["shadow_3pp_minutes"]+=1
        # Prediction-only: do not schedule or execute simulated entries.
        self.pending.clear()
        # One immutable snapshot, serving cached values only. No HTTP calls from the dashboard.
        state={"version":VERSION,"mode":self.mode,"now":now,"updated_wall":time.time(),
               "prediction_only":True,"status":"SCANNING" if healthy and f["history"]>=180 else "WARMING / WAIT",
               "healthy":healthy,"market":market,"remaining":max(0,remaining),"price":price,"model_price":model_price,
               "p_yes":p,"flip_risk":(1-p if model_price>=market["strike"] else p) if p is not None and market else None,
               "source":s["source"],"index":s["index"],"index_age":s.get("index_age"),
               "index_rolling":s.get("index_rolling"),"known_window":s.get("known_window"),
               "features":f,"reports":reports,"book":s["book"],
               "book_age":max(0,now-s["book_time"]) if s["book_time"] else None,
               "book_transport":s.get("book_transport","synthetic" if self.mode=="demo" else "REST"),
               "decision_counts":json.loads(json.dumps(self.decision_counts)),
               "venue":s["venue"],"errors":s["errors"],"fee_note":s["fee_note"],
               "fee_multiplier":s["fee_multiplier"],"risk":self.risk,
               "chart":[[b.minute,b.close] for b in s["bars"][-180:]],
               "accounts":{strategy:self.ledger.account(self.mode,strategy) for strategy in STRATEGIES},
               "labels":LABELS,"trades":self.ledger.recent("trades",self.mode,30),
               "events":self.ledger.recent("audit",self.mode,25),"probes":self.ledger.recent("probes",self.mode,20)}
        with self.lock: self.state=state
    def get(self):
        with self.lock:
            state=self.state.copy()
        if time.time()-state.get("updated_wall",0)>4:
            state["healthy"]=False;state["status"]="STALE / WAIT";state["reports"]={}
        return state
    def audit_zip(self):
        result=io.BytesIO()
        with zipfile.ZipFile(result,"w",zipfile.ZIP_DEFLATED) as z:
            for table in ("trades","audit","probes"):
                z.writestr(table+".csv",self.ledger.export(table,self.mode))
            z.writestr("metadata.json",json.dumps({"mode":self.mode,"version":VERSION,
                "exported_at":time.time(),"warning":"Historical paper records only; prediction-only deployment does not create new fills."},indent=2))
        return result.getvalue()

def make_handler(research,v3=None):
    class Handler(BaseHTTPRequestHandler):
        def send(self,data,mime,status=200,attachment=None):
            self.send_response(status)
            self.send_header("Content-Type",mime);self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
            if attachment: self.send_header("Content-Disposition",f'attachment; filename="{attachment}"')
            self.end_headers()
            try: self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError): pass
        def do_GET(self):
            path=urlsplit(self.path).path
            password=os.getenv("SENTINEL_DASHBOARD_PASSWORD")
            if password and path!="/healthz":
                expected="Basic "+base64.b64encode(("sentinel:"+password).encode()).decode()
                if not hmac.compare_digest(self.headers.get("Authorization",""),expected):
                    self.send_response(401)
                    self.send_header("WWW-Authenticate",'Basic realm="Sentinel research"')
                    self.send_header("Content-Length","0");self.end_headers();return
            if path=="/api/state":
                state=research.get()
                if v3 is not None:state["v3"]=v3.get()
                self.send(json.dumps(state,allow_nan=False).encode(),"application/json")
            elif path=="/healthz":
                self.send(b'{"paper_only":true,"server":"ok"}',"application/json")
            elif path=="/api/trades.csv":
                self.send(research.ledger.export("trades",research.mode).encode(),"text/csv",attachment=f"sentinel-{research.mode}-trades.csv")
            elif path=="/api/v3/trades.csv" and v3 is not None:
                from v3 import MODE
                self.send(v3.ledger.export("trades",MODE).encode(),"text/csv",attachment="sentinel-v3-paper-trades.csv")
            elif path=="/api/v3/audit.zip" and v3 is not None:
                self.send(v3.audit_zip(),"application/zip",attachment="sentinel-v3-forecast-audit.zip")
            elif path=="/api/audit.zip":
                self.send(research.audit_zip(),"application/zip",attachment=f"sentinel-{research.mode}-audit.zip")
            elif path in ("/","/index.html","/app.js","/style.css"):
                name="index.html" if path in ("/","/index.html") else path[1:]
                mime={"index.html":"text/html; charset=utf-8","app.js":"text/javascript","style.css":"text/css"}[name]
                self.send((BASE/"static"/name).read_bytes(),mime)
            else: self.send(b"Not found","text/plain",404)
        def log_message(self,*args): pass
    return Handler

def main():
    parser=argparse.ArgumentParser(description="Sentinel prediction-only research service")
    parser.add_argument("--mode",choices=("demo","live"),default=os.getenv("SENTINEL_MODE","demo"))
    parser.add_argument("--port",type=int,default=int(os.getenv("PORT","8000")))
    parser.add_argument("--host",default=os.getenv("HOST","127.0.0.1"))
    parser.add_argument("--db",default=None)
    parser.add_argument("--risk",type=float,default=10.)
    args=parser.parse_args()
    if not 0<args.risk<=10: parser.error("risk must be 0–10 virtual USD")
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    data_path=Path(os.getenv("SENTINEL_DATA_DIR",BASE/"data"))
    live_name="live-index.sqlite3"
    db=args.db or (data_path/(f"{args.mode}-{int(time.time())}.sqlite3" if args.mode=="demo" else live_name))
    ledger=Ledger(db); feed=DemoFeeds() if args.mode=="demo" else LiveFeeds(ledger,require_brti=True)
    research=Research(feed,ledger,args.mode,args.risk);research.start()
    v3=None
    if args.mode=="live":
        from v3 import V3Ledger,V3Research
        v3=V3Research(research,V3Ledger(data_path/"live-v3-research.sqlite3"))
        v3.start()
    server=ThreadingHTTPServer((args.host,args.port),make_handler(research,v3))
    print(f"Sentinel V3 — {args.mode.upper()} PREDICTION ONLY — http://{args.host}:{args.port}",flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        research.stop.set()
        if v3 is not None:v3.stop.set();v3.fast.stop.set()
        if hasattr(feed,"stop"): feed.stop.set()
        server.server_close()
if __name__=="__main__": main()
