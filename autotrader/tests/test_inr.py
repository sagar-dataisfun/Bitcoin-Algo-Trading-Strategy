import pathlib,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from engine import Candle,Portfolio,Settings,mark_bar
from server import Service
import market

class INRTests(unittest.TestCase):
    def test_both_barriers(self):
        p=Portfolio(Settings(slippage=0,fee=0))
        p.step(100,'BUY',1,1)
        mark_bar(p,Candle(2,100,110,90,105,1),1)
        self.assertEqual(p.state['trades'][-1]['reason'],'Stop loss')
        self.assertEqual(p.state['trades'][-1]['price'],98)
    def test_missing_fx(self):
        s=Service(':memory:')
        s.control('start')
        snap=market.Snapshot(market.demo(),market.demo()[-1],60000)
        with patch('market.live_snapshot',return_value=snap),patch('market.inr_rate',side_effect=ValueError('No INR')):
            s.tick()
        self.assertTrue(s.status()['feed_stale'])
        self.assertFalse(s.status()['trades'])
        s.db.close()
    def test_conversion(self):
        c=market.convert(Candle(2,10,12,5,7,0.5),90)
        self.assertEqual(c,Candle(2,900,1080,450,630,0.5))
