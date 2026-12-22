"""Independent live-data prediction-only experiment. No real or simulated orders.
Prespecified forecast horizons and actual settlement scoring.
"""
from __future__ import annotations
import csv,io,json,logging,math,os,threading,time,zipfile
from collections import deque
from statistics import median
from engine import fee_estimate,finite,normal_cdf
from ledger import Ledger
from fastfeeds import FastFeeds

VERSION="3.0.1-prediction"  # data integrity only; model identical to 3.0.0
MODE="live-v3"
HORIZONS=(840,720,540,360,180,60,45,15)

def brti_vol(ticks,now):
    """Actual adjacent official one-second changes; never forward-fill gaps.
    Annualization not used. Returns USD per sqrt(second)."""
    pts=sorted({int(t):p for t,p in ticks if 0<=now-t<=300}.items())
    changes=[(b,pb-pa) for (a,pa),(b,pb) in zip(pts,pts[1:]) if b-a==1]
    fast=[d*d for t,d in changes if now-t<=45]
    slow=[d*d for t,d in changes if now-t<=180]
    if len(slow)<100 or len(fast)<35 or not pts:return None
    # Weighted two-timescale realized variance. Conservative floor.
    return max(pts[-1][1]*.00005/math.sqrt(60),math.sqrt(.4*sum(fast)/len(fast)+.6*sum(slow)/len(slow)))

def drift_from_ticks(ticks,current,stamp,sigma):
    """Bounded / shrunk 5- and 15-second momentum. Return USD per second."""
    terms=[]
    for window in (1,5,15,30):
        before=[(t,p) for t,p in ticks if t<=stamp-window]
        if before:
            t,p=before[-1]
            if stamp-t<=window+1.5:terms.append(((current-p)/(stamp-t),window))
    if not terms:return 0.
    raw=sum(v for v,w in terms)/len(terms)
    return max(-sigma*.18,min(sigma*.18,raw*.20))

def forecast(current,strike,remaining,sigma,drift=0.,prefix=None):
    if not(current>0 and strike>0 and 0<remaining<=900 and sigma>0):return None
    if remaining>=60:
        # Mean of a 60-second future index window; drift shrunk upstream.
        mu=current+drift*min(45.,remaining-30)
        variance=sigma*sigma*(remaining-60+20)
    else:
        # Use only Kalshi's complete observed prefix of the official 1Hz window.
        if not isinstance(prefix,dict):return None
        n=prefix.get("count");avg=finite(prefix.get("value"))
        if type(n) is not int or not 1<=n<60 or avg is None or avg<=0:return None
        m=60-n
        mu=(avg*n+current*m+drift*m*(m+1)/2)/60
        variance=sigma*sigma*m*(m+1)*(2*m+1)/(6*60**2)
    return max(.005,min(.995,normal_cdf((mu-strike)/max(math.sqrt(variance),current*.00002))))

def implied_market(book):
    y=book.get("yes",[]);n=book.get("no",[])
    if not y or not n:return None
    lo=1-n[0][0];hi=y[0][0]
    if not 0<=lo<=hi<=1:return None
    return (hi+lo)/2

def quotes(book,multiplier=1.):
    """Best executable asks, displayed size and estimated taker fee per contract.
    Fee is averaged over 100 contracts so one-contract cent rounding does not dominate."""
    out={}
    for side in ("yes","no"):
        levels=book.get(side) or []
        if not levels:continue
        ask,size=levels[0]
        out[side]={"ask":ask,"size":size,"fee":round(fee_estimate(ask,100,multiplier)/100,6)}
    return out or None

def on_persistent_disk(path):
    """True only when the path sits on a mounted volume, not the container's own filesystem."""
    p=os.path.realpath(path)
    while p!=os.path.dirname(p):
        if os.path.ismount(p):return True
        p=os.path.dirname(p)
    return False

def model(s,fast,official_ticks):
    now=s["now"];market=s["market"];slow=s.get("index")
    sigma=brti_vol(official_ticks,now)
    if not market or not slow or sigma is None:return {"ensemble":None,"sigma_second":sigma}
    stamp,current=fast["fast_index"] if fast.get("fast_index") else (s.get("index_timestamp") or now,slow)
    remaining=market["close"]-now
    source="BRTI 5Hz" if fast.get("fast_index") else "BRTI 1Hz fallback"
    ticks=fast["fast_ticks"] if fast.get("fast_index") else official_ticks
    drift=drift_from_ticks(ticks,current,stamp,sigma)
    # Separate bounded microstructure component; all weights are experimental.
    venues=fast["venues"]
    buy=fast.get("buy_share")
    flow_ready=fast.get("tape_healthy") and buy is not None and all(v.get("price") and abs(v["price"]/slow-1)<.002 for v in venues.values())
    if flow_ready:
        prices=[v["price"] for v in venues.values() if v.get("price")]
        divergence=median(prices)-current if prices else 0
        y=s["book"].get("yes",[]) if s.get("book_healthy") else [];n=s["book"].get("no",[]) if s.get("book_healthy") else []
        # YES bid depth = opposite-side NO ask depth, and vice versa.
        yd=sum(q for _,q in n[:3]);nd=sum(q for _,q in y[:3])
        imbalance=(yd-nd)/(yd+nd) if yd+nd else 0
        flow=max(-sigma*.18,min(sigma*.18,sigma*.10*(2*buy-1)+sigma*.05*imbalance+divergence*.003))
    else:flow=0.
    prefix=s.get("known_window")
    base=forecast(current,market["strike"],remaining,sigma,0.,prefix)
    mom=forecast(current,market["strike"],remaining,sigma,drift,prefix)
    micro=forecast(current,market["strike"],remaining,sigma,flow,prefix)
    ens=.5*base+.3*mom+.2*micro if None not in (base,mom,micro) else None
    expected=None
    effective_drift=.3*drift+.2*flow
    if remaining>=60:expected=current+effective_drift*min(45.,remaining-30)
    elif prefix and 0<remaining<60:
        n=prefix["count"];missing=60-n
        expected=(prefix["value"]*n+current*missing+effective_drift*missing*(missing+1)/2)/60
    return {"ensemble":ens,"expected_settlement":expected,"volatility_only":base,"momentum":mom,"microstructure":micro,
            "sigma_second":sigma,"drift":drift,"flow_drift":flow,"flow_ready":bool(flow_ready),"source":source,"current":current,
            "remaining":remaining,"market_implied":implied_market(s["book"]),"prefix_count":prefix.get("count") if prefix else None}

class V3Ledger(Ledger):
    def __init__(self,path):
        super().__init__(path)
        with self.connect() as c:c.executescript("""
        CREATE TABLE IF NOT EXISTS forecasts(ticker TEXT NOT NULL,horizon INTEGER NOT NULL,created REAL NOT NULL,close_ts REAL NOT NULL,detail TEXT NOT NULL,result TEXT,PRIMARY KEY(ticker,horizon));
        """)
    def forecast(self,ticker,horizon,now,close,detail):
        with self.lock,self.connect() as c:
            return c.execute("INSERT OR IGNORE INTO forecasts(ticker,horizon,created,close_ts,detail) VALUES(?,?,?,?,?)",
                             (ticker,horizon,now,close,json.dumps(detail))).rowcount==1
    def due(self,now):
        with self.lock,self.connect() as c:
            return [r[0] for r in c.execute("SELECT DISTINCT ticker FROM forecasts WHERE close_ts<=? AND result IS NULL UNION SELECT DISTINCT ticker FROM trades WHERE close_ts<=? AND result IS NULL",(now,now))]
    def grade(self,ticker,result,now):
        self.settle(MODE,ticker,result,now)
        if result in ("yes","no"):
            with self.lock,self.connect() as c:c.execute("UPDATE forecasts SET result=? WHERE ticker=? AND result IS NULL AND close_ts<=?",(result,ticker,now))
    def scoring(self):
        """Score all actual V3 outcomes; paired Brier uses a common subset."""
        with self.lock,self.connect() as c:
            rows=c.execute("SELECT horizon,detail,result FROM forecasts WHERE result IN ('yes','no')").fetchall()
        result={}
        for row in rows:
            d=json.loads(row["detail"]);y=float(row["result"]=="yes");p=d.get("v3")
            if p is None:continue
            h=str(row["horizon"]);acc=result.setdefault(h,{"total":0,"correct":0,"brier_sum":0.,"n":0,"v2_sum":0.,"v3_sum":0.,"market_sum":0.})
            acc["total"]+=1;acc["correct"]+=int(p!=.5 and (p>.5)==bool(y));acc["brier_sum"]+=(p-y)**2
            vals={k:d.get(k) for k in ("v2","v3","market")}
            if any(v is None for v in vals.values()):continue
            acc["n"]+=1
            for k,v in vals.items():acc[k+"_sum"]+=(v-y)**2
        return {h:{"total":a["total"],"correct":a["correct"],"accuracy":a["correct"]/a["total"],
                   "brier":round(a["brier_sum"]/a["total"],6),"n":a["n"],
                   **{k:round(a[k+"_sum"]/a["n"],6) if a["n"] else None for k in ("v2","v3","market")}} for h,a in result.items()}
    def component_scores(self):
        """Brier per signal on one common subset: every signal and the market present.
        Each market counts once: its checkpoints are averaged before averaging markets."""
        names={"volatility_only":"volatility_only","momentum":"momentum","microstructure":"microstructure","ensemble":"ensemble"}
        with self.lock,self.connect() as c:
            rows=c.execute("SELECT ticker,detail,result FROM forecasts WHERE result IN ('yes','no')").fetchall()
        by={}
        for row in rows:
            d=json.loads(row["detail"]);m=d.get("models") or {};y=float(row["result"]=="yes")
            vals={k:m.get(v) for k,v in names.items()};vals["market"]=d.get("market")
            if any(v is None for v in vals.values()):continue
            by.setdefault(row["ticker"],[]).append({k:(v-y)**2 for k,v in vals.items()})
        if not by:return {"markets":0,"brier":{}}
        per=[{k:sum(e[k] for e in es)/len(es) for k in es[0]} for es in by.values()]
        return {"markets":len(per),"brier":{k:round(sum(x[k] for x in per)/len(per),6) for k in per[0]}}
    def forecast_counts(self):
        with self.lock,self.connect() as c:
            row=c.execute("SELECT COUNT(*) AS total,COUNT(result) AS graded,COUNT(DISTINCT ticker) AS markets FROM forecasts").fetchone()
            return dict(row)
    def recent_forecasts(self):
        with self.lock,self.connect() as c:
            return [dict(r) for r in c.execute("SELECT * FROM forecasts ORDER BY created DESC LIMIT 30")]
    def export_research(self,table):
        if table!="forecasts":raise ValueError("bad research table")
        with self.lock,self.connect() as c:
            q=c.execute(f"SELECT * FROM {table} ORDER BY created")
            dst=io.StringIO();w=csv.writer(dst);w.writerow([x[0] for x in q.description]);w.writerows(q.fetchall());return dst.getvalue()

class V3Research:
    def __init__(self,base,ledger):
        self.base=base;self.feed=base.feed;self.ledger=ledger;self.wake=self.feed.research_wake
        self.fast=FastFeeds(self.wake);self.stop=threading.Event();self.lock=threading.RLock();self.state={"version":VERSION,"status":"WARMING"}
        self.index_ticks=deque(maxlen=400);self.seen_forecasts=set()
        self.session_start=time.time();self.scores={};self.components={"markets":0,"brier":{}};self.last_scored=None;self.durable=bool(os.getenv("SENTINEL_DATA_DIR")) and on_persistent_disk(os.path.dirname(str(ledger.path)) or ".");self.counts={};self.recent=[];self.last_refresh=0.;self.last_hb=0.
        self.processing=deque(maxlen=600)
    def start(self):
        if not self.durable:logging.warning("V3 storage is NOT on a persistent disk: history is lost on every deploy or restart")
        self.fast.start()
        threading.Thread(target=self.run,daemon=True).start()
        threading.Thread(target=self.settle_loop,daemon=True).start()
    def get(self):
        with self.lock:state=self.state.copy()
        if time.time()-state.get("now",0)>3:
            return {**state,"healthy":False,"status":"STALE / WAIT","prediction":"WAIT","model":{}}
        return state
    def refresh(self):
        # Scoring reads the whole history, so it runs less often than the counters.
        if self.last_scored is None or time.monotonic()-self.last_scored>=15:
            self.scores=self.ledger.scoring();self.components=self.ledger.component_scores();self.last_scored=time.monotonic()
        self.counts=self.ledger.forecast_counts();self.recent=self.ledger.recent_forecasts();self.last_refresh=time.monotonic()
    def settle_loop(self):
        while not self.stop.is_set():
            try:
                now=time.time()
                for ticker in self.ledger.due(now):
                    outcome=self.feed.get_outcome(ticker)
                    if outcome:self.ledger.grade(ticker,outcome,now)
            except Exception as e:logging.warning("V3 settlement pending: %s",type(e).__name__)
            self.stop.wait(20)
    def run(self):
        while not self.stop.is_set():
            self.wake.wait(.2);self.wake.clear()
            start=time.monotonic()
            try:self.tick()
            except Exception:
                logging.exception("V3 research loop")
                with self.lock:self.state={**self.state,"status":"ERROR / WAIT","healthy":False}
            self.processing.append((time.monotonic()-start)*1000)
            if time.monotonic()-self.last_hb>=30:
                self.last_hb=time.monotonic()
                try:logging.info("SENTINEL_V3_HEARTBEAT %s",json.dumps({k:v for k,v in self.get().items() if k!="recent_forecasts"},separators=(",",":"),allow_nan=False))
                except Exception:logging.exception("V3 heartbeat unavailable")
            # Coalesce feed messages, up to 10 model evaluations/sec; measured compute latency.
            self.stop.wait(max(0,.1-(time.monotonic()-start)))
    def tick(self):
        s=self.feed.snapshot(include_tape=False);now=s["now"];market=s.get("market");ticker=market["ticker"] if market else None
        stamp=s.get("index_timestamp")
        if stamp is not None and s.get("index") and (not self.index_ticks or stamp>self.index_ticks[-1][0]):
            self.index_ticks.append((stamp,s["index"]))
        fast=self.fast.snapshot(now)
        m=model(s,fast,list(self.index_ticks));prob=m.get("ensemble")
        rem=market["close"]-now if market else 0
        # Forecast availability depends on fresh official BRTI, a fresh active
        # market and observed realized volatility. Public tape/book are auxiliary,
        # not an entry filter. Missing tape produces a zero flow drift.
        book_ok=bool(s.get("book_healthy") and 0<=now-s["book_time"]<3 and 0<=now-s.get("book_observed_after",0)<3)
        healthy=bool(ticker and s.get("index") and (s.get("index_age") is not None and 0<=s["index_age"]<3) and
                     s.get("market_check_age",float("inf"))<25 and not s["errors"].get("kalshi") and
                     prob is not None and 0<rem<=900)
        if ticker and healthy:
            baseline=self.base.get()
            for horizon in HORIZONS:
                key=(ticker,horizon)
                if key not in self.seen_forecasts and horizon-3<rem<=horizon:
                    paired=(baseline.get("market") or {}).get("ticker")==ticker and baseline.get("healthy") and abs(now-baseline.get("now",0))<=.5 and baseline.get("p_yes") is not None
                    self.seen_forecasts.add(key)
                    d={"v2":baseline["p_yes"] if paired else None,"v2_ts":baseline["now"] if paired else None,
                       "v3":prob,"market":m["market_implied"] if book_ok else None,
                       "quotes":quotes(s["book"],s.get("fee_multiplier",1.)) if book_ok else None,"models":m,
                       "strike":market["strike"],"remaining":rem}
                    self.ledger.forecast(ticker,horizon,now,market["close"],d)
        self.seen_forecasts={k for k in self.seen_forecasts if k[0]==ticker}
        if time.monotonic()-self.last_refresh>=1:self.refresh()
        proc=sorted(self.processing)
        out={"version":VERSION,"mode":MODE,"prediction_only":True,"session_start":self.session_start,"now":now,
             "status":"SCANNING" if healthy else "WARMING / WAIT","healthy":healthy,"ticker":ticker,
             "official_index":bool(s.get("index")),"index_transport":m.get("source") or ("BRTI 5Hz" if fast.get("fast_index") else "BRTI 1Hz" if s.get("index") else "unavailable"),
             "fast_age":now-fast["fast_index"][0] if fast.get("fast_index") else None,
             "brti_vol_ready":m.get("sigma_second") is not None,"index_samples":len(self.index_ticks),"book_transport":s.get("book_transport"),
             "venues":fast["venues"],"tape_healthy":fast["tape_healthy"],"fast_errors":{k:v for k,v in fast["errors"].items() if v},
             "model":m if healthy else {**m,"ensemble":None,"expected_settlement":None},"prediction":("YES" if prob>.5 else "NO" if prob<.5 else "TIE") if healthy else "WAIT",
             "counts":self.counts,"score_by_horizon":self.scores,"component_scores":self.components,"durable_storage":self.durable,
             "compute_p95_ms":round(proc[min(len(proc)-1,int(.95*len(proc)))],2) if proc else None,
             "recent_forecasts":self.recent[:12]}
        with self.lock:self.state=out
    def audit_zip(self):
        out=io.BytesIO()
        with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as z:
            for table in ("trades","audit","probes"):z.writestr(table+".csv",self.ledger.export(table,MODE))
            for table in ("forecasts",):z.writestr(table+".csv",self.ledger.export_research(table))
            z.writestr("metadata.json",json.dumps({"mode":MODE,"version":VERSION,"prediction_only":True,"warning":"No new simulated or real entries. Forecast weights fixed/unvalidated; scores use actual settlements only."}))
        return out.getvalue()
