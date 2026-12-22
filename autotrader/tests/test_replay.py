import unittest, pathlib, sys, tempfile
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from engine import Settings, signal
from server import Service
import market

class ReplayTests(unittest.TestCase):
    def test_preview_and_causal_replay(self):
        bars=market.demo("4h",250,now=1700000000000)
        with patch("server.load_csv",return_value=bars):
            s=Service(":memory:")
            s.reset({"mode":"history","settings":{"strategy":"notebook"}})
            self.assertEqual(s.status()["mode"],"history")
            self.assertEqual(s.status()["price"],bars[99].close*90)
            self.assertEqual(len(s.status()["candles"]),100)
            self.assertFalse(s.status()["running"])
            self.assertEqual(s.status()["trades"],[])
            s.control("start")
            s.tick()
            r=s.status()
            self.assertEqual(r["replay"]["cursor"],101)
            self.assertEqual(r["signal_time"],bars[99].time)
            self.assertEqual(r["market_time"],bars[100].time)
            self.assertEqual(r["price"],bars[100].close*90)
            self.assertEqual(r["decision"],signal(bars[:100],"notebook")[0])
            self.assertTrue(any(e["kind"]=="SIGNAL" for e in r["events"]))
            self.assertTrue(any(e["kind"] in ("TRADE","HOLD") for e in r["events"]))
            s.control("pause")
            s.tick()
            self.assertEqual(s.status()["replay"]["cursor"],101)
            s.db.close()
    def test_history_missing_does_not_disable_live(self):
        with patch("server.load_csv",side_effect=OSError("missing CSV")):
            s=Service(":memory:")
            self.assertEqual(s.mode,"live")
            self.assertTrue(any(e["kind"]=="ERROR" for e in s.status()["events"]))
            s.db.close()
    def test_notebook_signal_valid(self):
        cfg=Settings(strategy="notebook")
        bars=market.demo("4h",200,now=1700000000000)
        self.assertIn(signal(bars,cfg.strategy)[0],("BUY","SELL","HOLD"))

if __name__=="__main__":unittest.main()
