"""Local, single-user paper-trading dashboard, worker and JSON API."""
import argparse, base64, binascii, csv, hmac, io, json, os, sqlite3, threading, time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from engine import Portfolio, Settings, signal, backtest
import market

ROOT=Path(__file__).resolve().parent

class Service:
    def __init__(self, path):
        self.lock=threading.RLock()
        self.db=sqlite3.connect(path,check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS session (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)")
        row=self.db.execute("SELECT data FROM session WHERE id=1").fetchone()
        saved=json.loads(row[0]) if row else {}
        self.settings=Settings(**saved.get("settings",{}))
        self.portfolio=Portfolio(self.settings,saved.get("portfolio"))
        self.mode=saved.get("mode","demo")
        self.interval=saved.get("interval","5m")
        self.running=False # Explicit start after every process restart.
        self.generation=0
        self.market_status="Paused"
        self.error=None
        self.last_update=None
        self.decision="HOLD"
        self.indicators={}
        self.candles=[]
        self.stop_event=threading.Event()
    def save(self):
        data=dict(settings=asdict(self.settings),portfolio=self.portfolio.state,mode=self.mode,interval=self.interval)
        self.db.execute("INSERT OR REPLACE INTO session VALUES (1,?)",(json.dumps(data,allow_nan=False),))
        self.db.commit()
    def reset(self, payload):
        with self.lock:
            if self.running: raise ValueError("Pause before resetting")
            mode=payload.get("mode","demo")
            interval=payload.get("interval","5m")
            if mode not in ("demo","live") or interval not in market.INTERVALS:
                raise ValueError("Invalid feed or interval")
            settings=Settings(**payload.get("settings",{}))
            self.settings=settings
            self.portfolio=Portfolio(settings)
            self.mode,self.interval=mode,interval
            self.generation+=1
            self.market_status="Paused"
            self.error=self.last_update=None
            self.decision="HOLD"
            self.indicators={}
            self.candles=[]
            self.save()
    def control(self, action):
        with self.lock:
            if action not in ("start","pause"): raise ValueError("Invalid action")
            if action=="start" and self.portfolio.state["halted"]: raise ValueError("Drawdown halt: reset required")
            self.running=action=="start"
            self.generation+=1
            self.market_status="Connecting" if self.running else "Paused"
            self.error=None
    def tick(self):
        with self.lock:
            if not self.running: return
            mode,interval,gen=self.mode,self.interval,self.generation
        try:
            bars=market.candles(interval) if mode=="live" else market.demo(interval)
            price=market.price() if mode=="live" else bars[-1].close
            decision,ind=signal(bars,self.settings.strategy)
            now=int(time.time()*1000)
            with self.lock:
                if gen!=self.generation or not self.running: return
                self.portfolio.step(price,decision,bars[-1].time,now)
                self.save()
                self.candles=[asdict(c) for c in bars[-100:]]
                self.decision,self.indicators=decision,ind
                self.last_update=now
                self.market_status="Live public data" if mode=="live" else "Synthetic demo data"
                self.error=None
                if self.portfolio.state["halted"]:
                    self.running=False
                    self.market_status="Drawdown halted"
        except Exception as e:
            with self.lock:
                if gen==self.generation:
                    self.market_status="Feed unavailable · no trading"
                    self.error=str(e)[:300]
    def loop(self):
        while not self.stop_event.is_set():
            self.tick()
            self.stop_event.wait(30)
    def status(self):
        with self.lock:
            return dict(running=self.running,mode=self.mode,interval=self.interval,
                        status=self.market_status,error=self.error,last_update=self.last_update,
                        settings=asdict(self.settings),summary=self.portfolio.summary(),
                        price=self.portfolio.state["last_price"],decision=self.decision,
                        indicators=self.indicators,candles=self.candles,
                        trades=self.portfolio.state["trades"][-100:],equity=self.portfolio.state["equity"][-500:])

def handler(service, password=None, username="trader"):
    expected = (username+":"+password).encode("utf-8") if password else None
    class Handler(BaseHTTPRequestHandler):
        def reply(self,body,status=200,mime="application/json",extra=None):
            raw=body if isinstance(body,bytes) else json.dumps(body,allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type",mime)
            self.send_header("Content-Length",str(len(raw)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            for k,v in (extra or {}).items(): self.send_header(k,v)
            self.end_headers()
            self.wfile.write(raw)
        def authorized(self):
            if expected is None:
                return True
            scheme, _, encoded = self.headers.get("Authorization", "").partition(" ")
            try:
                supplied=base64.b64decode(encoded,validate=True) if scheme.lower()=="basic" else b""
            except (ValueError,binascii.Error):
                supplied=b""
            if hmac.compare_digest(supplied,expected):
                return True
            self.reply({"error":"Authentication required"},401,
                       extra={"WWW-Authenticate":'Basic realm="BTC AutoTrader", charset="UTF-8"'})
            return False
        def do_GET(self):
            path=urlparse(self.path).path
            if path!="/health" and not self.authorized():
                return
            if path=="/":
                self.reply((ROOT/"dashboard.html").read_bytes(),mime="text/html; charset=utf-8")
            elif path=="/api/status": self.reply(service.status())
            elif path=="/health": self.reply({"ok":True,"paper_only":True})
            elif path=="/api/trades.csv":
                with service.lock: trades=list(service.portfolio.state["trades"])
                out=io.StringIO()
                w=csv.DictWriter(out,fieldnames=["time","side","price","qty","fee","pnl","reason"])
                w.writeheader();w.writerows(trades)
                self.reply(out.getvalue().encode(),mime="text/csv",extra={"Content-Disposition":"attachment; filename=paper-trades.csv"})
            else: self.reply({"error":"Not found"},404)
        def do_POST(self):
            if not self.authorized():
                return
            # Custom request header blocks cross-origin browser form submissions.
            # No CORS permission is granted.
            if self.headers.get("X-Paper-Trader")!="1" or self.headers.get("Content-Type","").split(";")[0]!="application/json":
                return self.reply({"error":"JSON and X-Paper-Trader header required"},403)
            try:
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=20000: raise ValueError("Invalid request size")
                payload=json.loads(self.rfile.read(size))
                if not isinstance(payload,dict): raise ValueError("Object required")
                path=urlparse(self.path).path
                if path=="/api/control": service.control(payload.get("action"))
                elif path=="/api/reset": service.reset(payload)
                elif path=="/api/backtest":
                    mode=payload.get("mode","demo")
                    interval=payload.get("interval","5m")
                    if mode not in ("demo","live") or interval not in market.INTERVALS: raise ValueError("Invalid feed or interval")
                    settings=Settings(**payload.get("settings",{}))
                    bars=market.candles(interval,1000) if mode=="live" else market.demo(interval,1000)
                    return self.reply(backtest(bars,settings))
                else: return self.reply({"error":"Not found"},404)
                self.reply(service.status())
            except (ValueError,TypeError,KeyError) as e: self.reply({"error":str(e)},400)
            except Exception as e: self.reply({"error":str(e)[:300]},503)
    return Handler

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--port",type=int,default=int(os.environ.get("PORT","8000")))
    p.add_argument("--db",default=str(ROOT/"paper.sqlite3"))
    p.add_argument("--host",default="127.0.0.1")
    args=p.parse_args()
    password=os.environ.get("PAPER_DASHBOARD_PASSWORD")
    username=os.environ.get("PAPER_DASHBOARD_USERNAME","trader")
    if (args.host not in ("127.0.0.1","::1","localhost") or os.environ.get("RENDER")) and not password:
        p.error("PAPER_DASHBOARD_PASSWORD must be set for non-local access")
    if password and len(password)<16:
        p.error("PAPER_DASHBOARD_PASSWORD must contain at least 16 characters")
    if not username or ":" in username:
        p.error("Invalid dashboard username")
    service=Service(args.db)
    server=ThreadingHTTPServer((args.host,args.port),handler(service,password,username))
    thread=threading.Thread(target=service.loop,daemon=True)
    thread.start()
    print(f"Paper trader: http://{args.host}:{args.port}",flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        service.stop_event.set()
        server.server_close()
        thread.join(timeout=25)

if __name__=="__main__": main()
