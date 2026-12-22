import unittest,pathlib,sys
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import market
from engine import Candle
from server import Service

class LiveTests(unittest.TestCase):
    def make_snapshot(self):
        now=1700000000000
        step=300_000
        end=(now//step)*step
        rows=[]
        for j in range(101):
            t=end-(100-j)*step
            close=100+j
            rows.append([t//1000,str(close-1),str(close+2),str(close-2),str(close),str(close),10,3])
        with patch("market.get",return_value={"XBTUSDT":rows,"last":end//1000}),patch("market.time.time",return_value=now/1000):
            return market.live_snapshot("5m")
    def test_ohlc_forming_excluded_from_signal(self):
        snapshot=self.make_snapshot()
        self.assertEqual(len(snapshot.completed),100)
        self.assertEqual(snapshot.price,200)
        self.assertEqual(snapshot.completed[-1].close,199)
        self.assertEqual(snapshot.forming.close,200)
    def test_default_live_preview_and_trade_chart_marker(self):
        snapshot=self.make_snapshot()
        s=Service(":memory:")
        self.assertEqual(s.mode,"live")
        with patch("market.live_snapshot",return_value=snapshot), patch("market.inr_rate",return_value=(92,1,"test")):
            s.tick()
            before=s.status()
            self.assertFalse(before["running"])
            self.assertEqual(before["price"],18400)
            self.assertTrue(before["candles"][-1]["forming"])
            self.assertEqual(before["signal_time"],snapshot.completed[-1].time)
            self.assertFalse(before["trades"])
            s.control("start");s.tick()
            after=s.status()
            self.assertEqual(after["trades"][-1]["side"],"BUY")
            self.assertEqual(after["trades"][-1]["candle_time"],snapshot.forming.time)
            self.assertTrue(any(e["kind"]=="TRADE" for e in after["events"]))
            s.control("pause")
        s.db.close()
if __name__=="__main__":unittest.main()
