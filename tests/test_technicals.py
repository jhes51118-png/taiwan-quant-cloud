import unittest

import numpy as np
import pandas as pd
from twquant.technicals import bands_and_oscillators, compare_base100, screen_filter, screen_statistics, wilder_rsi


class TechnicalTests(unittest.TestCase):
    def test_rsi_extremes_and_warmup(self):
        self.assertTrue(wilder_rsi(pd.Series(range(30))).iloc[:14].isna().all())
        self.assertEqual(wilder_rsi(pd.Series(range(30))).iloc[-1],100)
        self.assertEqual(wilder_rsi(pd.Series(list(range(30))[::-1])).iloc[-1],0)
        self.assertEqual(wilder_rsi(pd.Series([5]*30)).iloc[-1],50)
        x=pd.Series([5,7,6,8,7,7])
        r=wilder_rsi(x,n=3)
        self.assertAlmostEqual(r.iloc[3],80)
        self.assertAlmostEqual(r.iloc[4],100-(100/(1+(4/3*2/3)/(1/3*2/3+1/3))))

    def test_compare_intersection_and_base(self):
        h=pd.DataFrame({"trade_date":["1","2","3","2","3"],"code":["X","X","X","Y","Y"],"close":[5,6,9,20,30]})
        out=compare_base100(h,["X","Y"])
        self.assertEqual(list(out.index),["2","3"])
        self.assertEqual(out.iloc[0].tolist(),[100,100])
        self.assertEqual(out.iloc[-1].tolist(),[150,150])
        self.assertTrue(compare_base100(h,["X","missing"]).empty)

    def test_statistics_without_lookahead(self):
        f=pd.DataFrame({"source":"TWSE/OpenAPI","code":"2330","trade_date":pd.date_range("2026-01-01",periods=22),
                        "close":range(1,23),"volume_shares":[100]*21+[400]})
        s=screen_statistics(f)
        self.assertEqual(s.rsi14.iloc[0],100)
        self.assertEqual(s.volume_ratio.iloc[0],4)
        self.assertTrue(s.breakout20.iloc[0])
        self.assertEqual(len(screen_filter(s,"RSI ≤ 30")),0)
        self.assertEqual(len(screen_filter(s,"創近 20 筆收盤新高",volume_floor=4)),1)
        self.assertEqual(len(screen_filter(s,"不限",volume_floor=4.01)),0)
        f=f.rename(columns={"trade_date":"date"})
        osc=bands_and_oscillators(f)
        self.assertAlmostEqual(osc.band_upper.iloc[-1], np.mean(np.arange(3,23))+2*np.std(np.arange(3,23)))
        self.assertTrue(osc.signal.isna().all())


if __name__ == "__main__":
    unittest.main()
