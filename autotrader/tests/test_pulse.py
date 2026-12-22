import unittest
from unittest.mock import patch
import tempfile
import os
import time
from engine import Settings, Candle, Portfolio, signal
from server import Service
from market import Snapshot


class PulseTests(unittest.TestCase):
    def test_repeat_and_protection(self):
        s=Service(":memory:")
        self.addCleanup(s.db.close)
        s.reset({"settings":{"strategy":"pulse"}})
        bars=[Candle(j*300000,100,101,99,100,1) for j in range(100)]
        snap=Snapshot(bars,bars[-1],100)
        s.control("start")
        _,i=signal(bars,"pulse")
        self.assertEqual(sum(w for _,w,_ in i["factors"]),100)
        i["book_share"]=.6
        with patch("market.live_snapshot",return_value=snap),patch("market.inr_rate",return_value=(90,1,"test")),patch.object(s,"depth",return_value={}),patch("server.signal",return_value=("BUY",i)) as decide:
            s.tick()
            s.tick()
            self.assertEqual(decide.call_count,1)
            self.assertEqual(s.status()["summary"]["fills"],1)
            with patch("market.live_snapshot",return_value=Snapshot(bars,bars[-1],95)):
                s.tick()
            s.tick()
            self.assertEqual(s.status()["summary"]["fills"],2)
            self.assertEqual(s.status()["summary"]["qty"],0)
            self.assertEqual(s.db.execute("select count(*) from published").fetchone()[0],2)

    def test_recovery_pause_and_conflict(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,PAPER_CHECKPOINT_HOST="test",PAPER_FIVE_MINUTE="1"),patch("server.Checkpoint") as remote:
            remote.return_value.read.return_value=None
            a=Service(d+"/a")
            self.assertTrue(a.running)
            a.control("pause")
            remote.return_value.read.return_value=remote.return_value.write.call_args.args[0]
            b=Service(d+"/b")
            self.assertFalse(b.running)
            self.assertEqual(b.settings.strategy,"pulse")
            remote.return_value.write.side_effect=OSError()
            b.control("start")
            self.assertFalse(b.running)
            self.assertTrue(b.storage_error)
            a.db.close()
            b.db.close()

    def test_trailing_stop(self):
        p=Portfolio(Settings(strategy="pulse"))
        i=dict(atr=.25,friction=.003,suggested_stop=.02,suggested_target=.04)
        p.step(100,"BUY",1,1,parameters=i)
        p.step(102,"HOLD",2,2,parameters=i)
        self.assertGreater(p.barriers()[0],101)
        p.step(101,"HOLD",3,3)
        self.assertEqual(p.summary()["qty"],0)
