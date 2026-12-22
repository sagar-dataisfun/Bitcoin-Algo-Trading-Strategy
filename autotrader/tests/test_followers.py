import pathlib,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from server import Service

def update(uid,cmd,n,kind='private'):
    return dict(update_id=n,message={'chat':{'id':uid,'type':kind},'from':{'id':uid},'text':cmd})

class FollowersTests(unittest.TestCase):
    def test_subscribe_and_unsubscribe(self):
        s=Service(':memory:')
        self.addCleanup(s.db.close)
        f=s.followers
        f.update([update(1,'/start',1),update(2,'/start',2),update(3,'/start',3,'group')])
        self.assertEqual(s.db.execute('select chat from subscribers order by chat').fetchall(),[('1',),('2',)])
        f.update([update(1,'/stop',4)])
        self.assertEqual(s.db.execute('select chat from subscribers').fetchall(),[('2',)])
        self.assertEqual(f.offset,5)
    def test_alert_delivery(self):
        s=Service(':memory:')
        self.addCleanup(s.db.close)
        f=s.followers
        s.alerts.token='dummy';s.alerts.verified=True
        f.update([update(123,'/start',1)])
        f.record('Public PAPER BUY')
        def call(method,payload):
            if method=='getUpdates':return []
            self.assertEqual(payload['chat_id'],'123')
            self.assertIn('Public PAPER BUY',payload['text'])
            self.assertIn('Public simulation',payload['text'])
            return {}
        with patch.object(f,'call',side_effect=call):
            f.cycle()
        self.assertTrue(f.ready)
        self.assertGreater(s.db.execute('select cursor from subscribers').fetchone()[0],0)
