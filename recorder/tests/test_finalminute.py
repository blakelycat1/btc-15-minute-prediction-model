import gzip, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import finalminute as F

CLOSE = F.SINCE + 900
def rows(ask, bid, move=lambda k: 0., price=50010., strike=50000., start=400, stop=20, ticker="KXBTC15M-T"):
    """Recorder rows from `start` to `stop` seconds before the close; the index wobbles by $1."""
    out = []
    for k in range(int((start - stop) / .2)):
        t = CLOSE - start + k * .2; left = CLOSE - t; d = move(left)
        out.append([f"{t:.3f}", ticker, str(strike), str(CLOSE), str(price + (-1) ** (k // 5)), f"{t - .05:.3f}", str(round(bid + d, 4)), "500", str(round(ask + d, 4)), "300", f"{t:.3f}"])
    return out

class FinalMinute(unittest.TestCase):
    def setUp(self): self.d = tempfile.TemporaryDirectory(); self.s = F.Store(Path(self.d.name) / "f.sqlite3")
    def tearDown(self): self.d.cleanup()
    def play(self, r, **k):
        e = F.Engine(self.s, **k)
        for x in r: e.row(x)
        e.finish(); return self.s.run("SELECT * FROM bets ORDER BY delay")
    def test_buys_the_cheap_side_once_inside_the_window(self):
        b = self.play(rows(.60, .59))
        self.assertEqual([(x["delay"], x["side"], x["price"], x["size"]) for x in b], [("0.4", "YES", .6, 300), ("1.0", "YES", .6, 300)])
        self.assertTrue(all(30 < x["left_s"] <= 60 and x["prob"] > .9 for x in b))
    def test_no_side_uses_the_yes_bid(self):
        b = self.play(rows(.41, .40, price=49990.))
        self.assertEqual({(x["side"], x["price"], x["size"]) for x in b}, {("NO", .6, 500)})
    def test_fair_price_or_only_outside_window_means_no_bet(self):
        self.assertEqual(self.play(rows(.999, .998)), [])
        self.assertEqual(self.play(rows(.999, .998, move=lambda left: -.4 if left > 60.5 or left < 29.5 else 0., ticker="B")), [])
    def test_price_running_away_is_not_a_fill(self):
        first = {}
        def move(left):
            if left <= 60: first.setdefault("t", left)
            return 0. if left > 59.7 else .395            # jumps to 99.5c a moment after the first signal
        b = self.play(rows(.60, .59, move=move)); self.assertEqual([x["delay"] for x in b if x["price"] > .61], []); self.assertNotIn("1.0", [x["delay"] for x in b])
    def test_old_markets_and_missing_index_are_ignored(self):
        self.assertEqual(self.play(rows(.60, .59), since=CLOSE), [])
        r = rows(.60, .59)
        for x in r: x[4] = x[5] = ""
        self.assertEqual(self.play(r), [])
    def test_replay_matches_live_and_never_repeats(self):
        r = rows(.60, .59); live = self.play(r); other = F.Store(Path(self.d.name) / "g.sqlite3")
        with gzip.open(Path(self.d.name) / "ticks2_20261223_16.csv.gz", "wt") as h: h.write("t,ticker\n" + "\n".join(",".join(x) for x in r) + "\n")
        os.utime(Path(self.d.name) / "ticks2_20261223_16.csv.gz", (CLOSE, CLOSE))
        F.replay(other, self.d.name, CLOSE + 5); F.replay(other, self.d.name, CLOSE + 5)
        self.assertEqual(other.run("SELECT * FROM bets ORDER BY delay"), live); self.assertEqual(len(other.run("SELECT * FROM markets")), 1)
    def test_only_actual_results_are_scored(self):
        self.play(rows(.60, .59)); self.assertEqual(F.summary(self.s)["books"]["1.0"]["settled"], 0)
        F.settle(self.s, lambda t: None, CLOSE + 60); self.assertEqual(F.summary(self.s)["books"]["1.0"]["settled"], 0)
        F.settle(self.s, lambda t: "no", CLOSE + 60); o = F.summary(self.s)
        self.assertAlmostEqual(o["books"]["1.0"]["avg"], -.6 - F.fee(.6)); self.assertIn("Too early: 1 of 100", o["verdict"])
        F.settle(self.s, lambda t: "yes", CLOSE + 60); self.assertAlmostEqual(F.summary(self.s)["books"]["1.0"]["avg"], -.6 - F.fee(.6))
    def test_no_order_code(self):
        src = "".join((Path(F.__file__).parent / f).read_text() for f in ("finalminute.py", "early.py", "autotrader.py", "recorder.py", "kalshi.py")).lower()
        for bad in ("/portfolio", "create_order", "method=\"post\"", "client_order_id"): self.assertNotIn(bad, src)

if __name__ == "__main__": unittest.main()
