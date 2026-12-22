import unittest, pathlib, sys, threading, json
from urllib.request import urlopen, Request
from urllib.error import HTTPError
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from server import Service,handler,ThreadingHTTPServer

class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.service=Service(":memory:")
        self.server=ThreadingHTTPServer(("127.0.0.1",0),handler(self.service))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.base=f"http://127.0.0.1:{self.server.server_port}"
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.service.db.close()
    def get(self,path):
        with urlopen(self.base+path,timeout=10) as r:return r.read()
    def post(self,path,data,header=True):
        headers={"Content-Type":"application/json"}
        if header:headers["X-Paper-Trader"]="1"
        req=Request(self.base+path,data=json.dumps(data).encode(),headers=headers)
        with urlopen(req,timeout=10) as r:return json.loads(r.read())
    def test_dashboard_and_controls(self):
        self.assertIn(b"BTC AutoTrader",self.get("/"))
        self.assertTrue(json.loads(self.get("/health"))["paper_only"])
        self.post("/api/reset",{"mode":"demo"})
        self.assertTrue(self.post("/api/control",{"action":"start"})["running"])
        self.service.tick()
        self.assertIsNotNone(json.loads(self.get("/api/status"))["last_update"])
        self.assertGreater(self.post("/api/backtest",{"mode":"demo"})["summary"]["equity"],0)
        self.assertIn(b"time,side,price",self.get("/api/trades.csv"))
        self.assertFalse(self.post("/api/control",{"action":"pause"})["running"])
        self.assertEqual(self.post("/api/reset",{"settings":{"capital":500}})["summary"]["cash"],500)
    def test_reject_unmarked_post(self):
        with self.assertRaises(HTTPError) as cm:self.post("/api/control",{"action":"start"},False)
        self.assertEqual(cm.exception.code,403)
        self.assertFalse(self.service.running)

if __name__=="__main__":unittest.main()
