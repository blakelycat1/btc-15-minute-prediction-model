"""Price-delay recorder. Records only: it has no order code and cannot trade.

Five times a second it writes the latest official index (BRTI), Kalshi best bid/ask,
Coinbase spot, and two public Bitcoin futures prices, all stamped by one local clock.
"""
from __future__ import annotations
import collections, gzip, json, os, re, shutil, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from kalshi import epoch, finite, index_auth_headers
import autotrader, early, finalminute, strong, value

DATA = Path(os.getenv("RECORDER_DATA_DIR", "data"))
STEP = .2
KWS = os.getenv("KALSHI_WS", "wss://external-api-ws.kalshi.com/trade-api/ws/v2")
KREST = os.getenv("KALSHI_REST", "https://external-api.kalshi.com/trade-api/v2")
URLS = {"coinbase": os.getenv("COINBASE_WS", "wss://ws-feed.exchange.coinbase.com"),
        "krakenf": os.getenv("KRAKENF_WS", "wss://futures.kraken.com/ws/v1"),
        "cbfut": os.getenv("CBFUT_WS", "wss://advanced-trade-ws.coinbase.com")}
SUBS = {"coinbase": {"type": "subscribe", "product_ids": ["BTC-USD"], "channels": ["ticker"]},
        "krakenf": {"event": "subscribe", "feed": "ticker", "product_ids": ["PF_XBTUSD"]},
        "cbfut": {"type": "subscribe", "product_ids": ["BIP-20DEC30-CDE"], "channel": "ticker"}}
COLS = ["t", "ticker", "strike", "close", "brti", "brti_t", "yes_bid", "yes_bid_n", "yes_ask", "yes_ask_n", "book_t",
        "coinbase", "coinbase_t", "krakenf", "krakenf_t", "cbfut", "cbfut_t", "book_lag", "brti_lag"]

class LightBook:
    """Sequence-checked book in whole numbers. Best prices are worked out only when sampled,
    so thousands of updates a second stay cheap. Any gap or bad update raises, forcing a fresh snapshot."""
    def __init__(self, ticker): self.ticker, self.seq, self.sid, self.lv, self.lag, self.t = ticker, None, None, None, 0., 0.
    def apply(self, p, now):
        kind = p.get("type")
        if kind == "error": raise ValueError("subscription rejected")
        if kind not in ("orderbook_snapshot", "orderbook_delta"): return False
        m, seq, sid = p["msg"], p["seq"], p["sid"]
        if m["market_ticker"] != self.ticker or (self.seq is not None and (seq != self.seq + 1 or sid != self.sid)): raise ValueError("sequence gap")
        if kind == "orderbook_snapshot":
            self.lv = {s: {round(float(a) * 1e4): round(float(q) * 100) for a, q in m.get(s + "_dollars_fp", []) if float(q) > 0} for s in ("yes", "no")}
        else:
            if self.lv is None: raise ValueError("no snapshot")
            d = self.lv[m["side"]]; k = round(float(m["price_dollars"]) * 1e4); q = d.get(k, 0) + round(float(m["delta_fp"]) * 100)
            if q < 0 or not 0 < k < 10000: raise ValueError("bad level")
            if q: d[k] = q
            else: d.pop(k, None)
        self.seq, self.sid, self.t = seq, sid, now; self.lag = max(self.lag, now - p["sending_ts_ms"] / 1000); return True
    def top(self):
        y = max((k for k, q in self.lv["yes"].items() if q >= 100), default=None); n = max((k for k, q in self.lv["no"].items() if q >= 100), default=None)
        if y and n and y + n > 10000: return None          # momentarily crossed: between two halves of one update
        return [y / 1e4 if y else "", self.lv["yes"][y] // 100 if y else "", (10000 - n) / 1e4 if n else "", self.lv["no"][n] // 100 if n else ""]

class State:
    def __init__(self):
        self.lock = threading.RLock(); self.px = {}; self.market = None; self.book = None
        self.errors = {}; self.count = collections.Counter(); self.started = time.time(); self.rows = 0; self.late = 0; self.lag = {}; self.last = None; self.worst = 0.
    def put(self, name, price, now=None):
        price = finite(price)
        if price and price > 0:
            with self.lock:
                self.px[name] = (price, now or time.time()); self.count[name] += 1; self.errors.pop(name, None)
    def fail(self, name, e):
        code = getattr(e, "status_code", None) or getattr(e, "code", None)   # never log headers, keys or paths
        with self.lock: self.errors[name] = type(e).__name__ + (f" HTTP {code}" if isinstance(code, int) else "")
    def row(self, now):
        with self.lock:
            m = self.market if self.market and now < self.market["close"] else None
            b = self.book if m and self.book and self.book.ticker == m["ticker"] and self.book.lv else None
            top = (b.top() or (self.last[1] if self.last and self.last[0] is b else None)) if b else None
            self.last = (b, top) if b else None; lag = [f"{b.lag:.3f}" if b else "", f"{self.lag.pop('brti'):.3f}" if "brti" in self.lag else ""]
            if b: self.worst = max(self.worst, b.lag); b.lag = 0.
            g = lambda n: self.px.get(n, ("", ""))
            r = [f"{now:.3f}", m["ticker"] if m else "", m["strike"] if m else "", int(m["close"]) if m else ""]
            r += self._p(g("brti"))
            r += [*top, f"{b.t:.3f}"] if top else [""] * 5
            for n in ("coinbase", "krakenf", "cbfut"): r += self._p(g(n))
            return r + lag
    @staticmethod
    def _p(v): return [v[0], f"{v[1]:.3f}" if v[1] else ""]

S = State()
FM = {"store": None, "engine": None, "early": None, "value": None, "strong": None}     # paper tests; a fault here must never stop the recording

def signed(path="/trade-api/ws/v2"):
    with open(os.environ["KALSHI_PRIVATE_KEY_PATH"], "rb") as f:
        return index_auth_headers(os.environ["KALSHI_API_KEY_ID"], f.read(), int(time.time() * 1000), path)

def mid(a, b):
    a, b = finite(a), finite(b)
    return (a + b) / 2 if a and b and 0 < a <= b else None

def on_packet(name, p):
    if name == "brti":
        if p.get("type") == "error": raise ValueError("subscription rejected")
        if p.get("type") == "cfbenchmarks_value_5hz" and p["msg"].get("index_id") == "BRTI": S.lag["brti"] = time.time() - float(p["msg"]["source_ts_ms"]) / 1000; S.put("brti", p["msg"]["value_usd"])
    elif name == "coinbase":
        if p.get("type") == "error": raise ValueError("subscription rejected")
        if p.get("type") == "ticker": S.put(name, mid(p.get("best_bid"), p.get("best_ask")) or p.get("price"))
    elif name == "krakenf":
        if p.get("event") in ("error", "alert"): raise ValueError("subscription rejected")
        if p.get("feed") == "ticker" and p.get("product_id") == "PF_XBTUSD": S.put(name, mid(p.get("bid"), p.get("ask")) or p.get("last"))
    elif name == "cbfut":
        if p.get("type") == "error": raise ValueError("subscription rejected")
        for e in p.get("events", []) if p.get("channel") == "ticker" else []:
            for t in e.get("tickers", []): S.put(name, mid(t.get("best_bid"), t.get("best_ask")) or t.get("price"))

def stream(name):
    import websocket
    delay = 2.
    while True:
        try:
            kalshi = name == "brti"
            ws = websocket.create_connection(KWS if kalshi else URLS[name], header=signed() if kalshi else [], timeout=10)
            try:
                ws.send(json.dumps({"id": 1, "cmd": "subscribe", "params": {"channels": ["cfbenchmarks_value_5hz"], "index_ids": ["BRTI"]}} if kalshi else SUBS[name]))
                ws.settimeout(20)
                while True:
                    on_packet(name, json.loads(ws.recv())); delay = 2.
            finally: ws.close()
        except Exception as e:
            S.fail(name, e)
            with S.lock: S.px.pop(name, None)
        time.sleep(delay); delay = min(60., delay * 2)

def market_loop():
    while True:
        wait = 5.
        try:
            now = time.time()
            q = urllib.parse.urlencode({"series_ticker": "KXBTC15M", "status": "open", "limit": 100})
            with urllib.request.urlopen(urllib.request.Request(KREST + "/markets?" + q, headers={"User-Agent": "sentinel-recorder/1", **dict(h.split(": ", 1) for h in signed("/trade-api/v2/markets"))}), timeout=8) as r:
                ms = json.load(r).get("markets", [])
            live = [dict(ticker=m["ticker"], strike=float(m["floor_strike"]), close=epoch(m["close_time"])) for m in ms
                    if m.get("floor_strike") and epoch(m["open_time"]) <= now < epoch(m["close_time"])]
            with S.lock:
                S.market = min(live, key=lambda m: m["close"]) if live else None; S.errors.pop("market", None)
            wait = 1. if not live else min(60., max(.5, S.market["close"] - time.time() + .2))
        except Exception as e: S.fail("market", e); wait = 3.
        time.sleep(wait)

def book_loop():
    import websocket
    delay = 1.
    while True:
        with S.lock: m = S.market
        if not m or time.time() >= m["close"]: time.sleep(.25); continue
        try:
            ws = websocket.create_connection(KWS, header=signed(), timeout=10)
            try:
                ws.send(json.dumps({"id": 1, "cmd": "subscribe", "params": {"channels": ["orderbook_delta"], "market_ticker": m["ticker"]}}))
                ws.settimeout(2); sb = LightBook(m["ticker"]); quiet = 0
                with S.lock: S.book = sb
                while time.time() < m["close"]:
                    try: p = json.loads(ws.recv()); quiet = 0
                    except websocket.WebSocketTimeoutException:
                        quiet += 1
                        if quiet > 10: raise ValueError("quiet")
                        continue
                    with S.lock:
                        if sb.apply(p, time.time()): S.count["book"] += 1; S.errors.pop("book", None); delay = 1.
            finally: ws.close()
        except Exception as e:
            S.fail("book", e)
            with S.lock: S.book = None
            time.sleep(delay); delay = min(30., delay * 2)

def write_rows(rows, now):
    """One complete gzip member per flush, so a crash loses at most the last few seconds."""
    f = DATA / time.strftime("ticks2_%Y%m%d_%H.csv.gz", time.gmtime(now))
    text = "".join(",".join(map(str, r)) + "\n" for r in rows)
    if not f.exists(): text = ",".join(COLS) + "\n" + text
    with open(f, "ab") as h: h.write(gzip.compress(text.encode(), 6))

def sampler():
    buf = []; nxt = time.time() // STEP * STEP + STEP; flushed = time.time()
    while True:
        time.sleep(max(0, nxt - time.time())); now = time.time()
        if now - nxt > STEP: S.late += int((now - nxt) / STEP); nxt = now // STEP * STEP
        nxt += STEP; row = S.row(now); buf.append(row); S.rows += 1
        if FM["engine"]:
            try: FM["engine"].row([str(x) for x in row])
            except Exception as e: S.fail("finalminute", e)
        if FM["early"]:
            try: FM["early"].row([str(x) for x in row])
            except Exception as e: S.fail("early", e)
        if FM["value"]:
            try: FM["value"].row([str(x) for x in row])
            except Exception as e: S.fail("value", e)
        if FM["strong"]:
            try: FM["strong"].row([str(x) for x in row])
            except Exception as e: S.fail("strong", e)
        if now - flushed >= 15 or time.gmtime(now).tm_hour != time.gmtime(flushed).tm_hour:
            try:
                if shutil.disk_usage(DATA).free < 40e6: raise OSError("disk nearly full")
                write_rows(buf, flushed); S.errors.pop("disk", None)
            except Exception as e: S.fail("disk", e)
            buf = []; flushed = now

def outcome(ticker):
    path = "/markets/" + urllib.parse.quote(ticker, safe="")
    with urllib.request.urlopen(urllib.request.Request(KREST + path, headers={"User-Agent": "sentinel-recorder/1", **dict(h.split(": ", 1) for h in signed("/trade-api/v2" + path))}), timeout=8) as r:
        m = json.load(r).get("market", {})
    return m.get("result") if m.get("status") in ("finalized", "settled") else None

def finalminute_loop():
    """Catch up from the saved files once, then collect actual results."""
    replayed = False
    while True:
        try:
            if not replayed: finalminute.replay(FM["store"], DATA); replayed = True
            finalminute.settle(FM["store"], outcome); S.errors.pop("finalminute", None)
        except Exception as e: S.fail("finalminute", e)
        time.sleep(20)

def early_loop():
    """Rebuild 4 hours of price history from the saved files, then go live and collect actual results."""
    while True:
        try:
            if not FM["early"]:
                e = early.Engine(FM["store"]); early.catch_up(e, DATA); FM["early"] = e
            early.settle(FM["store"], outcome); S.errors.pop("early", None)
        except Exception as e: S.fail("early", e)
        time.sleep(20)

def value_loop():
    """Same as early_loop, for the value model. Waits for that one first so two replays never run together."""
    while True:
        try:
            if FM["early"]:
                if not FM["value"]:
                    e = value.Engine(FM["store"]); value.early.catch_up(e, DATA); FM["value"] = e
                value.settle(FM["store"], outcome); S.errors.pop("value", None)
        except Exception as e: S.fail("value", e)
        time.sleep(20)

def strong_loop():
    """Same again for the candle model, which also reads finished Coinbase candles."""
    while True:
        try:
            if FM["value"]:
                e = FM["strong"]
                if not e: e = strong.Engine(FM["store"]); e.refresh(); value.early.catch_up(e, DATA); FM["strong"] = e
                strong.settle(FM["store"], outcome); e.refresh(); S.errors.pop("strong", None)
        except Exception as x: S.fail("strong", x)
        time.sleep(20)

def status():
    now = time.time(); fs = sorted(DATA.glob("ticks2_*.csv.gz"))
    with S.lock:
        return {"recording_only": True, "now": now, "uptime_s": round(now - S.started), "rows": S.rows, "missed_samples": S.late,
                "market": S.market, "book": S.last[1] if S.last else None, "worst_book_lag_s": round(S.worst, 3), "cpu_s": round(time.process_time(), 1), "prices": {k: {"price": v[0], "age_s": round(now - v[1], 2)} for k, v in S.px.items()},
                "updates": dict(S.count), "errors": dict(S.errors), "files": len(fs), "mb": round(sum(f.stat().st_size for f in fs) / 1e6, 2),
                "disk_free_mb": round(shutil.disk_usage(DATA).free / 1e6), "permanent_storage": os.path.ismount(DATA)}

_AN = {"t": 0., "text": ""}; _AN_LOCK = threading.Lock()
def analysis():
    """Read-only: runs analyze.py on the saved hourly files, at most once every 10 minutes."""
    import contextlib, io, analyze
    with _AN_LOCK:
        if time.time() - _AN["t"] > 600 or not _AN["text"]:
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf): analyze.report(analyze.load(str(DATA)))
            except Exception as e: buf.write(f"analysis failed: {type(e).__name__}\n")
            _AN.update(t=time.time(), text=buf.getvalue())
        return _AN["text"]

class Web(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, code, body, kind="application/json", public=False):
        self.send_response(code)
        if public: self.send_header("Access-Control-Allow-Origin", "*"); self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/status"): return self.out(200, json.dumps(status(), indent=1).encode())
        if p == "/healthz": return self.out(200, b"ok", "text/plain")
        if p == "/analysis": return self.out(200, analysis().encode(), "text/plain; charset=utf-8")
        if p == "/finalminute":
            if not FM["store"]: return self.out(503, b"{}", public=True)
            return self.out(200, json.dumps(finalminute.summary(FM["store"], FM["engine"].live)).encode(), public=True)
        if p == "/early":
            if not FM["early"]: return self.out(503, b"{}", public=True)
            return self.out(200, json.dumps(early.summary(FM["store"], FM["early"].live)).encode(), public=True)
        if p == "/value":
            if not FM["value"]: return self.out(503, b"{}", public=True)
            return self.out(200, json.dumps(value.summary(FM["store"], FM["value"].live)).encode(), public=True)
        if p == "/strong":
            if not FM["strong"]: return self.out(503, b"{}", public=True)
            return self.out(200, json.dumps(strong.summary(FM["store"], FM["strong"].live)).encode(), public=True)
        if p == "/auto":
            if not FM["early"]: return self.out(503, b"{}", public=True)
            return self.out(200, json.dumps(autotrader.summary(FM["store"], time.time(), FM["early"].live)).encode(), public=True)
        if p == "/files": return self.out(200, json.dumps([[f.name, f.stat().st_size] for f in sorted(DATA.glob("ticks2_*.csv.gz"))]).encode())
        n = p.removeprefix("/files/")
        if p.startswith("/files/") and re.fullmatch(r"ticks2_\d{8}_\d{2}\.csv\.gz", n) and (DATA / n).exists():
            return self.out(200, (DATA / n).read_bytes(), "application/gzip")
        self.out(404, b"{}")

if __name__ == "__main__":
    try: DATA.mkdir(parents=True, exist_ok=True); (DATA / ".w").touch()
    except OSError: DATA = Path("data"); DATA.mkdir(exist_ok=True); print("No permanent disk yet: using temporary storage", flush=True)
    try: FM["store"] = finalminute.Store(DATA / "finalminute.sqlite3"); FM["engine"] = finalminute.Engine(FM["store"]); threading.Thread(target=finalminute_loop, daemon=True).start(); threading.Thread(target=early_loop, daemon=True).start(); threading.Thread(target=value_loop, daemon=True).start(); threading.Thread(target=strong_loop, daemon=True).start()
    except Exception as e: S.fail("finalminute", e)
    for fn, a in [(market_loop, ()), (book_loop, ()), (sampler, ())] + [(stream, (n,)) for n in ("brti", *URLS)]:
        threading.Thread(target=fn, args=a, daemon=True).start()
    print("Recorder running: records and paper bets only, no orders", flush=True)
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8000"))), Web).serve_forever()
