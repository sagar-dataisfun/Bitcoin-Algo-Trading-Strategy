import base64, json, pathlib, sys, threading, unittest
from urllib.request import urlopen, Request
from urllib.error import HTTPError
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from server import Service,handler,ThreadingHTTPServer

class AuthTests(unittest.TestCase):
    def setUp(self):
        self.service=Service(":memory:")
        self.server=ThreadingHTTPServer(("127.0.0.1",0),handler(self.service,"test-long-password"))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.base=f"http://127.0.0.1:{self.server.server_port}"
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.service.db.close()
    def get(self,path,password=None):
        headers={}
        if password:headers["Authorization"]="Basic "+base64.b64encode(("trader:"+password).encode()).decode()
        with urlopen(Request(self.base+path,headers=headers),timeout=5) as r:return r.read()
    def test_health_without_auth(self):
        self.assertTrue(json.loads(self.get("/health"))["ok"])
    def test_public_read_and_private_admin(self):
        self.assertIn(b'data-view="public"',self.get("/"))
        data=json.loads(self.get("/api/status"))
        self.assertNotIn("chat_id",data["telegram"])
        self.assertNotIn("token_present",data["telegram"])
        self.assertIn(b"time,side,price",self.get("/api/trades.csv"))
        for path in ("/admin","/api/admin/status"):
            with self.assertRaises(HTTPError) as cm:self.get(path)
            self.assertEqual(cm.exception.code,401)
        with self.assertRaises(HTTPError) as cm:self.get("/admin","wrong")
        self.assertEqual(cm.exception.code,401)
        self.assertIn(b"BTC AutoTrader",self.get("/admin","test-long-password"))
    def test_post_requires_auth(self):
        payload=json.dumps({"action":"start"}).encode()
        headers={"Content-Type":"application/json","X-Paper-Trader":"1"}
        with self.assertRaises(HTTPError) as cm:urlopen(Request(self.base+"/api/control",data=payload,headers=headers),timeout=5)
        self.assertEqual(cm.exception.code,401)
        self.assertFalse(self.service.running)
        headers["Authorization"]="Basic "+base64.b64encode(b"trader:test-long-password").decode()
        with urlopen(Request(self.base+"/api/control",data=payload,headers=headers),timeout=5) as r:
            self.assertTrue(json.load(r)["running"])
if __name__=="__main__":unittest.main()
