import os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parent))
import autotrader as A, finalminute as F, value as V

def tape(close, quote, markets=26, gap=0., tick=30., size=700):
    """Row every 0.5 s in the last market, every 10 s before it. Earlier quotes are too extreme to trade."""
    out = []; base = close - markets * 900
    for m in range(markets):
        op = base + m * 900; final = m == markets - 1; step = .5 if final else 10; strike = 50000. - (gap if final else 0.)
        for k in range(int(900 / step)):
            t = op + k * step + .1; px = 50000. + (0 if final else tick * ((int(k * step) // 60) % 2)); bid, ask = quote(op + 900 - t) if final else (.02, .03)
            out.append([f"{t:.3f}", f"M{m}", str(strike), str(op + 900), "", "", str(bid), str(size), str(ask), str(size), "", str(px), f"{t:.3f}"])
    return out

class Value(unittest.TestCase):
    C = V.SINCE + 7200
    def setUp(self): self.d = tempfile.TemporaryDirectory(); self.s = F.Store(Path(self.d.name) / "v.sqlite3")
    def tearDown(self): self.d.cleanup()
    def play(self, rows, close=None):
        e = V.Engine(self.s)
        for r in rows: e.row(r)
        e.finish(); return self.s.run("SELECT * FROM value_bets WHERE ticker='M25'")
    def test_signal_needs_two_cents_after_spread_and_fee(self):
        need = .005 + F.fee(.51) + .02
        self.assertIsNone(V.signal(.50, .51, need - .0005)); self.assertEqual(V.signal(.50, .51, need + .0005)[0], "YES")
        need = .005 + F.fee(.50) + .02; self.assertIsNone(V.signal(.50, .51, -need + .0005)); self.assertEqual(V.signal(.50, .51, -need - .0005)[0], "NO")
    def test_unknown_inputs_are_neutral(self): self.assertAlmostEqual(V.error(.5, .5), V.BASE)
    def test_buys_at_the_ask_one_second_later_and_once(self):
        o = self.play(tape(self.C, lambda l: (.50, .51), gap=120.)); self.assertEqual(len(o), 1); o = o[0]
        self.assertEqual((o["side"], o["price"], o["size"], o["minutes"]), ("YES", .51, 700, 14)); self.assertAlmostEqual(o["close"] - o["t"], 839, delta=.7); self.assertGreater(o["expected"], .02)
    def test_other_side(self):
        o = self.play(tape(self.C, lambda l: (.50, .51), gap=-120.))[0]; self.assertEqual((o["side"], o["price"]), ("NO", .5))
    def test_missed_when_the_price_runs_away(self):
        o = self.play(tape(self.C, lambda l: (.50, .51) if l > 839.6 else (.80, .81), gap=120.)); self.assertTrue(all(b["price"] > .7 and b["minutes"] < 14 for b in o))
    def test_no_bet_at_extreme_prices(self): self.assertEqual(self.play(tape(self.C, lambda l: (.95, .96), gap=120.)), [])
    def test_markets_before_the_start_never_count(self):
        self.play(tape(V.SINCE, lambda l: (.50, .51), gap=120.)); self.assertEqual(self.s.run("SELECT * FROM value_bets"), []); self.assertEqual(self.s.run("SELECT * FROM value_markets"), [])
    def test_result_after_fee_and_feeds_the_auto_trader(self):
        self.play(tape(self.C, lambda l: (.50, .51), gap=120.)); V.settle(self.s, lambda t: "yes", self.C + 60); b = V.summary(self.s)["book"]
        self.assertEqual((b["settled"], b["won"]), (1, 1)); self.assertAlmostEqual(b["avg"], 1 - .51 - F.fee(.51), places=4)
        import early; early.Engine(self.s); a = A.summary(self.s, self.C + 60)["main"]
        self.assertEqual((a["by"]["value"]["bets"], a["recent"][0]["contracts"]), (1, 18)); self.assertLessEqual(a["recent"][0]["cost"], 10); self.assertEqual(a["share"], .10)
    def test_old_orders_stop_feeding_the_auto_trader(self):
        import early; early.Engine(self.s)
        for i, c in enumerate((A.EARLY_UNTIL, A.EARLY_UNTIL + 900)): self.s.run("INSERT INTO early_orders VALUES(?,?,?,12,'YES',.6,.5,.5,100,?)", (f"E{i}", c, c - 720, c - 700))
        self.assertEqual([x["ticker"] for x in A.signals(self.s)], ["E0"])

if __name__ == "__main__": unittest.main()
