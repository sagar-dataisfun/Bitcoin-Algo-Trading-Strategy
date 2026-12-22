import io,json,pathlib,sys,unittest,os
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import market,alerts
from server import Service

class IntelTests(unittest.TestCase):
    def test_futures(self):
        with patch('market.deribit',return_value={'mark_price':101,'index_price':100,'open_interest':120,'funding_8h':.0001}):
            x=market.futures_metrics()
            self.assertAlmostEqual(x['basis_pct'],1)
            self.assertEqual(x['funding_8h'],.0001)
    def test_option_ratios(self):
        rows=[dict(instrument_name='BTC-TEST-100-C',volume=2,open_interest=4,mark_iv=80),
              dict(instrument_name='BTC-TEST-100-P',volume=3,open_interest=2,mark_iv=90)]
        with patch('market.deribit',side_effect=[rows,dict(mark_iv=81,greeks=dict(delta=.5))]):
            x=market.options_metrics()
            self.assertEqual(x['put_call_volume'],1.5)
            self.assertEqual(x['put_call_oi'],.5)
            self.assertEqual(x['greeks']['delta'],.5)
    def test_pairs(self):
        with patch.dict(os.environ,TELEGRAM_BOT_TOKEN='',TELEGRAM_CHAT_ID=''):
            s=Service(':memory:')
        self.addCleanup(s.db.close)
        a=s.alerts
        token='123:'+('a'*30)
        with patch('alerts.urlopen',return_value=io.BytesIO(b'{"ok":true,"result":{"username":"DesiBTCautotraderbot"}}')):
            r=a.prepare(token)
        self.assertTrue(r['link'].endswith(r['command'].split()[1]))
        self.assertFalse(a.enabled)
        self.assertNotIn(token,json.dumps(a.status()))
        code=r['command']
        data={'result':[{'message':{'text':code,'chat':{'id':42,'type':'private'},'from':{'id':42}}}]}
        with patch('alerts.urlopen',return_value=io.BytesIO(json.dumps(data).encode())):
            self.assertEqual(a.identify(''),{'chatId':'42'})
        self.assertTrue(a.enabled)
        self.assertFalse(a.persistent)
