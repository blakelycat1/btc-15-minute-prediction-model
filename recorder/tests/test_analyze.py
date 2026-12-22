"""Simulated markets with a known Kalshi delay: the analysis must find it, and find nothing when there is none."""
import sys, unittest, contextlib, io
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parents[1])); import analyze
def make(delay_s, seed=1, markets=60, spread=.02):
    r = np.random.default_rng(seed); n = 4500; T = []; k = int(delay_s / .2)
    D = {c: [] for c in ("t", "close", "strike", "brti", "coinbase", "krakenf", "cbfut", "yes_bid", "yes_ask")}
    for q in range(markets):
        t = 1.8e9 + 900 * q + .2 * np.arange(n); jump = (r.random(n) < 1 / 300) * r.choice([-1, 1], n) * r.uniform(4e-4, 9e-4, n)
        p = 9e4 * np.exp(np.cumsum(r.standard_normal(n) * 1e-5 + jump)); left = np.maximum(t[0] + 900 - t, 1)
        fair = analyze.cdf(np.log(p / p[0]) / (9e-5 * np.sqrt(left))); fair = np.r_[np.full(k, fair[0]), fair[:n - k]] if k else fair
        for c in ("brti", "coinbase", "krakenf", "cbfut"): D[c].append(p)
        D["t"].append(t); D["close"].append(np.full(n, t[0] + 900)); D["strike"].append(np.full(n, p[0]))
        D["yes_bid"].append(np.clip(fair - spread / 2, .01, .97)); D["yes_ask"].append(np.clip(fair + spread / 2, .03, .99)); T += [f"M{q}"] * n
    D = {c: np.concatenate(v) for c, v in D.items()}; D["ticker"] = np.array(T); return D
def run(D):
    with contextlib.redirect_stdout(io.StringIO()): return analyze.report(D)
class T(unittest.TestCase):
    def test_finds_one_second_delay(self):
        o = run(make(1.)); self.assertAlmostEqual(o["coinbase", "kalshi"], .8, delta=.35); self.assertGreater(o["coinbase", "pnl", 1], 0)
    def test_no_delay_means_no_profit(self):
        o = run(make(0.)); self.assertLessEqual(o["coinbase", "kalshi"], .2)
        for d in (1, 3, 5): self.assertLess(o["coinbase", "pnl", d], 0)
    def test_profit_disappears_when_we_are_slower(self):
        self.assertLess(run(make(.4))["coinbase", "pnl", 5], 0)
if __name__ == "__main__": unittest.main()
