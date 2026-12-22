import unittest, tempfile, time, json
from pathlib import Path
from datetime import datetime,timezone
from unittest.mock import patch
from engine import Bar, asks_from_book, estimate_fill, fee_estimate, settlement_probability, features, decide
from ledger import Ledger
from feeds import parse_market, LiveFeeds, parse_brti_packet, parse_brti_rest, index_auth_headers
from demo import DemoFeeds
from app import Research

class EngineTests(unittest.TestCase):
    def test_probability_monotonic_and_symmetric(self):
        self.assertAlmostEqual(settlement_probability(100,100,300,1),.5)
        self.assertGreater(settlement_probability(101,100,300,1),.5)
        self.assertLess(settlement_probability(99,100,300,1),.5)
        self.assertGreater(settlement_probability(101,100,120,1),settlement_probability(101,100,600,1))
    def test_final_minute_requires_observed_prefix(self):
        self.assertIsNone(settlement_probability(100,100,30,1))
        self.assertIsNone(settlement_probability(100,100,30,1,[100]*29))
        self.assertGreater(settlement_probability(100,100,30,1,[101]*30),.5)
    def test_bid_conversion(self):
        raw={"orderbook_fp":{"yes_dollars":[[".55","12"],[".60","2.5"]],"no_dollars":[[".36","8"]]}}
        b=asks_from_book(raw)
        self.assertEqual(b["yes"],[(.64,8)])
        self.assertEqual(b["no"],[(.4,2),(.45,12)])
    def test_no_book(self):
        self.assertEqual(asks_from_book({}),{"yes":[],"no":[]})
    def test_fee_rounds_up(self):
        self.assertEqual(fee_estimate(.50,1),.02)
        self.assertEqual(fee_estimate(.50,100),1.75)
    def test_fill_depth_budget_and_net_edge(self):
        fill=estimate_fill([(.60,3),(.65,100),(.80,100)],.82,10)
        self.assertIsNotNone(fill)
        self.assertLessEqual(fill["cost"]+fill["fee"],10)
        self.assertGreaterEqual(fill["edge"],.05)
        self.assertGreater(fill["quantity"],3)
        self.assertIsNone(estimate_fill([(.75,100)],.99,10))
        self.assertIsNone(estimate_fill([(.60,100)],.63,10))
        self.assertIsNone(estimate_fill([(.60,100)],.9,0))
        self.assertEqual(estimate_fill([(.4,2)],.9,10)["quantity"],2)
    def test_contiguous_history(self):
        now=180*60+1
        bars=[Bar(i*60,100,101,99,100+i*.01,3) for i in range(180)]
        self.assertEqual(features(bars,102,now,[])["history"],180)
        self.assertEqual(features(bars[:20]+bars[21:],102,now,[])["history"],159)
    def test_strategy_requires_health_and_edge(self):
        f={"history":180,"trend":"yes","breakout":"yes","sweep":"neutral","taker_buy":.75,"volume_ratio":2,"tape_count":20}
        book={"yes":[(.55,25)],"no":[(.47,25)]}
        for healthy in (False,True):
            d=decide(f,.80,book,300,healthy)
            self.assertEqual(d["combined"]["signal"],"YES" if healthy else "WAIT")
        for t in [30,900]:
            self.assertEqual(decide(f,.8,book,t,True)["combined"]["signal"],"WAIT")
        self.assertEqual(decide(f,.55,book,300,True)["combined"]["signal"],"WAIT")
    def test_market_parser(self):
        now=1800000430
        iso=lambda ts:datetime.fromtimestamp(ts,timezone.utc).isoformat()
        m=dict(ticker="KXBTC15M-TEST",status="active",open_time=iso(now-430),close_time=iso(now+470),floor_strike=65000,market_type="binary")
        self.assertEqual(parse_market(m,now)["strike"],65000)
        self.assertIsNone(parse_market(dict(m,floor_strike=None),now))
        self.assertIsNone(parse_market(dict(m,status="finalized"),now))
    def test_proxy_and_official_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=LiveFeeds(Ledger(Path(tmp)/"test.db"))
            self.assertEqual(f.snapshot()["source"],"Coinbase spot proxy")
            self.assertFalse(f.snapshot()["healthy"])
    def test_brti_required_does_not_fall_back_to_spot(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict("os.environ",{},clear=True):
            f=LiveFeeds(Ledger(Path(tmp)/"test.db"),require_brti=True)
            now=time.time()
            f.venue={"coinbase":{"price":65000,"ts":now-1},"kraken":{"price":65000,"ts":now-1}}
            s=f.snapshot()
            self.assertEqual(s["spot"],65000)
            self.assertEqual(s["source"],"CF BRTI unavailable")
            self.assertIsNone(s["model_price"])
            self.assertFalse(s["healthy"])
    def test_official_brti_packet_and_window(self):
        now=1800000000.5
        packet={"type":"cfbenchmarks_value","msg":{"index_id":"BRTI","data":json.dumps({"type":"value","id":"BRTI","time":1800000000000,"value":"68000.12"}),
            "avg_60s_data":{"value":"67999.55","window_size":60,"window_start_ts_ms":1799999940000,"window_end_ts_exclusive":1800000000000},
            "last_60s_windowed_average_15min":{"value":"68001.25","window_size":14,"window_start_ts_ms":1799999986000,"window_end_ts_exclusive":1800000000000}}}
        parsed=parse_brti_packet(packet,now)
        self.assertEqual(parsed["value"],68000.12)
        self.assertEqual(parsed["rolling"]["count"],60)
        self.assertEqual(parsed["quarter"]["value"],68001.25)
        self.assertIsNone(parse_brti_packet(packet,now+10))
        self.assertIsNone(parse_brti_packet(packet,now-1))
        self.assertGreater(settlement_probability(100,100,30,1,known_window={"value":101,"count":30}),.5)
        self.assertIsNone(settlement_probability(100,100,30,1,known_window={"value":101,"count":0}))
    def test_ed25519_and_rsa_handshake_signature(self):
        import base64
        from cryptography.hazmat.primitives import serialization,hashes
        from cryptography.hazmat.primitives.asymmetric import rsa,ed25519,padding
        for key in (ed25519.Ed25519PrivateKey.generate(),rsa.generate_private_key(public_exponent=65537,key_size=2048)):
            pem=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
            headers=index_auth_headers("test-key-id",pem,123)
            signature=base64.b64decode(headers[2].split(": ",1)[1]);message=b"123GET/trade-api/ws/v2"
            if isinstance(key,ed25519.Ed25519PrivateKey): key.public_key().verify(signature,message)
            else: key.public_key().verify(signature,message,padding.PSS(mgf=padding.MGF1(hashes.SHA256()),salt_length=padding.PSS.DIGEST_LENGTH),hashes.SHA256())
            path="/trade-api/v2/markets/KXBTC15M-TEST/orderbook"
            signature=base64.b64decode(index_auth_headers("test-key-id",pem,123,path)[2].split(": ",1)[1]);message=("123GET"+path).encode()
            if isinstance(key,ed25519.Ed25519PrivateKey): key.public_key().verify(signature,message)
            else: key.public_key().verify(signature,message,padding.PSS(mgf=padding.MGF1(hashes.SHA256()),salt_length=padding.PSS.DIGEST_LENGTH),hashes.SHA256())
            with self.assertRaises(ValueError): index_auth_headers("test-key-id",pem,123,"/trade-api/v2/portfolio/orders")
    def test_passthrough_uses_only_actual_official_second_ticks(self):
        last=1800000000000
        payload=[{"time":last-i*1000,"value":str(68000+i)} for i in range(61)]
        result=parse_brti_rest({"data":{"payload":payload}},last/1000+.5)
        self.assertEqual(result["value"],68000)
        self.assertEqual(result["transport"],"REST")
        self.assertEqual(result["rolling"]["count"],60)
        self.assertAlmostEqual(result["rolling"]["value"],68030.5)
        self.assertEqual(result["quarter"]["count"],60)
        result=parse_brti_rest({"data":{"payload":payload[:20]+payload[21:]}},last/1000+.5)
        self.assertEqual(result["rolling"]["count"],59)
        self.assertIsNone(parse_brti_rest({"data":{"payload":payload}},last/1000+5))

class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.db=Ledger(Path(self.dir.name)/"paper.db")
    def tearDown(self): self.dir.cleanup()
    def test_settlement_duplicate_and_mode_isolation(self):
        fill=estimate_fill([(.50,200)],.8,10)
        args=("demo","combined","m","yes",100,200,fill,.8,"Synthetic")
        self.assertTrue(self.db.insert(*args))
        self.assertFalse(self.db.insert(*args))
        a=self.db.account("demo","combined")
        self.assertEqual(a["open"],1)
        self.assertLess(a["available"],500)
        self.db.settle("demo","m","yes",199)
        self.assertEqual(self.db.account("demo","combined")["open"],1)
        self.db.settle("demo","m","yes",200)
        done=self.db.account("demo","combined")
        self.assertEqual(done["closed"],1)
        self.assertAlmostEqual(done["pnl"],fill["quantity"]-fill["cost"]-fill["fee"],places=2)
        self.db.settle("demo","m","no",201)
        self.assertEqual(self.db.account("demo","combined"),done)
        self.assertEqual(self.db.account("live","combined")["closed"],0)
        self.assertTrue("probability" in self.db.export("trades","demo"))
    def test_full_paper_lifecycle_mocked_feed(self):
        # Deterministic controlled data: trigger signal, wait a second, then observe new quote.
        feed=DemoFeeds()
        r=Research(feed,self.db,"demo")
        f={"history":180,"trend":"yes","breakout":"yes","sweep":"neutral","taker_buy":.75,
           "volume_ratio":2,"tape_count":20,"sigma_min":20}
        with patch("app.features",return_value=f),patch("app.settlement_probability",return_value=.86):
            s=feed.snapshot(); s["book"]={"yes":[(.55,100)],"no":[(.47,100)]}
            s["remaining"]=300
            s["market"]["close"]=s["now"]+300
            with patch.object(feed,"snapshot",return_value=s):
                r.tick()
                self.assertEqual(r.get()["reports"]["combined"]["signal"],"CHECKING FILL")
                for pending in r.pending.values(): pending["wall"]-=1.5
                r.tick()
                self.assertEqual(self.db.account("demo","combined")["open"],1)
                r.tick()
                self.assertEqual(self.db.account("demo","combined")["open"],1)
                self.db.settle("demo",s["market"]["ticker"],"yes",s["market"]["close"])
                self.assertEqual(self.db.account("demo","combined")["closed"],1)

if __name__=="__main__": unittest.main()
