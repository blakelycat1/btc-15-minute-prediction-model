import gzip, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import early as E, finalminute as F

BASE = E.SINCE - 6 * 3600
def tape(markets=26, last_quote=lambda left: (.50, .51), last_gap=0., tick=30.):
    """One row every 10 s. Earlier markets only build volatility (their quotes are too extreme to trade).
    In the final market the price stays `last_gap` dollars above the strike, so the right odds never change."""
    out = []
    for m in range(markets):
        op = BASE + m * 900; final = m == markets - 1; strike = 50000. - (last_gap if final else 0.)
        for k in range(90):
            t = op + k * 10 + .1; px = 50000. + (0 if final else tick * ((k // 6) % 2)); bid, ask = last_quote(op + 900 - t) if final else (.02, .03)
            out.append([f"{t:.3f}", f"M{m}", str(strike), str(op + 900), "", "", str(bid), "700", str(ask), "900", "", str(px), f"{t:.3f}"])
    return out, op + 900

class Early(unittest.TestCase):
    def setUp(self): self.d = tempfile.TemporaryDirectory(); self.s = F.Store(Path(self.d.name) / "e.sqlite3")
    def tearDown(self): self.d.cleanup()
    def play(self, rows, since=E.SINCE):
        e = E.Engine(self.s, since)
        for r in rows: e.row(r)
        self.e = e; e.finish(); return self.s.run("SELECT * FROM early_orders")
    def test_fair_price_means_no_order(self):
        r, _ = tape(); self.assertEqual(self.play(r), []); self.assertGreaterEqual(len(self.s.run("SELECT * FROM early_markets")), 1)
    def test_cheap_yes_rests_at_the_bid_and_needs_the_ask_to_come_down(self):
        r, c = tape(last_quote=lambda left: (.50, .51), last_gap=20.); o = self.play(r)[-1]
        self.assertEqual((o["side"], o["price"], o["minutes"], o["size"], o["filled"]), ("YES", .5, 14, 700, None)); self.assertGreater(o["prob"], .545)
    def test_fill_only_inside_sixty_seconds(self):
        for lo, hi, want in ((790, 820, True), (700, 770, False)):
            self.s = F.Store(Path(self.d.name) / f"x{lo}.sqlite3")
            r, c = tape(last_quote=lambda left: (.48, .50) if lo < left < hi else (.50, .51), last_gap=20.); o = self.play(r)[-1]
            self.assertEqual(o["minutes"], 14); self.assertEqual(o["filled"] is not None, want)
    def test_cheap_no_side(self):
        r, c = tape(last_gap=-20., last_quote=lambda left: (.51, .52) if left < 820 else (.50, .51)); o = self.play(r)[-1]
        self.assertEqual((o["side"], o["price"], o["size"]), ("NO", .49, 900)); self.assertIsNotNone(o["filled"])
    def test_one_order_per_market_and_old_markets_never_count(self):
        r, c = tape(last_gap=20.); self.assertEqual(len(self.play(r)), 1); self.play(r); self.assertEqual(len(self.s.run("SELECT * FROM early_orders")), 1)
        self.assertEqual(self.s.run("SELECT * FROM early_orders WHERE close<=?", (E.SINCE,)), [])
    def test_needs_history(self):
        r, c = tape(markets=5, last_gap=20.); self.assertEqual(self.play(r, since=0), []); self.assertEqual(self.s.run("SELECT * FROM early_markets"), [])
    def test_restart_from_files_matches_live(self):
        r, c = tape(last_gap=20., last_quote=lambda left: (.48, .50) if 790 < left < 820 else (.50, .51)); live = self.play(r); other = F.Store(Path(self.d.name) / "o.sqlite3")
        f = Path(self.d.name) / "ticks2_20261223_17.csv.gz"
        with gzip.open(f, "wt") as h: h.write("t,ticker\n" + "\n".join(",".join(x) for x in r) + "\n")
        os.utime(f, (c, c)); e = E.Engine(other); E.catch_up(e, self.d.name, c + 5); e.finish(); self.assertEqual(other.run("SELECT * FROM early_orders"), live)
    def test_scored_on_actual_results_without_fee(self):
        r, c = tape(last_gap=20., last_quote=lambda left: (.48, .50) if 790 < left < 820 else (.50, .51)); self.play(r)
        self.assertEqual(E.summary(self.s)["book"]["settled"], 0); E.settle(self.s, lambda t: "yes", c + 60)
        o = E.summary(self.s); self.assertEqual((o["book"]["settled"], o["book"]["avg"]), (1, .5)); self.assertIn("1 of 1,200", o["verdict"])

if __name__ == "__main__": unittest.main()
