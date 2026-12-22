import pathlib,sys,unittest,time
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from engine import Portfolio, Settings,signal
import market
from server import Service

class AdaptiveTests(unittest.TestCase):
    def test_adaptive_stops_and_targets_saved(self):
        c=Settings(strategy='adaptive',capital=100000,stop=.05,target=.06,drawdown=.01)
        p=Portfolio(c);p.step(100,'BUY',1,1,parameters={'suggested_stop':.01,'suggested_target':.02})
        a,b=p.barriers()
        self.assertAlmostEqual(a,p.state['entry']*.99)
        p.step(b,'HOLD',2,2)
        self.assertGreater(p.summary()['realized'],0)
    def test_cost_gate(self):
        c=Settings(strategy='adaptive',fee=.05,slippage=.05)
        decision,i=signal(market.demo(),c.strategy,c)
        self.assertFalse(i['cost_ok'])
        self.assertNotEqual(decision,'BUY')
    def test_snapshot_recovery(self):
        s=Service(':memory:');t=Service(':memory:')
        self.addCleanup(s.db.close);self.addCleanup(t.db.close)
        s.portfolio.step(5000000,'BUY',300000,600000)
        s.portfolio.state['trades'][0]['candle_time']=600000
        snap=s.status();snap['price']=5000000
        t.restore_ledger(snap)
        self.assertAlmostEqual(t.portfolio.state['qty'],s.portfolio.state['qty'])
        self.assertAlmostEqual(t.portfolio.summary()['equity'],s.portfolio.summary()['equity'])
        with self.assertRaises(ValueError):t.restore_ledger(snap)
