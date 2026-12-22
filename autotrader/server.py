"""Local, single-user paper-trading dashboard, worker and JSON API."""
import argparse, base64, binascii, csv, hmac, io, json, os, sqlite3, threading, time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from engine import Portfolio, Settings, signal, backtest, iso, mark_bar
from research import load_csv, DEFAULT_CSV
import market, alerts, followers
from checkpoint import Checkpoint
from concurrent.futures import ThreadPoolExecutor

ROOT=Path(__file__).resolve().parent

def explain(strategy,i,close):
    def check(label,a,b):
        return dict(label=label,passed=a>b,values=f"{a:,.2f} > {b:,.2f}")
    if strategy=="pulse" and i:
        return [dict(label=label,passed=ok,values=f"{weight if ok else 0}/{weight} pts")
                for label,weight,ok in i["factors"]]+[
                dict(label="Setup",passed=i["trigger_ok"],values=i["regime"]),
                dict(label="Range and spread",passed=i["cost_ok"],values=f"Cost hurdle {100*i['friction']:.3f}%"),
                dict(label="Score ≥ 65",passed=i["score"]>=65,values=str(i["score"]))]
    if strategy=="adaptive":
        return [dict(label="EMA 12 / 26 / 50 trend",passed=i["trend_ok"],values="Aligned" if i["trend_ok"] else "Waiting"),
                dict(label="MACD and RSI momentum",passed=i["momentum_ok"],values=f"RSI {i['rsi']:.2f}"),
                dict(label="Rebound or breakout",passed=i["trigger_ok"],values="Triggered" if i["trigger_ok"] else "Waiting"),
                dict(label="Range vs fee/slippage",passed=i["cost_ok"],values=f"{100*i['range_pct']:.3f}% range; {100*i['friction']:.3f}% cost")]
    if strategy=="recovery":
        return [check("Close above prior close",close,i["previous"]),
                check("Close above lower band",close,i["bollinger_lower"]),
                dict(label="Rebound or trend recovery",passed=i["rebound"] or i["trend_resume"],
                     values="Rebound" if i["rebound"] else "Trend" if i["trend_resume"] else "Waiting"),
                dict(label="No exit signal",passed=not i["exit_now"],values="Exit" if i["exit_now"] else "Clear")]
    if strategy in ("notebook","guarded"):
        return [check("Close above 26 bars ago",close,i["prior26"]),check("Close above Span B",close,i["span_b"]),
                check("Tenkan above Kijun",i["tenkan"],i["kijun"]),check("Alternative entry · RSI above 75",i["rsi"],75)]
    if strategy=="breakout":
        return [check("20-bar breakout",close,i["ceiling"]),check("EMA 12 above EMA 26",i["ema12"],i["ema26"]),
                dict(label="Volume at least average",passed=i["volume_ratio"]>=1,values=f"{i['volume_ratio']:.2f}×")]
    checks=[check("Close above cloud",close,i["cloud_top"]),check("Tenkan above Kijun",i["tenkan"],i["kijun"])] if strategy=="ichimoku" else [
        check("EMA 12 above EMA 26",i["ema12"],i["ema26"]),check("MACD above signal",i["macd"],i["macd_signal"])]
    return checks+[dict(label="RSI within 45–70",passed=45<=i["rsi"]<=70,values=f"{i['rsi']:.2f}")]

class Service:
    REPLAY_WARMUP=100
    def __init__(self, path):
        self.lock=threading.RLock()
        self.depth_lock=threading.Lock()
        self.book=None
        self.book_next=0
        self.analytics_lock=threading.Lock()
        self.analytics_cache={}
        self.analytics_next=0
        self.db=sqlite3.connect(path,check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS session_inr (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)")
        row=self.db.execute("SELECT data FROM session_inr WHERE id=1").fetchone()
        saved=json.loads(row[0]) if row else {}
        host=os.getenv("PAPER_CHECKPOINT_HOST") if path!=":memory:" else None
        self.remote=Checkpoint(host) if host else None
        self.storage_error=False
        if self.remote:
            raw=self.remote.read()
            if raw:
                saved=json.loads(raw)
        self.last_bar=saved.get("last_bar")
        self.last_action=saved.get("last_action","Awaiting decision")
        self.last_ind=saved.get("last_ind",{})
        self.history=[]
        self.history_error=None
        try:
            self.history=load_csv(DEFAULT_CSV)
            if len(self.history)<=self.REPLAY_WARMUP:
                raise ValueError("Historical dataset has too few candles")
        except Exception as e:
            self.history=[]
            self.history_error=str(e)[:200]
        boot=bool(self.remote and os.getenv("PAPER_FIVE_MINUTE")=="1")
        defaults={"strategy":"pulse" if boot else "notebook","capital":100000,"drawdown":.01 if boot else .1}
        self.settings=Settings(**saved.get("settings",defaults))
        self.portfolio=Portfolio(self.settings,saved.get("portfolio"))
        self.mode=saved.get("mode","live")
        self.interval=saved.get("interval","4h" if self.mode=="history" else "5m")
        self.cursor=saved.get("cursor",self.REPLAY_WARMUP)
        self.chart_cache={}
        self.chart_locks={key:threading.Lock() for key in market.INTERVALS}
        self.fx=None
        self.checks=[]
        self.running=False
        self.generation=0
        self.market_status="Stopped"
        self.error=None
        self.last_update=None
        self.market_price=None
        self.signal_time=None
        self.decision="HOLD"
        self.indicators={}
        self.candles=[]
        self.events=saved.get("events",[])[-200:]
        self.alerts=alerts.Alerts(self)
        self.followers=followers.Followers(self)
        self.stop_event=threading.Event()
        self.wake=threading.Event()
        self.running=bool(self.remote and self.mode=="live" and saved.get("running",boot and not saved)
                          and not self.portfolio.state["halted"])
        self.log("SYSTEM","Paper session resumed" if self.running else "Session loaded; trading stopped. Start runs paper trades only.")
        if self.history_error:
            self.log("ERROR","Repository CSV unavailable: "+self.history_error)
        self.preview()
    def log(self,kind,message):
        event=dict(time=int(time.time()*1000),kind=kind,message=message)
        self.events.append(event)
        self.events=self.events[-200:]
        print(f"[{kind}] {message}",flush=True)
    def preview(self):
        """Populate charts without placing any simulated orders."""
        if self.mode=="live":
            self.market_status="Waiting for live data"
            self.wake.set()
            return
        if self.mode=="history":
            if not self.history:
                self.error=self.history_error or "Missing repository CSV"
                self.market_status="Repository data unavailable"
                return
            bars=self.history[max(0,self.cursor-500):self.cursor]
        else:
            bars=market.demo(self.interval)
        if bars:
            self.fx=(90,0,"Fixed simulation rate")
            bars=[market.convert(b,90) for b in bars]
            self.decision,self.indicators=signal(bars,self.settings.strategy,self.settings)
            self.signal_time=bars[-1].time
            self.checks=explain(self.settings.strategy,self.indicators,bars[-1].close)
            self.market_price=bars[-1].close
            self.candles=[asdict(c) for c in bars[-100:]]
            self.last_update=int(time.time()*1000)
            self.log("DATA",f"Preview: {len(bars)} {self.source()} candles; last candle {iso(bars[-1].time)}; close {bars[-1].close:,.2f} INR.")
    def source(self):
        return {"live":"Kraken BTC/USDT live","demo":"Synthetic demo","history":"Repository historical replay"}[self.mode]
    def save(self):
        if self.mode=="live":
            self.portfolio.state["equity"]=self.portfolio.state["equity"][-500:]
        data=dict(settings=asdict(self.settings),portfolio=self.portfolio.state,
                  running=self.running,last_bar=self.last_bar,last_action=self.last_action,last_ind=self.last_ind,
                  mode=self.mode,interval=self.interval,cursor=self.cursor,events=self.events)
        self.db.execute("INSERT OR REPLACE INTO session_inr VALUES (1,?)",(json.dumps(data,allow_nan=False),))
        self.db.commit()
        if self.remote and not self.storage_error:
            try:
                self.remote.write(json.dumps(data,allow_nan=False))
            except Exception:
                self.storage_error=True
                self.running=False
                self.market_status="Checkpoint unavailable · paper trading stopped"
                self.log("ERROR",self.market_status)
    def restore_ledger(self,payload):
        """Recover a complete, recent paper ledger onto a fresh stopped instance."""
        import math
        with self.lock:
            if self.running or self.portfolio.state["trades"]:
                raise ValueError("Restore requires an empty stopped paper ledger")
            cfg=Settings(**payload["settings"])
            mode=payload["mode"];interval=payload["interval"]
            if mode!="live" or interval not in market.INTERVALS or not payload.get("summary"):
                raise ValueError("Only complete live paper snapshots are supported")
            trades=payload["trades"];eqs=payload["equity"];m=payload["summary"]
            if len(trades)!=m["fills"] or len(trades)>10000 or len(eqs)>500:
                raise ValueError("Incomplete snapshot")
            cash=cfg.capital;qty=entry=cost=0.;last_bar=None
            for t in trades:
                price,q,fee=map(float,(t["price"],t["qty"],t["fee"]))
                if not all(math.isfinite(x) for x in (price,q,fee)) or price<=0 or q<=0 or fee<0:
                    raise ValueError("Invalid fill")
                if t["side"]=="BUY" and not qty:
                    qty,entry,cost=q,price,q*price+fee
                    cash-=cost
                elif t["side"]=="SELL" and math.isclose(q,qty,rel_tol=1e-9):
                    proceeds=q*price-fee
                    if not math.isclose(proceeds-cost,t["pnl"],abs_tol=.001):
                        raise ValueError("P&L mismatch")
                    cash+=proceeds;qty=entry=cost=0.
                else:raise ValueError("Invalid fill sequence")
                last_bar=int(t["candle_time"])-market.INTERVALS[interval]
            if not math.isclose(cash,m["cash"],abs_tol=.001) or not math.isclose(qty,m["qty"],abs_tol=1e-12):
                raise ValueError("Ledger reconciliation failed")
            if not eqs or any(not math.isfinite(float(e["value"])) or e["value"]<0 for e in eqs):
                raise ValueError("Invalid equity points")
            price=(m["equity"]-cash)/qty if qty else payload.get("price")
            if price is None or not math.isfinite(price) or price<=0:
                raise ValueError("Missing valid snapshot price")
            state=dict(cash=cash,qty=qty,entry=entry,cost=cost,
                       peak=max(cfg.capital,m["equity"],*(e["value"] for e in eqs)),
                       halted=bool(m["halted"]),last_buy_bar=last_bar,trades=trades,equity=eqs,last_price=price)
            if qty and m.get("stop_price") and m.get("target_price"):
                state.update(stop_frac=1-m["stop_price"]/entry,target_frac=m["target_price"]/entry-1)
            state["worst_dd"]=float(m.get("max_drawdown",0))/100
            candidate=Portfolio(cfg,state)
            if not math.isclose(candidate.summary()["equity"],m["equity"],abs_tol=.001):
                raise ValueError("Equity reconciliation failed")
            self.last_bar=None;self.last_ind={};self.last_action="Restored"
            self.settings=cfg;self.portfolio=candidate
            self.mode=mode;self.interval=interval;self.generation+=1
            self.log("SYSTEM",f"Restored {len(trades)} prior paper fills; balance and open position reconciled.")
            self.save()
            self.wake.set()

    def reset(self,payload):
        with self.lock:
            if self.running: raise ValueError("Stop before resetting")
            mode=payload.get("mode","live")
            interval=payload.get("interval","4h" if mode=="history" else "5m")
            if mode not in ("demo","live","history") or interval not in market.INTERVALS:
                raise ValueError("Invalid feed or interval")
            if mode=="history" and not self.history:
                raise ValueError("Repository dataset unavailable")
            settings=Settings(**payload.get("settings",{}))
            self.last_bar=None;self.last_ind={};self.last_action="Awaiting decision"
            self.settings=settings
            self.portfolio=Portfolio(settings)
            self.mode,self.interval=mode,"4h" if mode=="history" else interval
            self.cursor=self.REPLAY_WARMUP
            self.generation+=1
            self.market_status="Stopped"
            self.error=self.last_update=self.market_price=self.fx=None
            self.checks=[]
            self.decision="HOLD"
            self.signal_time=None
            self.indicators={}
            self.candles=[]
            self.log("CONTROL",f"Paper account reset; {self.source()}; {settings.strategy}; {settings.capital:,.2f} INR.")
            self.preview()
            self.save()
            self.wake.set()
    def control(self,action):
        with self.lock:
            if action not in ("start","pause"): raise ValueError("Invalid action")
            if action=="start" and self.storage_error: raise ValueError("Restart after checking storage")
            if action=="start" and self.portfolio.state["halted"]: raise ValueError("Drawdown halt: reset required")
            if action=="start" and self.mode=="history" and self.cursor>=len(self.history):
                raise ValueError("Replay finished or unavailable: reset required")
            self.running=action=="start"
            self.generation+=1
            self.market_status="Connecting" if self.running else "Stopped"
            self.error=None
            self.log("CONTROL",f"{'START' if self.running else 'STOP'} — {self.source()}; {self.settings.strategy} strategy.")
            self.save()
            self.wake.set()
    def tick(self):
        with self.lock:
            active=self.running
            mode,interval,gen=self.mode,self.interval,self.generation
            cfg=self.settings
            cursor=self.cursor
            if not active and mode!="live": return
        try:
            if mode=="history":
                if cursor>=len(self.history):
                    with self.lock:
                        if gen==self.generation:
                            self.running=False
                            self.market_status="Historical replay finished"
                            self.log("CONTROL","Replay reached the final repository candle.")
                            self.save()
                    return
                bars=self.history[max(0,cursor-500):cursor]
                next_bar=self.history[cursor]
                price=next_bar.open
                now=next_bar.time
            elif mode=="live":
                snapshot=market.live_snapshot(interval)
                bars=snapshot.completed
                price=snapshot.price
                now=int(time.time()*1000)
            else:
                bars=market.demo(interval)
                price=bars[-1].close
                now=int(time.time()*1000)
            fx=market.inr_rate() if mode=="live" else (90,0,"Fixed simulation rate")
            rate=fx[0]
            bars=[market.convert(b,rate) for b in bars]
            price*=rate
            if mode=="history": next_bar=market.convert(next_bar,rate)
            pulse=cfg.strategy=="pulse" and mode=="live"
            repeat=pulse and active and self.last_bar is not None and bars[-1].time<=self.last_bar
            if repeat and self.last_ind:
                decision,ind=self.last_ind["decision"],self.last_ind["ind"]
            elif pulse:
                book=self.depth()
                if time.time()*1000-book.get("fetched",0)>15000: book=None
                decision,ind=signal(bars,cfg.strategy,cfg,book)
                if decision=="BUY" and ind["book_share"] is None: decision="HOLD"
            else:
                decision,ind=signal(bars,cfg.strategy,cfg) if cfg.strategy in ("adaptive","pulse") else signal(bars,cfg.strategy)
            with self.lock:
                if gen!=self.generation or active!=self.running: return
                self.fx=fx
                self.checks=explain(cfg.strategy,ind,bars[-1].close)
                self.market_price=price
                self.signal_time=bars[-1].time
                if mode=="history":
                    self.log("DATA",f"Repository candle {iso(bars[-1].time)} closed at {bars[-1].close:,.2f} INR; next open {price:,.2f}.")
                else:
                    self.log("DATA",f"{self.source()}: {price:,.2f} INR; latest completed candle {iso(bars[-1].time)}; {len(bars)} completed bars.")
                if active:
                    if pulse and not repeat:
                        self.last_bar=bars[-1].time
                        self.last_ind={"decision":decision,"ind":ind}
                    if not repeat: self.log("SIGNAL",f"{decision} | {cfg.strategy} | RSI {ind.get('rsi',0):.2f} | EMA12 {ind.get('ema12',0):,.2f} | EMA26 {ind.get('ema26',0):,.2f} | MACD {ind.get('macd',0):.2f} / signal {ind.get('macd_signal',0):.2f} | cloud {ind.get('cloud_bottom',0):,.2f}–{ind.get('cloud_top',0):,.2f}.")
                    count=len(self.portfolio.state["trades"])
                    self.portfolio.step(price,"HOLD" if repeat else decision,bars[-1].time,now,parameters=None if repeat else ind)
                    if mode=="history":
                        mark_bar(self.portfolio,next_bar,bars[-1].time)
                        self.cursor+=1
                        bars=bars+[next_bar]
                        self.market_price=next_bar.close
                    new_trades=self.portfolio.state["trades"][count:]
                    for t in new_trades:
                        t["candle_time"]=(snapshot.forming.time if mode=="live" else next_bar.time if mode=="history" else bars[-1].time)
                        self.last_action=t["side"]+" · "+t["reason"]
                        body=alerts.message(t,mode,cfg.strategy)
                        self.alerts.enqueue(body)
                        self.followers.record(body)
                        self.log("TRADE",f"PAPER {t['side']} {t['qty']:.8f} BTC @ {t['price']:,.2f} INR — {t['reason']}; fee {t['fee']:.4f} INR.")
                    if not new_trades and not repeat:
                        state=self.portfolio.state
                        if decision=="HOLD": reason="Strategy signal HOLD; no entry or exit."
                        elif decision=="SELL" and not state["qty"]: reason="SELL signal but no BTC position to close; shorting disabled."
                        elif decision=="BUY" and state["qty"]: reason="BUY signal but a long position is already open."
                        elif decision=="BUY" and state["last_buy_bar"]==bars[-1].time: reason="Already evaluated an entry/exit on this candle."
                        else: reason="Risk or position-size constraints blocked a fill."
                        if pulse and decision=="HOLD":
                            reason=("Managing open position" if state["qty"] else
                                    "Depth unavailable" if ind["book_share"] is None else
                                    "Range or spread blocked entry" if not ind["cost_ok"] else
                                    "Waiting for price setup" if not ind["trigger_ok"] else "Score below 65")
                        self.last_action=reason
                        self.log("HOLD",reason+f" Cash {state['cash']:,.2f} INR; position {state['qty']:.8f} BTC.")
                    if pulse and not repeat and not new_trades:
                        report=(f"BTC/INR PAPER · {interval} · {decision} · ₹{price:,.2f}\n"
                                f"{ind['regime']} · {ind['score']}/100 · {self.last_action}")
                        self.alerts.enqueue(report)
                        self.followers.record(report)
                display_bars=bars[-99:]+[market.convert(snapshot.forming,rate)] if mode=="live" else bars[-100:]
                self.candles=[dict(asdict(c),forming=(mode=="live" and c.time==snapshot.forming.time)) for c in display_bars]
                self.decision,self.indicators=decision,ind
                self.last_update=int(time.time()*1000)
                self.market_status=self.source()+(" · running" if active else " · stopped, preview only")
                self.error=None
                if self.portfolio.state["halted"]:
                    self.running=False
                    self.market_status="Drawdown halted"
                    self.log("RISK","Maximum drawdown reached. Paper trader stopped.")
                elif mode=="history" and self.cursor>=len(self.history):
                    self.running=False
                    self.market_status="Historical replay finished"
                    self.log("CONTROL","Replay reached the final repository candle.")
                self.save()
        except Exception as e:
            with self.lock:
                if gen==self.generation:
                    self.market_status="Feed unavailable · no trading"
                    self.error=str(e)[:300]
                    self.log("ERROR",f"{self.source()} {self.error}; no new paper trade.")
                    self.save()
    def chart(self, interval):
        """Read-only market data. No worker state or portfolio mutations."""
        if interval not in self.chart_locks:
            raise ValueError("Unsupported chart interval")
        with self.chart_locks[interval]:
            cached=self.chart_cache.get(interval)
            if cached and time.monotonic()-cached[0]<20:
                if cached[1] is None:
                    raise ValueError("Market chart temporarily unavailable")
                return cached[1]
            try:
                snap=market.live_snapshot(interval,100)
                rows=[dict(asdict(bar),forming=bar is snap.forming)
                      for bar in [*snap.completed[-99:],snap.forming]]
            except Exception:
                self.chart_cache[interval]=(time.monotonic(),None)
                raise ValueError("Market chart temporarily unavailable") from None
            self.chart_cache[interval]=(time.monotonic(),rows)
            return rows

    def depth(self):
        # Independent of portfolio locking and the trading loop.
        with self.depth_lock:
            if time.monotonic()>=self.book_next:
                try:
                    self.book=market.order_book()
                except Exception:
                    self.book=None
                self.book_next=time.monotonic()+10
            return self.book or dict(error="Kraken depth unavailable")

    def analytics(self):
        with self.analytics_lock:
            if time.monotonic()>=self.analytics_next:
                tasks={"futures":market.futures_metrics,"options":market.options_metrics,
                       "15m":lambda:market.trend_metrics("15m"),"1h":lambda:market.trend_metrics("1h")}
                def safe(fn):
                    try: return fn()
                    except Exception: return {"error":"Provider unavailable"}
                with ThreadPoolExecutor(max_workers=4) as pool:
                    self.analytics_cache=dict(zip(tasks,pool.map(safe,tasks.values())))
                self.analytics_next=time.monotonic()+60
                self.analytics_cache["fetched"]=int(time.time()*1000)
            return self.analytics_cache

    def loop(self):
        while not self.stop_event.is_set():
            self.wake.clear()
            self.tick()
            delay=5 if self.mode=="history" and self.running else 30
            if self.mode=="live" and self.running:
                seconds=market.INTERVALS[self.interval]/1000
                delay=min(delay,seconds-time.time()%seconds+1)
            self.wake.wait(delay)
    def status(self):
        with self.lock:
            summary=self.portfolio.summary()
            equity=self.portfolio.state["equity"][-500:]
            if not equity:
                t=self.candles[-1]["time"] if self.candles else int(time.time()*1000)
                equity=[dict(time=t,value=summary["equity"])]
            state=self.portfolio.state
            summary.update(entry_budget=self.portfolio.entry_budget(summary["equity"]),fills=len(state["trades"]),unrealized=summary["pnl"]-summary["realized"],
                           stop_price=self.portfolio.barriers()[0],target_price=self.portfolio.barriers()[1])
            return dict(checkpoint="Failed" if self.storage_error else "Connected" if self.remote else "Local only",
                        last_evaluated=self.last_bar,last_action=self.last_action,telegram=self.alerts.status(),currency="INR",fx=self.fx,checks=self.checks,running=self.running,mode=self.mode,interval=self.interval,
                        status=self.market_status,error=self.error,last_update=self.last_update,feed_stale=bool(self.error),
                        source=self.source(),signal_time=self.signal_time,market_time=self.candles[-1]["time"] if self.candles else None,
                        replay=dict(cursor=self.cursor,total=len(self.history)) if self.mode=="history" else None,
                        settings=asdict(self.settings),summary=summary,
                        price=self.market_price if self.market_price is not None else self.portfolio.state["last_price"],
                        decision=self.decision,indicators=self.indicators,candles=self.candles,
                        trades=self.portfolio.state["trades"][-100:],equity=equity,events=self.events[-100:])

def handler(service, password=None, username="trader"):
    expected = (username+":"+password).encode("utf-8") if password else None
    class Handler(BaseHTTPRequestHandler):
        def public_status(self):
            data=service.status()
            data["telegram"]={"linked": service.followers.ready, "interval_seconds":300 if service.settings.strategy=="pulse" else 60}
            # All balances and fills here are simulated; never expose chat IDs or bot configuration.
            data["events"]=[e for e in data["events"] if e["kind"]!="TELEGRAM"]
            return data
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
            if path in ("/admin","/api/admin/status","/api/admin/backup"):
                if not self.authorized():return
            if path in ("/","/admin"):
                html=(ROOT/"dashboard.html").read_text()
                html=html.replace('data-view="public"', 'data-view="admin"' if path=="/admin" else 'data-view="public"')
                self.reply(html.encode(),mime="text/html; charset=utf-8")
            elif path=="/api/admin/backup":
                with service.lock:
                    state=service.status()
                    data={k:state[k] for k in ("mode","interval","settings","price","summary","equity")}
                    data["trades"]=list(service.portfolio.state["trades"])
                    data["price"]=service.portfolio.state["last_price"] or data["price"]
                self.reply(data,extra={"Content-Disposition":"attachment; filename=paper-ledger.json"})
            elif path=="/api/admin/status": self.reply(service.status() | {"public_telegram_linked":service.followers.ready})
            elif path=="/api/analytics": self.reply(service.analytics())
            elif path.startswith("/api/chart/"):
                try:
                    self.reply(service.chart(path[len("/api/chart/"):]))
                except ValueError as exc:
                    self.reply({"error":str(exc)},503 if "unavailable" in str(exc) else 400)
            elif path=="/api/depth": self.reply(service.depth())
            elif path=="/api/status": self.reply(self.public_status())
            elif path=="/health": self.reply({"ok":True,"paper_only":True})
            elif path=="/api/trades.csv":
                with service.lock: trades=list(service.portfolio.state["trades"])
                out=io.StringIO()
                w=csv.DictWriter(out,fieldnames=["time","side","price","qty","fee","pnl","reason","candle_time"])
                out.write("time,side,price_inr,qty_btc,fee_inr,pnl_inr,reason,candle_time\r\n");w.writerows(trades)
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
                if not 0<size<=(4000000 if self.path=="/api/restore-paper" else 128000): raise ValueError("Invalid request size")
                payload=json.loads(self.rfile.read(size))
                if not isinstance(payload,dict): raise ValueError("Object required")
                path=urlparse(self.path).path
                if path=="/api/control": service.control(payload.get("action"))
                elif path=="/api/reset": service.reset(payload)
                elif path=="/api/restore-paper": service.restore_ledger(payload)
                elif path=="/api/telegram-token":
                    token=str(payload.get("token","")).strip()
                    if not __import__("re").fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,100}",token):raise ValueError("Invalid bot token format")
                    service.alerts.validate(token)
                    with service.lock:
                        service.alerts.token=token
                        service.alerts.verified=True
                        service.alerts.last="Bot verified"
                    return self.reply({"ok":True})
                elif path=="/api/telegram-test":
                    with service.lock, service.db:
                        if not service.alerts.enabled:
                            raise ValueError("Telegram credentials missing in Render")
                        service.alerts.enqueue("BTC/INR · Telegram connection test. No trade placed.")
                elif path=="/api/test-fill":
                    with service.lock:
                        if not service.market_price or service.error: raise ValueError("Waiting for a valid price")
                        test=Portfolio(service.settings)
                        now=int(time.time()*1000)
                        for offset,side in enumerate(("BUY","SELL")):
                            test.step(service.market_price,side,now+offset,now+offset)
                        if len(test.state["trades"])!=2: raise ValueError("Test failed. Check allocation and available capital.")
                        service.log("TEST","Isolated BUY and SELL passed. Paper account unchanged.")
                        if payload.get("notify") is True:
                            body=(f"BTC/INR PAPER EXECUTION TEST · isolated, no account trade\n"
                                  f"BUY ₹{test.state['trades'][0]['price']:,.2f} · SELL ₹{test.state['trades'][1]['price']:,.2f}\n"
                                  f"Simulated costs ₹{test.summary()['fees']:,.2f} · No live balance changed")
                            service.alerts.enqueue(body)
                            service.followers.record(body)
                        service.save()
                        return self.reply(dict(trades=test.state["trades"],summary=test.summary(),notification_ready=service.followers.ready or service.alerts.verified and service.alerts.enabled))
                elif path=="/api/backtest":
                    mode=payload.get("mode","demo")
                    interval=payload.get("interval","5m")
                    if mode not in ("demo","live","history") or interval not in market.INTERVALS: raise ValueError("Invalid feed or interval")
                    settings=Settings(**payload.get("settings",{}))
                    bars=market.candles(interval,1000) if mode=="live" else service.history[-1000:] if mode=="history" else market.demo(interval,1000)
                    with service.lock:
                        service.log("BACKTEST",f"Backtest started: {mode}; {len(bars)} candles; {settings.strategy}.")
                    rate=market.inr_rate()[0] if mode=="live" else 90
                    result=backtest([market.convert(b,rate) for b in bars],settings)
                    result.update(candles_used=len(bars),rate=rate,currency="INR")
                    with service.lock:
                        service.log("BACKTEST",f"Backtest completed: {result['summary']['closed_trades']} exits; return {result['summary']['return_pct']:.2f}%.")
                        service.save()
                    return self.reply(result)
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
    threading.Thread(target=service.alerts.run,daemon=True).start()
    threading.Thread(target=service.followers.run,daemon=True).start()
    thread.start()
    print(f"Paper trader: http://{args.host}:{args.port}",flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        service.stop_event.set()
        service.wake.set()
        server.server_close()
        thread.join(timeout=25)

if __name__=="__main__": main()
