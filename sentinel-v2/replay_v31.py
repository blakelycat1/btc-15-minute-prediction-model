"""Score V3.1 against V3 and the market on V3's REAL archived forecasts.
Usage: python replay_v31.py sentinel-v3-paper-audit.zip   (from V3's audit download)
Read-only: no network, no orders. Each market counts once per horizon.
"""
import csv,io,json,sys,zipfile
from collections import defaultdict
from v31 import from_v3_detail
def score(rows):
    acc=defaultdict(lambda:{"n":0,"v3":0.,"v31":0.,"market":0.,"v3_hit":0,"v31_hit":0});seen=set()
    for r in sorted(rows,key=lambda x:float(x["created"])):
        k=(r["ticker"],r["horizon"])
        if k in seen or r.get("result") not in ("yes","no"):continue
        d=json.loads(r["detail"]);p={"v3":d.get("v3"),"v31":from_v3_detail(d),"market":d.get("market")}
        if any(v is None for v in p.values()):continue
        seen.add(k);y=int(r["result"]=="yes");a=acc[int(r["horizon"])];a["n"]+=1
        for m,v in p.items():a[m]+=(float(v)-y)**2
        a["v3_hit"]+=int((p["v3"]>.5)==bool(y));a["v31_hit"]+=int((p["v31"]>.5)==bool(y))
    out={}
    for h,a in sorted(acc.items(),reverse=True):
        n=a["n"];out[h]={"markets":n,"brier_v3":round(a["v3"]/n,5),"brier_v31":round(a["v31"]/n,5),"brier_market":round(a["market"]/n,5),
                         "acc_v3":round(a["v3_hit"]/n,3),"acc_v31":round(a["v31_hit"]/n,3)}
    return out
if __name__=="__main__":
    with zipfile.ZipFile(sys.argv[1]) as z:
        meta=json.loads(z.read("metadata.json"))
        if meta.get("mode")!="live-v3":raise SystemExit("Expected the live-v3 audit download")
        rows=list(csv.DictReader(io.StringIO(z.read("forecasts.csv").decode())))
    res=score(rows);print("horizon  markets  Brier V3  Brier V3.1  Brier market   (lower is better)")
    for h,r in res.items():print(f"{h:>6}s  {r['markets']:>7}  {r['brier_v3']:.5f}   {r['brier_v31']:.5f}    {r['brier_market']:.5f}")
    print("Small samples: wait for 300+ markets before trusting a difference.")
