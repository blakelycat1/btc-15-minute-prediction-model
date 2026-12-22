"""Durable, isolated SQLite paper ledger. No actual balances or orders."""
import sqlite3, json, threading, csv, io
from pathlib import Path

class Ledger:
    def __init__(self,path,starting=500.):
        self.path=str(path)
        self.starting=starting
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock()
        with self.connect() as c:
            c.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY, mode TEXT NOT NULL, strategy TEXT NOT NULL,
            ticker TEXT NOT NULL, side TEXT NOT NULL, created REAL NOT NULL,
            close_ts REAL NOT NULL, price REAL NOT NULL, quantity INTEGER NOT NULL,
            cost REAL NOT NULL, fee REAL NOT NULL, probability REAL NOT NULL,
            edge REAL NOT NULL, source TEXT NOT NULL, result TEXT, pnl REAL, settled REAL,
            UNIQUE(mode,strategy,ticker));
            CREATE TABLE IF NOT EXISTS audit (
            id INTEGER PRIMARY KEY, mode TEXT NOT NULL, ts REAL NOT NULL,
            ticker TEXT, strategy TEXT, event TEXT NOT NULL, detail TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS probes (
            id INTEGER PRIMARY KEY, mode TEXT NOT NULL, ticker TEXT, strategy TEXT,
            signal_ts REAL, target_ms INTEGER, captured_ts REAL, ask REAL, depth INTEGER,
            status TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS bars (
            minute INTEGER PRIMARY KEY, open REAL, high REAL, low REAL, close REAL, volume REAL);
            """)
    def connect(self):
        c=sqlite3.connect(self.path,timeout=10)
        c.row_factory=sqlite3.Row
        return c
    def exists(self,mode,strategy,ticker):
        with self.lock,self.connect() as c:
            return c.execute("SELECT 1 FROM trades WHERE mode=? AND strategy=? AND ticker=?",(mode,strategy,ticker)).fetchone() is not None
    def account(self,mode,strategy):
        with self.lock,self.connect() as c:
            rows=c.execute("SELECT * FROM trades WHERE mode=? AND strategy=? ORDER BY settled,id",(mode,strategy)).fetchall()
        done=[r for r in rows if r["pnl"] is not None]
        pnl=sum(r["pnl"] for r in done)
        locked=sum(r["cost"]+r["fee"] for r in rows if r["pnl"] is None)
        curve=[]; equity=self.starting; peak=equity; dd=0.
        for r in done:
            equity+=r["pnl"]; peak=max(peak,equity); dd=max(dd,peak-equity)
            curve.append([r["settled"],round(equity,2)])
        wins=sum(r["pnl"]>0 for r in done)
        return {"start":self.starting,"equity":round(self.starting+pnl,2),"available":round(self.starting+pnl-locked,2),
                "locked":round(locked,2),"pnl":round(pnl,2),"closed":len(done),"open":len(rows)-len(done),
                "wins":wins,"win_rate":wins/len(done) if done else None,"drawdown":round(dd,2),
                "brier":sum((r["probability"]-(r["result"]==r["side"]))**2 for r in done)/len(done) if done else None,
                "curve":curve[-150:]}
    def insert(self,mode,strategy,ticker,side,now,close,fill,p,source):
        with self.lock,self.connect() as c:
            a=self.account(mode,strategy)
            if fill["cost"]+fill["fee"]>a["available"]+1e-8: return False
            cur=c.execute("""INSERT OR IGNORE INTO trades
                (mode,strategy,ticker,side,created,close_ts,price,quantity,cost,fee,probability,edge,source)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (mode,strategy,ticker,side,now,close,fill["price"],fill["quantity"],fill["cost"],
                 fill["fee"],p,fill["edge"],source))
            return cur.rowcount==1
    def unresolved(self,mode,now):
        with self.lock,self.connect() as c:
            return [dict(r) for r in c.execute("SELECT DISTINCT ticker,close_ts FROM trades WHERE mode=? AND result IS NULL AND close_ts<=?",(mode,now))]
    def settle(self,mode,ticker,result,now):
        if result not in {"yes","no"}: return
        with self.lock,self.connect() as c:
            c.execute("""UPDATE trades SET result=?,settled=?,pnl=ROUND((CASE WHEN side=? THEN quantity ELSE 0 END)-cost-fee,6)
                WHERE mode=? AND ticker=? AND result IS NULL AND close_ts<=?""",(result,now,result,mode,ticker,now))
    def audit(self,mode,now,ticker,strategy,event,detail):
        with self.lock,self.connect() as c:
            c.execute("INSERT INTO audit(mode,ts,ticker,strategy,event,detail) VALUES(?,?,?,?,?,?)",
                      (mode,now,ticker,strategy,event,json.dumps(detail,separators=(",",":"))))
    def probe(self,mode,ticker,strategy,signal_ts,target,captured,ask,depth,status):
        with self.lock,self.connect() as c:
            c.execute("""INSERT INTO probes(mode,ticker,strategy,signal_ts,target_ms,captured_ts,ask,depth,status) VALUES(?,?,?,?,?,?,?,?,?)""",
                      (mode,ticker,strategy,signal_ts,target,captured,ask,depth,status))
    def recent(self,table,mode,limit=100):
        if table not in ("trades","audit","probes"): raise ValueError("invalid table")
        with self.lock,self.connect() as c:
            return [dict(r) for r in c.execute(f"SELECT * FROM {table} WHERE mode=? ORDER BY id DESC LIMIT ?",(mode,limit))]
    def export(self,table,mode):
        if table not in ("trades","audit","probes"): raise ValueError("invalid table")
        with self.lock,self.connect() as c:
            q=c.execute(f"SELECT * FROM {table} WHERE mode=? ORDER BY id",(mode,))
            out=io.StringIO(); w=csv.writer(out); w.writerow([x[0] for x in q.description]);w.writerows(q.fetchall())
            return out.getvalue()
    def store_bars(self,bars):
        with self.lock,self.connect() as c:
            c.executemany("INSERT OR REPLACE INTO bars VALUES(?,?,?,?,?,?)",[(b.minute,b.open,b.high,b.low,b.close,b.volume) for b in bars])
            c.execute("DELETE FROM bars WHERE minute < (SELECT MAX(minute)-86400 FROM bars)")
    def load_bars(self):
        from engine import Bar
        with self.lock,self.connect() as c:
            return [Bar(*r) for r in c.execute("SELECT * FROM bars ORDER BY minute")]
