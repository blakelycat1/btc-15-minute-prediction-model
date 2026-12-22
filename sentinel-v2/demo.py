"""Explicit synthetic scenario, replayed at 30×. Never contacts external APIs."""
import time, math, random
from engine import Bar

class DemoFeeds:
    def __init__(self):
        self.rng=random.Random(731)
        self.now0=int(time.time()//900)*900+80
        self.wall=time.monotonic()
        self.step=-1
        self.price=68000.
        self.bars=[]
        minute=int(self.now0//60)*60
        for i in range(240):
            o=self.price
            self.price+=self.rng.gauss(1.6,18)
            self.bars.append(Bar(minute-(240-i)*60,o,max(o,self.price)+5,min(o,self.price)-5,self.price,100))
        self.tape=[]
        self.anchor=self.price-20
        self.initial=self.anchor
        self.outcomes={}
        self.window=int(self.now0//900)*900
        self.bar_open=self.price
        self.minute=minute
        self.bar_high=self.price; self.bar_low=self.price
        self.prices={}
        self.last_quote=None
    def start(self): pass
    def get_outcome(self,ticker): return self.outcomes.get(ticker)
    def snapshot(self):
        target=int((time.monotonic()-self.wall)*30)
        for step in range(self.step+1,target+1):
            ts=self.now0+step
            window=int(ts//900)*900
            if window!=self.window:
                prev=[v for t,v in self.prices.items() if window-60<=t<window]
                final=sum(prev)/len(prev) if prev else self.price
                self.outcomes["DEMO-"+str(self.window)]="yes" if final>=self.anchor else "no"
                self.anchor=final
                self.window=window
            minute=int(ts//60)*60
            if minute!=self.minute:
                self.bars.append(Bar(self.minute,self.bar_open,self.bar_high,self.bar_low,self.price,100))
                self.bars=self.bars[-240:]
                self.minute=minute; self.bar_open=self.price; self.bar_high=self.price; self.bar_low=self.price
            phase=(ts-self.window)/900
            # Deliberately nonstationary deterministic test path, not market forecasts.
            drift=(1 if (self.window//900)%2 else -1)*.13+math.sin(phase*12)*.23
            self.price+=self.rng.gauss(drift,.95)
            self.bar_high=max(self.bar_high,self.price);self.bar_low=min(self.bar_low,self.price)
            self.prices[ts]=self.price
            buy_bias=max(.12,min(.88,.5+drift))
            for venue in ("coinbase","kraken"):
                for n in range(3):
                    self.tape.append(dict(id=f"{step}-{venue}-{n}",ts=ts,price=self.price,
                                          side="buy" if self.rng.random()<buy_bias else "sell",
                                          notional=self.rng.uniform(200,4500)*(1.8 if 130<ts-self.window<300 else 1),venue=venue))
            if step%15==0:
                self.tape=[x for x in self.tape if x["ts"]>=ts-90]
                self.prices={k:v for k,v in self.prices.items() if k>=ts-1000}
        self.step=max(self.step,target)
        now=self.now0+target;remaining=self.window+900-now
        mid=max(.05,min(.95,.5+(self.price-self.anchor)/(170*max(.35,math.sqrt(remaining/900)))))
        # Synthetic quote deliberately has small mispricings for testing.
        mid=max(.05,min(.95,mid+math.sin(now/49)*.12))
        yes=round(min(.98,mid+.015),2); no=round(min(.98,1-mid+.015),2)
        book={"yes":[(yes,100),(min(.99,yes+.02),160)],"no":[(no,100),(min(.99,no+.02),160)]}
        final=None
        if remaining<60:
            final=[self.prices[t] for t in range(self.window+840,now) if t in self.prices]
        return {"now":now,"market":{"ticker":"DEMO-"+str(self.window),"open":self.window,"close":self.window+900,
                "strike":self.anchor,"rule":"Synthetic test contract","status":"open"},"book":book,"book_time":now,
                "book_rtt":0,"model_price":self.price,"spot":self.price,"source":"Synthetic simulation",
                "healthy":True,"bars":self.bars,"tape":self.tape,"venue":{
                "coinbase":{"price":self.price,"age":0},"kraken":{"price":self.price-.4,"age":0}},
                "errors":{},"index":None,"known_final":final,"fee_multiplier":1.,
                "fee_note":"Synthetic standard taker fee","tape_ok":True}
