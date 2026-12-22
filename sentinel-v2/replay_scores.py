"""Re-evaluate archived real settled paired forecasts, NOT a hypothetical historical fill backtest.
Usage: python replay_scores.py sentinel-v3-paper-audit.zip
Exported, fixed-time predictions can be scored without fitting future outcomes.
"""
import csv,io,json,sys,zipfile
from collections import defaultdict
def scores(rows):
    acc=defaultdict(lambda:{"n":0,"v2":0.,"v3":0.,"market":0.})
    seen=set()
    for r in sorted(rows,key=lambda x:float(x["created"])):
        k=(r["ticker"],r["horizon"])
        if k in seen or r["result"] not in ("yes","no"):continue
        d=json.loads(r["detail"])
        if any(d.get(m) is None for m in ("v2","v3","market")):continue
        if not all(0<=float(d[m])<=1 for m in ("v2","v3","market")):continue
        seen.add(k);a=acc[int(r["horizon"])];a["n"]+=1
        y=int(r["result"]=="yes")
        for m in ("v2","v3","market"):a[m]+=(float(d[m])-y)**2
    return {h:{"n":a["n"],**{k:round(a[k]/a["n"],6) for k in ("v2","v3","market")}} for h,a in acc.items()}
if __name__=="__main__":
    with zipfile.ZipFile(sys.argv[1]) as z:
        meta=json.loads(z.read("metadata.json"))
        if meta.get("mode")!="live-v3":raise SystemExit("Expected actual live-v3 archive; synthetic not accepted")
        data=list(csv.DictReader(io.StringIO(z.read("forecasts.csv").decode())))
    print(json.dumps({"paired_brier_scores":scores(data),"warning":"Not a historical order-book fill backtest; repeated horizons share market outcomes."},indent=2))
