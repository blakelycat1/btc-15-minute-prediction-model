import math, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parent))
import autotrader as A, early, finalminute as F, strong as T, value as V
from test_value import tape
C = T.SINCE + 7200
def flat(end, n=T.KEEP + 60): return {k: ((50030., 50000., 50000. + 30 * (k % 2))) for k in range(end - n, end)}

class Strong(unittest.TestCase):
    def setUp(self): self.d = tempfile.TemporaryDirectory(); self.s = F.Store(Path(self.d.name) / "s.sqlite3"); self.fits = T.FITS
    def tearDown(self): T.FITS = self.fits; self.d.cleanup()
    def play(self, close=C, gap=120., official=True, quote=lambda l: (.50, .51)):
        e = T.Engine(self.s)
        if official: e.official = flat(int(close - 900) // 60)
        for r in tape(close, quote, gap=gap): e.row(r)
        e.finish(); self.e = e; return self.s.run("SELECT * FROM strong_bets WHERE ticker='M25'")
    def test_buys_one_second_later_in_its_own_table(self):
        T.FITS = [(0, .0, {"g_range": 1.})]; o = self.play(); self.assertEqual((len(o), o[0]["side"], o[0]["price"], o[0]["minutes"]), (1, "YES", .51, 14))
        V.Engine(self.s); self.assertEqual(self.s.run("SELECT * FROM value_bets"), [])
    def test_needs_three_cents(self):
        for extra, want in ((.0249, 0), (.0311, 1)):
            self.s = F.Store(Path(self.d.name) / f"{want}.sqlite3"); T.FITS = [(0, .005 + F.fee(.51) + extra, {"m": 0.})]; self.assertEqual(len(self.play()), want)
    def test_no_candle_history_means_no_bet_and_no_count(self):
        T.FITS = [(0, .2, {"m": 0.})]; e = T.Engine(self.s); e.bars = lambda end: None
        for r in tape(C, lambda l: (.50, .51)): e.row(r)
        e.finish(); self.assertEqual(self.s.run("SELECT * FROM strong_markets"), [])
    def test_newest_minute_falls_back_to_own_recording(self):
        self.play(); self.assertNotIn(int(C - 840) // 60 - 1, self.e.official); self.assertIsNotNone(self.e.bars(int(C - 840) // 60))
    def test_later_weights_apply_only_to_later_markets(self):
        T.FITS = [(0, .0, {"m": 0.}), (C + 1, .2, {"m": 0.})]; self.assertEqual(self.play(), []); self.s = F.Store(Path(self.d.name) / "l.sqlite3"); T.FITS = [(0, .0, {"m": 0.}), (C - 1, .2, {"m": 0.})]; self.assertEqual(len(self.play()), 1)
    def test_markets_before_the_start_never_count(self): T.FITS = [(0, .2, {"m": 0.})]; self.assertEqual(self.play(T.SINCE), [])
    def test_refresh_keeps_old_candles_when_a_later_request_fails(self):
        e = T.Engine(self.s); now = 60. * 30000000; e.refresh(now, lambda n, m: flat(int(n // 60), m)); n = len(e.official); self.assertEqual(n, T.KEEP)
        with self.assertRaises(OSError): e.refresh(now + 60, lambda *a: (_ for _ in ()).throw(OSError()))
        self.assertEqual(len(e.official), n); asked = []; e.refresh(now + 60, lambda n, m: asked.append(m) or {}); self.assertEqual(asked, [10])
    def test_result_and_does_not_feed_the_auto_trader(self):
        T.FITS = [(0, .2, {"m": 0.})]; self.play(); T.settle(self.s, lambda t: "yes", C + 60); b = T.summary(self.s); self.assertEqual((b["book"]["won"], b["target"]), (1, 1400)); self.assertAlmostEqual(b["book"]["avg"], .49 - F.fee(.51), places=4)
        early.Engine(self.s); V.Engine(self.s); self.assertEqual(A.summary(self.s, C + 60)["main"]["bets"], 0)

if __name__ == "__main__": unittest.main()
