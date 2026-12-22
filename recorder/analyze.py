"""Does Kalshi react late to BTC moves, and would the delay survive the spread and fees?
usage: analyze.py FOLDER"""
import csv, glob, gzip, io, sys
import numpy as np
from math import erf, sqrt
cdf = np.vectorize(lambda x: .5 * (1 + erf(x / sqrt(2))))
STEP = .2; LAGS = np.arange(0, 51)                      # 0 to 10 seconds
def load(folder):
    n = lambda R, k: np.array([float(r[k]) if r[k] not in ("", None) else np.nan for r in R]); parts = []
    for f in sorted(glob.glob(folder + "/ticks2_*.csv.gz")):      # one hour at a time keeps memory small
        R = list(csv.DictReader(io.TextIOWrapper(gzip.open(f))))
        if R: parts.append({**{k: n(R, k) for k in R[0] if k != "ticker"}, "ticker": np.array([r["ticker"] for r in R], dtype="U40")})
    D = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    for k in ("brti", "coinbase", "krakenf", "cbfut"): D[k][~(D["t"] - D[k + "_t"] < 5)] = np.nan   # stale is missing, never carried
    return D
def segments(D):
    cut = np.where((D["ticker"][1:] != D["ticker"][:-1]) | (np.diff(D["t"]) > .5))[0] + 1
    for ix in np.split(np.arange(len(D["t"])), cut):
        if D["ticker"][ix[0]] and len(ix) > 300: yield ix
def events(D, src, size=3e-4, gap=50):
    """Moves of at least `size` in one second, at least ten seconds apart, 1 to 14 minutes before the close."""
    for ix in segments(D):
        p = D[src][ix]; r = np.full(len(p), np.nan); r[5:] = np.log(p[5:] / p[:-5]); last = -10**9
        for j in np.where(np.abs(r) >= size)[0]:
            if j - last < gap or j + 51 >= len(ix) or j < 10: continue
            if 60 < D["close"][ix[j]] - D["t"][ix[j]] < 840: last = j; yield ix, j, np.sign(r[j])
def report(D):
    m = (D["yes_bid"] + D["yes_ask"]) / 2; bid, ask = D["yes_bid"], D["yes_ask"]
    print(f"samples {len(m)}, markets {len(set(D['ticker']) - {''})}, coverage " + ", ".join(f"{k} {np.mean(~np.isnan(D[k])):.0%}" for k in ("brti", "yes_ask", "coinbase", "krakenf", "cbfut")))
    out = {}
    for src in ("coinbase", "krakenf", "cbfut", "brti"):
        for tgt, x in (("brti", np.log(D["brti"])), ("kalshi", m)):
            if tgt == src: continue
            C = np.array([s * (x[ix[j] + LAGS] - x[ix[j] - 5]) for ix, j, s in events(D, src)])
            if len(C) < 20: continue
            c = np.nanmean(C, 0); half = LAGS[np.argmax(c >= c[-1] / 2)] * STEP if c[-1] > 0 else float("nan")
            out[src, tgt] = half; print(f"{src:9s} move -> {tgt:6s} n={len(C):5d} done at 0s/1s/2s/5s: " + "/".join(f"{c[k] / c[-1]:.0%}" for k in (0, 5, 10, 25)) + f"  half by {half:.1f}s")
    print("\nTaker test: buy the side of the move, get the price shown after a delay, mark at the opposite quote 10s later, both fees paid")
    fee = lambda p: .07 * p * (1 - p)
    for src in ("coinbase", "krakenf", "cbfut", "brti"):
        for d in (1, 3, 5):                                # 0.2, 0.6, 1.0 seconds
            P, days = [], []
            for ix, j, s in events(D, src):
                a, b = ix[j + d], ix[j + 50]
                e, x = (ask[a], bid[b]) if s > 0 else (1 - bid[a], 1 - ask[b])
                if .03 < e < .97 and x == x: P.append(x - e - fee(e) - fee(x)); days.append(D["ticker"][a])
            if len(P) >= 20:
                P = np.array(P); u, g = np.unique(days, return_inverse=True); rng = np.random.default_rng(1); w = rng.multinomial(len(u), np.ones(len(u)) / len(u), 2000)
                b = (w @ np.bincount(g, P)) / np.maximum(w @ np.bincount(g), 1); out[src, "pnl", d] = P.mean()
                print(f"  {src:9s} delay {d * STEP:.1f}s n={len(P):5d} avg {P.mean() * 100:+.2f}c per contract [{np.quantile(b, .025) * 100:+.2f}, {np.quantile(b, .975) * 100:+.2f}]")
    return out
if __name__ == "__main__": report(load(sys.argv[1]))
