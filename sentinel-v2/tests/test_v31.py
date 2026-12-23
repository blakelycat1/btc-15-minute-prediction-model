import unittest,math,json
import v3,v31
from replay_v31 import score
class V31Tests(unittest.TestCase):
    def test_student5_cdf(self):
        self.assertAlmostEqual(v31.student5_cdf(0),.5)
        self.assertAlmostEqual(v31.student5_cdf(2.015048),.95,places=5)   # t(5) 95th percentile
        self.assertAlmostEqual(v31.student5_cdf(-1)+v31.student5_cdf(1),1)
    def test_matches_v3_volatility_only_above_switch(self):
        for cur in (44990,45000,45030):
            a=v3.forecast(cur,45000,600,2.5,0.);b=v31.forecast(cur,45000,600,2.5)
            self.assertAlmostEqual(a,b,places=12)
    def test_fat_tails_late(self):
        n=v3.forecast(45030,45000,180,2.5,0.);t=v31.forecast(45030,45000,180,2.5)
        self.assertNotEqual(round(n,6),round(t,6));self.assertGreater(t,.5)
    def test_prefix_recovered_from_detail(self):
        prefix={"count":30,"value":45010.};m=v3.forecast(45020,45000,30,2.,0.,prefix)
        exp=(45010*30+45020*30+(.3*1.5+.2*.5)*30*31/2)/60
        d={"strike":45000,"models":{"remaining":30,"current":45020,"sigma_second":2.,"prefix_count":30,"expected_settlement":exp,"drift":1.5,"flow_drift":.5}}
        self.assertAlmostEqual(v31.from_v3_detail(d),v31.forecast(45020,45000,30,2.,prefix),places=9)
    def test_replay_scores_each_market_once(self):
        d={"v3":.6,"market":.55,"strike":45000,"models":{"remaining":300,"current":45010,"sigma_second":2.}}
        rows=[{"ticker":"A","horizon":"360","created":str(i),"detail":json.dumps(d),"result":"yes"} for i in (1,2)]
        r=score(rows)[360];self.assertEqual(r["markets"],1);self.assertGreater(r["acc_v31"],.5)
if __name__=="__main__":unittest.main()
