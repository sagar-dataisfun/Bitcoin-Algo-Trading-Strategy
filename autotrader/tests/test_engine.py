import unittest, tempfile, pathlib, sys, json
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from engine import Settings,Portfolio,indicators,backtest
from server import Service
import market

class EngineTests(unittest.TestCase):
    def test_fee_and_slippage_and_no_duplicate(self):
        p=Portfolio(Settings(capital=1000,allocation=.1,fee=.001,slippage=.001))
        p.step(100,"BUY",1,1)
        p.step(100,"BUY",1,2)
        self.assertEqual(len(p.state["trades"]),1)
        self.assertAlmostEqual(p.state["cash"],900)
        p.step(100,"SELL",1,3)
        self.assertLess(p.summary()["pnl"],0)
        p.step(100,"BUY",1,4)
        self.assertEqual(len(p.state["trades"]),2)
    def test_stop_and_target(self):
        for price,reason in [(90,"Stop loss"),(110,"Take profit")]:
            p=Portfolio(Settings(fee=0,slippage=0))
            p.step(100,"BUY",1,1)
            p.step(price,"HOLD",2,2)
            self.assertEqual(p.state["trades"][-1]["reason"],reason)
            self.assertEqual(p.state["qty"],0)
    def test_drawdown_halt(self):
        p=Portfolio(Settings(allocation=1,fee=0,slippage=0,drawdown=.1))
        p.step(100,"BUY",1,1);p.step(80,"HOLD",2,2);p.step(100,"BUY",3,3)
        self.assertTrue(p.summary()["halted"]);self.assertEqual(p.state["qty"],0)
    def test_backtest(self):
        bars=market.demo("5m",200,now=1700000000000)
        r=backtest(bars,Settings())
        self.assertGreaterEqual(len(r["equity"]),244)
        self.assertGreater(r["summary"]["equity"],0)
        self.assertIn("rsi",indicators(bars))
        json.dumps(r,allow_nan=False)
    def test_bad_config(self):
        for v in [float("nan"),-1,2]:
            with self.assertRaises(ValueError): Settings(allocation=v)
    def test_persistence_and_pause(self):
        with tempfile.TemporaryDirectory() as d:
            path=pathlib.Path(d)/"test.sqlite3"
            s=Service(path);s.reset({"mode":"demo"});s.control("start");s.tick()
            self.assertIsNotNone(s.status()["last_update"])
            s.control("pause");n=len(s.portfolio.state["equity"]);s.tick()
            self.assertEqual(n,len(s.portfolio.state["equity"]))
            s.db.close();r=Service(path)
            self.assertFalse(r.running);self.assertEqual(len(r.portfolio.state["equity"]),n)
            r.db.close()
    def test_live_failure_no_trade(self):
        s=Service(":memory:");s.reset({"mode":"live"});s.control("start")
        with patch("market.live_snapshot",side_effect=OSError("network")): s.tick()
        self.assertEqual(s.status()["summary"]["equity"],1000)
        self.assertIn("no trading",s.status()["status"]);s.db.close()

if __name__=="__main__": unittest.main()
