import io, json, os, pathlib, sys, unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from server import Service
import market


class AlertsTests(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, TELEGRAM_BOT_TOKEN='dummy', TELEGRAM_CHAT_ID='123'):
            self.s = Service(':memory:')
        self.addCleanup(self.s.db.close)

    @patch('alerts.urlopen')
    def test_trade_order_and_retry(self, send):
        s = self.s
        s.control('start')
        bars = market.demo()
        snap = market.Snapshot(bars,bars[-1],60000)
        with patch('market.live_snapshot',return_value=snap), patch('market.inr_rate',return_value=(90,0,'test')):
            for side in ('BUY','HOLD','SELL'):
                with patch('server.signal',return_value=(side,dict(prior26=1,span_b=2,tenkan=3,kijun=4,rsi=50))):
                    s.tick()
        self.assertEqual(s.alerts.status()['pending'],2)
        send.side_effect=[TimeoutError('dummy'),io.BytesIO(b'{"ok":true}'),io.BytesIO(b'{"ok":true}')]
        for _ in range(3):
            s.alerts.deliver()
        self.assertNotIn('dummy',json.dumps(s.status()))
        self.assertEqual(s.alerts.status()['pending'],0)
        bodies=[json.loads(c.args[0].data) for c in send.call_args_list]
        self.assertEqual(bodies[0],bodies[1])
        self.assertIn('PAPER BUY',bodies[0]['text'])
        self.assertIn('Realized P&L',bodies[2]['text'])
        self.assertEqual(bodies[2]['chat_id'],'123')

    @patch('alerts.urlopen')
    def test_private_only(self, send):
        import alerts
        with patch.dict(os.environ, TELEGRAM_BOT_TOKEN='', TELEGRAM_CHAT_ID='-123'):
            a = alerts.Alerts(self.s)
        self.assertFalse(a.enabled)
        cmd = a.challenge()['command']
        def reply(kind):
            return io.BytesIO(json.dumps({'result':[{'message':{'text':cmd,'chat':{'id':123,'type':kind},'from':{'id':123}}}]}).encode())
        send.side_effect=[reply('group'),reply('private')]
        with self.assertRaises(ValueError): a.identify('test')
        self.assertEqual(a.identify('test'),{'chatId':'123'})
        with self.assertRaises(ValueError): a.identify('test')
