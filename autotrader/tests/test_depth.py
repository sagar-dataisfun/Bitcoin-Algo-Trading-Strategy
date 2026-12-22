import pathlib,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from engine import Settings,Portfolio,signal
from server import explain
import market

class DepthTests(unittest.TestCase):
    def test_book(self):
        with patch('market.get',return_value={'pair':{'bids':[[98,2],[99,1]],'asks':[[101,2],[100,1]]}}):
            book=market.order_book()
            self.assertEqual(book['bids'][0],[99,1])
            self.assertEqual(book['asks'][0],[100,1])
        with patch('market.get',return_value={'pair':{'bids':[[101,2]],'asks':[[100,1]]}}):
            with self.assertRaises(ValueError):market.order_book()

    def test_sizing(self):
        p=Portfolio(Settings(strategy='guarded',capital=100000,stop=.05,drawdown=.01))
        self.assertLess(p.entry_budget(100000),4000)
        self.assertLess(p.entry_budget(99500),2000)
        p.step(5000000,'BUY',1,1)
        self.assertTrue(p.state['qty']>0)
        p.step(5100000,'SELL',2,2)
        self.assertEqual(len(p.state['trades']),2)

    def test_rules(self):
        bars=market.demo()
        for rule in ('guarded','recovery'):
            action,i=signal(bars,rule)
            self.assertTrue(explain(rule,i,bars[-1].close))
