import sys, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1])); from recorder import LightBook
n = lambda: int(time.time() * 1000)
snap = lambda: {"type": "orderbook_snapshot", "sid": 1, "seq": 1, "sending_ts_ms": n(), "msg": {"market_ticker": "A", "yes_dollars_fp": [["0.4000", "10"], ["0.4500", "7"]], "no_dollars_fp": [["0.5300", "9"]]}}
d = lambda q, side, p, x: {"type": "orderbook_delta", "sid": 1, "seq": q, "sending_ts_ms": n(), "msg": {"market_ticker": "A", "side": side, "price_dollars": p, "delta_fp": x}}
class T(unittest.TestCase):
    def test_book(self):
        b = LightBook("A"); b.apply(snap(), time.time()); self.assertEqual(b.top(), [.45, 7, .47, 9])
        b.apply(d(2, "yes", "0.4500", "-7.00"), time.time()); self.assertEqual(b.top(), [.4, 10, .47, 9])
        b.apply(d(3, "yes", "0.4600", "0.50"), time.time()); self.assertEqual(b.top()[0], .4)   # under one contract is ignored
        b.apply(d(4, "no", "0.6500", "5"), time.time()); self.assertIsNone(b.top())              # crossed for a moment
        with self.assertRaises(ValueError): b.apply(d(6, "yes", "0.4000", "1"), time.time())
    def test_fast_enough(self):
        b = LightBook("A"); b.apply(snap(), time.time()); P = [d(i, "yes", f"0.{10 + i % 30}00", "3") for i in range(2, 50002)]; t = time.process_time()
        for p in P: b.apply(p, time.time())
        self.assertGreater(50000 / (time.process_time() - t), 50000)
if __name__ == "__main__": unittest.main()
