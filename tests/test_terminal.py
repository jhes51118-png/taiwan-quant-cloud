from __future__ import annotations
import sqlite3
import unittest

import pandas as pd
from twquant.terminal import chart_frame, csv_bytes, market_rows, select_market


class TerminalTests(unittest.TestCase):
    def test_markets_use_separate_latest_sessions_without_private_data(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript("""
            CREATE TABLE securities (code TEXT,name TEXT,source TEXT);
            CREATE TABLE prices (code TEXT, source TEXT, trade_date TEXT, close REAL, volume_shares INT, turnover_twd REAL);
            INSERT INTO securities VALUES ('2330','台積電','TWSE/OpenAPI'),('6488','環球晶','TPEX/OpenAPI');
            INSERT INTO prices VALUES ('2330','TWSE/OpenAPI','2026-12-18',105,100,10500),
              ('2330','TWSE/OpenAPI','2026-12-15',100,100,10000),
              ('6488','TPEX/OpenAPI','2026-12-21',90,100,9000),
              ('6488','TPEX/OpenAPI','2026-12-15',100,100,10000),
              ('2222','TWSE/OpenAPI','2026-12-18',250,100,25000),
              ('0000','FinMind/private','2026-12-22',100,100,10000);
            """)
            rows, dates = market_rows(db)
        self.assertEqual(dates, {"上市":"2026-12-18", "上櫃":"2026-12-21"})
        self.assertEqual(set(rows.code), {"2330","6488","2222"})
        self.assertAlmostEqual(rows.loc[rows.code.eq("2330"),"change"].iloc[0], 5)
        self.assertTrue(pd.isna(rows.loc[rows.code.eq("2222"),"change"].iloc[0]))
        self.assertEqual(select_market(rows, query="台積", direction="上漲").code.tolist(), ["2330"])
        self.assertEqual(select_market(rows, market="上市", min_price=200).code.tolist(), ["2222"])

    def test_chart_keeps_ma_warmup_before_window(self):
        df = pd.DataFrame({"date":pd.date_range("2026-01-01",periods=25),"close":range(25)})
        f = chart_frame(df,2,[20])
        self.assertEqual(len(f),2)
        self.assertAlmostEqual(f.iloc[-1].MA20,14.5)

    def test_csv_preserves_bom_and_defuses_text_formula(self):
        text=csv_bytes(pd.DataFrame({"名稱":["=example","台積電"]})).decode("utf-8-sig")
        self.assertIn("'=example",text)
        self.assertIn("台積電",text)


if __name__ == "__main__":
    unittest.main()
