import datetime, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import autotrader as A, early as E, finalminute as F
OLD = {"stop_until": float("inf")}        # the 3-loss rule as it ran before it was removed

at = lambda d, h, m=0, s=0: datetime.datetime(2026, 12, d, h, m, s, tzinfo=A.NY).timestamp()
def bet(d, h, won, price=.5, side="YES", m=2, kind="early", size=10**6):
    """Early: filled m minutes into the hour's first market. Final: bought 45 s before that market closes."""
    close = at(d, h, 0) + (m // 15 + 1) * 900
    return {"ticker": f"T{d}-{h}-{m // 15}", "kind": kind, "t": at(d, h, m) if kind == "early" else close - 45, "close": close, "side": side, "price": price, "size": size, "minutes": 12,
            "result": None if won is None else (side if won else {"YES": "NO", "NO": "YES"}[side]).lower()}

class Auto(unittest.TestCase):
    def test_ten_percent_of_the_current_balance(self):
        a = A.account([bet(24, 9, True), bet(24, 10, False), bet(24, 11, True, .3, "NO")], .10, at(24, 12))
        self.assertEqual([b["contracts"] for b in a["recent"][::-1]], [20, 22, 33]); self.assertEqual([b["balance"] for b in a["recent"][::-1]], [110, 99, 122.1]); self.assertTrue(all(b["cost"] <= 11.01 for b in a["recent"]))
    def test_main_account_drops_to_three_percent_without_changing_past_bets(self):
        c = A.SMALLER_FROM; mk = lambda t: {**bet(24, 9, True), "ticker": f"S{t}", "t": t, "close": t + 600}
        a = A.account([mk(c - 900), mk(c)], A.PLANS["main"], c + 700); self.assertEqual([b["contracts"] for b in a["recent"][::-1]], [20, 6]); self.assertEqual((a["share"], a["balance"], a["next_bet"]), (.03, 113, 3.39))
    def test_three_losses_end_the_day_even_with_wins_between(self):
        f = [bet(24, 9, False), bet(24, 10, True), bet(24, 11, False, kind="final"), bet(24, 12, False), bet(24, 13, True), bet(24, 14, True, kind="final")]
        a = A.account(f, .10, at(24, 15), **OLD); self.assertEqual((a["bets"], a["skipped"], a["status"], a["today"]["lost"]), (4, 2, "DONE FOR TODAY", 3))
    def test_new_york_midnight_resets_the_count(self):
        f = [bet(24, 20, False), bet(24, 21, False), bet(24, 22, False), bet(24, 23, True, m=47), bet(25, 0, True, m=1)]
        a = A.account(f, .10, at(25, 1), **OLD); self.assertEqual((a["bets"], a["skipped"], a["status"]), (4, 1, "TRADING")); self.assertEqual(a["today"], {"bets": 1, "won": 1, "lost": 0, "pnl": 7.0})
    def test_no_daily_stop_after_it_was_removed(self):
        a = A.account([bet(24, h, False) for h in range(6, 14)], .10, at(24, 15)); self.assertEqual((a["bets"], a["skipped"], a["today"]["lost"], a["status"]), (8, 0, 8, "TRADING")); self.assertGreater(a["balance"], 0)
    def test_bets_skipped_before_the_removal_stay_skipped(self):
        f = [bet(23, 12, False), bet(23, 13, False), bet(23, 14, False), bet(23, 15, True), bet(23, 16, True)]; self.assertEqual(A.STOP_UNTIL, at(23, 16))
        a = A.account(f, .10, at(23, 17)); self.assertEqual((a["bets"], a["skipped"], a["won"], a["status"]), (4, 1, 1, "TRADING")); self.assertEqual(A.account(f[:4], .10, at(23, 15, 30))["status"], "DONE FOR TODAY")
    def test_pending_result_is_not_counted(self):
        a = A.account([bet(24, 9, None)], .10, at(24, 9, 5)); self.assertEqual((a["balance"], a["bets"], a["settled"], len(a["open"])), (100, 1, 0, 1))
        self.assertEqual(A.account([bet(24, 9, None)], .10, at(24, 9, 16))["open"], [])
    def test_stops_when_it_cannot_afford_one_contract(self):
        a = A.account([bet(20 + i // 3, 9 + i % 3, False, .9) for i in range(24)] + [bet(29, 9, True, .9)], .5, at(29, 10)); self.assertGreaterEqual(a["balance"], 0); self.assertGreater(a["skipped"], 0)
    def test_both_signals_in_one_market_use_the_balance_before_either_settles(self):
        a = A.account([bet(24, 9, True), bet(24, 9, False, .4, "NO", kind="final")], .10, at(24, 10)); e, f = a["recent"][::-1]
        self.assertEqual((e["contracts"], f["contracts"]), (20, 23)); self.assertLessEqual(f["cost"], 10); self.assertEqual(a["balance"], round(100 + 10 - f["cost"], 2)); self.assertEqual((a["by"]["early"]["won"], a["by"]["final"]["won"], a["by"]["final"]["bets"]), (1, 0, 1))
    def test_an_open_bet_counts_as_a_possible_third_loss(self):
        two = [bet(24, 7, False), bet(24, 8, False)]
        for won in (True, False, None): a = A.account(two + [bet(24, 9, won), bet(24, 9, False, kind="final")], .10, at(24, 10), **OLD); self.assertEqual((a["bets"], a["skipped"]), (3, 1)); self.assertLessEqual(a["today"]["lost"], 3)
        a = A.account(two + [bet(24, 9, True), bet(24, 10, True, kind="final")], .10, at(24, 11), **OLD); self.assertEqual(a["bets"], 4)
    def test_final_minute_pays_the_fee_and_only_buys_what_was_for_sale(self):
        self.assertEqual(A.cost(10, .5, "final"), 5.18); self.assertEqual(A.cost(10, .5, "early"), 5); self.assertEqual(A.cost(10, .978, "final"), 9.80)
        self.assertEqual(A.contracts(10, .5, "final", 10**6), 19); self.assertEqual(A.contracts(10, .5, "final", 7), 7); self.assertEqual(A.contracts(10, .5, "final", None), 0); self.assertEqual(A.contracts(10, .5, "early", 7), 20)
        a = A.account([bet(24, 9, True, .989, kind="final")], .10, at(24, 10)); self.assertEqual((a["recent"][0]["contracts"], a["recent"][0]["cost"], a["balance"]), (10, 9.90, 100.10))
    def test_order_of_input_does_not_matter(self):
        f = [bet(24, h, h % 3 > 0, kind=k) for h in range(6, 14) for k in A.KINDS]; self.assertEqual(A.account(f, .1, at(24, 15)), A.account(f[::-1], .1, at(24, 15)))
    def test_reads_only_filled_orders_and_one_second_bets_after_each_start(self):
        with tempfile.TemporaryDirectory() as d:
            s = F.Store(Path(d) / "a.sqlite3"); E.Engine(s); c = A.SINCE["early"]
            for k, (close, filled) in enumerate(((c, c - 700), (c + 900, None), (c + 1800, c + 1000))):
                s.run("INSERT INTO early_orders VALUES(?,?,?,12,'YES',.6,.5,.5,100,?)", (f"M{k}", close, close - 720, filled)); s.run("INSERT INTO early_markets VALUES(?,?,5,'yes')", (f"M{k}", close))
            o = A.summary(s, c + 1900); self.assertEqual((o["main"]["bets"], o["main"]["balance"], o["small"]["balance"]), (1, 110, 103))
            c = A.SINCE["final"]
            for k, close in enumerate((c, c + 900, c + 1800, c + 90000)):      # only the second is after the start and before the switch-off
                s.run("INSERT INTO markets VALUES(?,?,150,3,'no')", (f"N{k}", close))
                for delay in F.DELAYS: s.run("INSERT INTO bets VALUES(?,?,?,?,45,'NO',.7,.5,.5,500,.0175)", (f"N{k}", delay, close, close - 45))
            self.assertEqual(A.FINAL_UNTIL, c + 900); o = A.summary(s, c + 90100)["main"]; self.assertEqual((o["by"]["early"]["bets"], o["by"]["final"]["bets"]), (1, 1)); self.assertGreater(o["balance"], 119)

if __name__ == "__main__": unittest.main()
