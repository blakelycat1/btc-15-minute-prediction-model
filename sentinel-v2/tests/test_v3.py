import unittest,time,tempfile,json
from pathlib import Path
from unittest.mock import Mock,patch
from threading import Event
from fastfeeds import parse_fast_index,parse_trade_packet,FastFeeds
from v3 import brti_vol,drift_from_ticks,forecast,model,V3Ledger,V3Research,MODE,quotes
from replay_scores import scores
class V3Tests(unittest.TestCase):
    def test_fast_index_integrity(self):
        now=1800000000.5;ts=1800000000300
        p={"type":"cfbenchmarks_value_5hz","msg":{"index_id":"BRTI","source_ts_ms":ts,"value_usd":"68000.12","data":json.dumps({"id":"BRTI","type":"value","time":ts,"value":"68000.12"})}}
        self.assertAlmostEqual(parse_fast_index(p,now)[1],68000.12)
        self.assertIsNone(parse_fast_index(p,now+10))
        p["msg"]["value_usd"]="70000"
        self.assertIsNone(parse_fast_index(p,now))
    def test_public_trade_sides(self):
        c={"type":"match","product_id":"BTC-USD","trade_id":17,"time":"2026-12-22T16:00:00Z","price":"45000","size":"0.1","side":"sell"}
        k={"channel":"trade","type":"update","data":[{"symbol":"BTC/USD","trade_id":18,"timestamp":"2026-12-22T16:00:00Z","price":45000,"qty":.1,"side":"sell"}]}
        self.assertEqual(parse_trade_packet("coinbase",c)[0][4],"buy")
        self.assertEqual(parse_trade_packet("kraken",k)[0][4],"sell")
    def test_tape_gap_forces_warmup(self):
        f=FastFeeds(Event());now=1797955200.1
        p={"type":"match","product_id":"BTC-USD","trade_id":17,"time":"2026-12-22T16:00:00Z","price":"45000","size":"0.1","side":"sell"}
        f.ingest("coinbase",p,now)
        self.assertTrue(f.snapshot(now)["venues"]["coinbase"]["warming"])
        f.ingest("coinbase",{**p,"trade_id":20},now+1)
        self.assertEqual(len(f.tape["coinbase"]),1)
        self.assertGreaterEqual(f.ready_after["coinbase"],now+75)
    def test_official_vol_uses_only_adjacent_actual_ticks(self):
        now=1800000000.5
        pts=[(now-i-.5,45000+(-1)**i) for i in range(150)]
        self.assertIsNotNone(brti_vol(pts,now))
        self.assertIsNone(brti_vol(pts[::2],now))
    def test_forecast_final_requires_prefix_and_is_monotone(self):
        self.assertIsNone(forecast(45020,45000,30,1))
        self.assertGreater(forecast(45020,45000,30,1,prefix={"count":30,"value":45015}),.5)
        self.assertLess(forecast(44980,45000,300,2),.5)
        self.assertGreater(forecast(45020,45000,300,2),.5)
    def test_forecast_without_optional_book_or_tape(self):
        now=time.time();s={"now":now,"market":{"ticker":"A","strike":45000,"close":now+180},"index":45020,"index_age":.1,"index_timestamp":int(now),"market_check_age":1,"errors":{},"book":{},"book_time":0,"book_healthy":False,"book_transport":"REST"}
        with tempfile.TemporaryDirectory() as d:
            l=V3Ledger(Path(d)/"v3.db");base=Mock();base.feed.research_wake=Event();base.feed.snapshot.return_value=s;base.get.return_value={}
            r=V3Research(base,l)
            for i in range(150,0,-1):r.index_ticks.append((int(now)-i,45020+(-1)**i))
            fast={"venues":{},"tape_healthy":False,"fast_index":None,"fast_ticks":[],"errors":{}}
            with patch.object(r.fast,"snapshot",return_value=fast):r.tick();r.tick()
            self.assertEqual(l.forecast_counts()["total"],1)
            self.assertEqual(l.recent_forecasts()[0]["horizon"],180)
            self.assertEqual(r.state["prediction"],"YES")
            self.assertEqual(l.recent("trades",MODE),[])
            l.grade("A","yes",now+180)
            self.assertEqual(l.scoring()["180"]["accuracy"],1.)
            self.assertEqual(l.scoring()["180"]["n"],0)
            self.assertEqual(l.forecast_counts()["graded"],1)
            s["index_age"]=4
            with patch.object(r.fast,"snapshot",return_value=fast):r.tick()
            self.assertFalse(r.state["healthy"]);self.assertIsNone(r.state["model"]["ensemble"])
    def test_paired_scoring_actual_final_only(self):
        with tempfile.TemporaryDirectory() as d:
            l=V3Ledger(Path(d)/"v3.db")
            detail={"v2":.7,"v3":.8,"market":.6}
            self.assertTrue(l.forecast("T",45,1,60,detail))
            self.assertFalse(l.forecast("T",45,2,60,detail))
            self.assertEqual(l.scoring(),{})
            l.grade("T","yes",59);self.assertEqual(l.scoring(),{})
            l.grade("T","yes",60)
            self.assertAlmostEqual(l.scoring()["45"]["v3"],.04)
            self.assertAlmostEqual(l.scoring()["45"]["v2"],.09)
    def test_replay_excludes_duplicates_and_unsettled(self):
        d=json.dumps({"v2":.5,"v3":.8,"market":.6})
        r={"ticker":"T","horizon":"45","created":"1","detail":d,"result":"yes"}
        self.assertEqual(scores([r,r,{**r,"ticker":"U","result":""}])[45]["n"],1)
    def test_quotes_record_executable_ask_size_and_fee(self):
        q=quotes({"yes":[(.63,100),(.64,5)],"no":[(.38,7)]})
        self.assertEqual((q["yes"]["ask"],q["yes"]["size"],q["no"]["ask"]),(.63,100,.38))
        self.assertAlmostEqual(q["yes"]["fee"],.0164,places=4)
        self.assertIsNone(quotes({}))
    def test_component_scores_count_each_market_once(self):
        with tempfile.TemporaryDirectory() as d:
            l=V3Ledger(Path(d)/"v3.db")
            m=lambda p:{"market":.5,"models":{"volatility_only":p,"momentum":p,"microstructure":p,"ensemble":p}}
            for h in (720,540,360):l.forecast("A",h,1,60,m(.9))
            l.forecast("B",720,1,60,m(.9));l.forecast("C",720,1,60,{**m(.9),"market":None})
            for t,r in (("A","yes"),("B","no"),("C","no")):l.grade(t,r,60)
            s=l.component_scores()
            self.assertEqual(s["markets"],2)
            self.assertAlmostEqual(s["brier"]["ensemble"],(.01+.81)/2)
            self.assertAlmostEqual(s["brier"]["market"],.25)
    def test_history_survives_reopen(self):
        with tempfile.TemporaryDirectory() as d:
            V3Ledger(Path(d)/"v3.db").forecast("A",720,1,60,{"v3":.6})
            self.assertEqual(V3Ledger(Path(d)/"v3.db").forecast_counts()["total"],1)
if __name__=="__main__":unittest.main()
