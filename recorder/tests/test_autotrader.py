import datetime, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import autotrader as A, early as E, finalminute as F

at = lambda d, h, m=0: datetime.datetime(2026, 12, d, h, m, tzinfo=A.NY).timestamp()
def fill(d, h, won, price=.5, side="YES", m=0): return {"ticker": f"T{d}-{h}-{m}", "filled": at(d, h, m), "side": side, "price": price, "minutes": 12, "result": None if won is None else (side if won else {"YES": "NO", "NO": "YES"}[side]).lower()}

class Auto(unittest.TestCase):
    def test_ten_percent_of_the_current_balance(self):
        a = A.account([fill(24, 9, True), fill(24, 10, False), fill(24, 11, True, .3, "NO")], .10, at(24, 12))
        self.assertEqual([b["contracts"] for b in a["recent"][::-1]], [20, 22, 33]); self.assertEqual([b["balance"] for b in a["recent"][::-1]], [110, 99, 122.1]); self.assertTrue(all(b["cost"] <= 11.01 for b in a["recent"]))
    def test_three_losses_end_the_day_even_with_wins_between(self):
        f = [fill(24, 9, False), fill(24, 10, True), fill(24, 11, False), fill(24, 12, False), fill(24, 13, True), fill(24, 14, True)]
        a = A.account(f, .10, at(24, 15)); self.assertEqual((a["bets"], a["skipped"], a["status"], a["today"]["lost"]), (4, 2, "DONE FOR TODAY", 3))
    def test_new_york_midnight_resets_the_count(self):
        f = [fill(24, 20, False), fill(24, 21, False), fill(24, 22, False), fill(24, 23, True, m=59), fill(25, 0, True, m=1)]
        a = A.account(f, .10, at(25, 1)); self.assertEqual((a["bets"], a["skipped"], a["status"]), (4, 1, "TRADING")); self.assertEqual(a["today"], {"bets": 1, "won": 1, "lost": 0, "pnl": 7.0})
    def test_pending_result_is_not_counted(self):
        a = A.account([fill(24, 9, None)], .10, at(24, 9, 5)); self.assertEqual((a["balance"], a["bets"], a["settled"]), (100, 1, 0))
    def test_stops_when_it_cannot_afford_one_contract(self):
        a = A.account([fill(20 + i // 3, 9 + i % 3, False, .9) for i in range(24)] + [fill(29, 9, True, .9)], .5, at(29, 10)); self.assertGreaterEqual(a["balance"], 0); self.assertGreater(a["skipped"], 0)
    def test_reads_only_filled_orders_after_the_start(self):
        with tempfile.TemporaryDirectory() as d:
            s = F.Store(Path(d) / "a.sqlite3"); E.Engine(s); c = A.SINCE
            for k, (close, filled) in enumerate(((c, c - 700), (c + 900, None), (c + 1800, c + 1000))):
                s.run("INSERT INTO early_orders VALUES(?,?,?,12,'YES',.6,.5,.5,100,?)", (f"M{k}", close, close - 720, filled)); s.run("INSERT INTO early_markets VALUES(?,?,5,'yes')", (f"M{k}", close))
            o = A.summary(s, c + 1900); self.assertEqual((o["main"]["bets"], o["main"]["balance"], o["small"]["balance"]), (1, 110, 103))

if __name__ == "__main__": unittest.main()
