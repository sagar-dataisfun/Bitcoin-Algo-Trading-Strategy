"""Pure paper-trading engine. All inputs must use the same quote currency."""
from dataclasses import dataclass, asdict
import math
import statistics
from datetime import datetime, timezone

@dataclass(frozen=True)
class Candle:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float

@dataclass(frozen=True)
class Settings:
    capital: float = 1000
    allocation: float = .10
    stop: float = .02
    target: float = .04
    fee: float = .001
    slippage: float = .0005
    drawdown: float = .10
    strategy: str = "trend"

    def __post_init__(self):
        for key in ("capital","allocation","stop","target","fee","slippage","drawdown"):
            value = getattr(self, key)
            if isinstance(value, bool) or not isinstance(value, (int,float)) or not math.isfinite(value):
                raise ValueError(f"Invalid {key}")
        if not (1 <= self.capital <= 1e9 and 0 < self.allocation <= 1 and
                0 < self.stop < 1 and 0 < self.target <= 1 and
                0 <= self.fee <= .05 and 0 <= self.slippage <= .05 and
                0 < self.drawdown < 1 and self.strategy in ("trend","ichimoku","notebook","breakout","recovery","guarded","adaptive","pulse")):
            raise ValueError("Settings outside supported bounds")

def ema(values, period):
    out = [values[0]]
    alpha = 2/(period+1)
    for v in values[1:]:
        out.append(alpha*v+(1-alpha)*out[-1])
    return out

def indicators(candles):
    if len(candles) < 78:
        return None
    p = [c.close for c in candles]
    f,s = ema(p,12),ema(p,26)
    diffs = [b-a for a,b in zip(p[-15:-1],p[-14:])]
    gains = sum(max(0,d) for d in diffs)/14
    losses = sum(max(0,-d) for d in diffs)/14
    rsi = 100-100/(1+gains/losses) if losses else (100 if gains else 50)
    macd = [a-b for a,b in zip(f,s)]
    def mid(end, n):
        bars = candles[end-n:end]
        return (max(c.high for c in bars)+min(c.low for c in bars))/2
    n = len(candles)
    tenkan,kijun = mid(n,9),mid(n,26)
    # Cloud displayed now was calculated 26 candles earlier, never from future candles.
    cloud_a = (mid(n-26,9)+mid(n-26,26))/2
    cloud_b = mid(n-26,52)
    mean = statistics.mean(p[-20:])
    std = statistics.pstdev(p[-20:])
    tr = [max(c.high-c.low,abs(c.high-prev.close),abs(c.low-prev.close))
          for prev,c in zip(candles[-15:-1],candles[-14:])]
    avgvol = statistics.mean(c.volume for c in candles[-21:-1])
    return dict(ema12=f[-1],ema26=s[-1],rsi=rsi,macd=macd[-1],
                macd_signal=ema(macd,9)[-1],tenkan=tenkan,kijun=kijun,
                cloud_top=max(cloud_a,cloud_b),cloud_bottom=min(cloud_a,cloud_b),
                bollinger_upper=mean+2*std,bollinger_lower=mean-2*std,
                atr=statistics.mean(tr),volume_ratio=candles[-1].volume/avgvol if avgvol else 0)

def signal(candles, strategy="trend", settings=None, book=None):
    i = indicators(candles)
    if not i: return "HOLD", {}
    p = candles[-1].close
    if strategy=="pulse":
        cfg=settings or Settings(strategy="pulse")
        closes=[c.close for c in candles]
        trend=i["ema12"]>i["ema26"]
        step=candles[-1].time-candles[-2].time
        grouped=[b.close for b in candles if step>0 and (b.time+step)%(3*step)==0]
        higher=len(grouped)>=20 and ema(grouped,9)[-1]>ema(grouped,20)[-1]
        momentum=i["macd"]>i["macd_signal"]
        rising=p>closes[-2]
        breakout=p>max(c.high for c in candles[-13:-1]) and i["volume_ratio"]>=1
        rebound=closes[-2]<i["bollinger_lower"]<=p
        pullback=trend and min(c.low for c in candles[-4:])<=i["ema12"]<p
        regime="Breakout" if breakout else "Band recovery" if rebound else "Trend pullback" if pullback else "Waiting"
        atr=i["atr"]/p
        spread=0
        share=None
        if book and book.get("bids") and book.get("asks"):
            bid=sum(q for _,q in book["bids"])
            ask=sum(q for _,q in book["asks"])
            share=bid/(bid+ask)
            spread=book["asks"][0][0]/book["bids"][0][0]-1
        friction=(1+cfg.fee)*(1+cfg.slippage)/((1-cfg.fee)*(1-cfg.slippage))-1+spread
        target=min(cfg.target,max(3*atr,2*friction))
        recent=(max(c.high for c in candles[-12:])-min(c.low for c in candles[-12:]))/p
        cost_ok=recent>1.5*friction and target>friction and spread<=.001
        factors=[("EMA trend",20,trend),("RSI",15,35<=i["rsi"]<=73),
                 ("MACD",15,momentum),("Volume",15,i["volume_ratio"]>=1),
                 ("Bid depth",15,share is not None and share>=.52),
                 ("ATR",10,atr>=friction/3),("3× interval EMA",10,higher)]
        score=sum(weight for _,weight,ok in factors if ok)
        trigger=rising and (breakout or rebound or pullback)
        sell=p<i["ema26"] and not momentum
        i.update(score=score,regime=regime,factors=factors,trigger_ok=trigger,
                 cost_ok=cost_ok,friction=friction,book_share=share,exit_now=sell,
                 suggested_stop=min(cfg.stop,max(.002,1.8*atr,friction)),
                 suggested_target=target)
        return ("SELL" if sell else "BUY" if trigger and cost_ok and score>=65 else "HOLD"),i
    if strategy=="adaptive":
        cfg=settings or Settings(strategy="adaptive")
        closes=[b.close for b in candles]
        ema50=ema(closes,50)[-1]
        prior=candles[-2].close
        # Only completed candles; momentum with either a pullback rebound or a fresh breakout.
        roof=max(b.high for b in candles[-11:-1])
        trend=i["ema12"]>i["ema26"]>ema50
        momentum=i["macd"]>i["macd_signal"] and 48<=i["rsi"]<=76
        rebound=p>prior and p>i["ema12"] and min(b.low for b in candles[-5:])<=i["ema12"]
        breakout=p>roof and i["volume_ratio"]>=1
        friction=2*(cfg.fee+cfg.slippage)
        atr_pct=i["atr"]/p
        # Require enough recent range to cover estimated round-trip cost.
        range_pct=(max(b.high for b in candles[-15:])-min(b.low for b in candles[-15:]))/p
        cost_ok=range_pct>=max(.003,1.5*friction)
        buy=trend and momentum and (rebound or breakout) and cost_ok
        sell=p<i["ema26"] and i["macd"]<i["macd_signal"]
        i.update(ema50=ema50,trend_ok=trend,momentum_ok=momentum,trigger_ok=rebound or breakout,
                 cost_ok=cost_ok,range_pct=range_pct,friction=friction,
                 suggested_stop=min(cfg.stop,max(1.8*atr_pct,friction,.002)),
                 suggested_target=min(cfg.target,max(3*atr_pct,2*friction+.001,.004)))
        return ("SELL" if sell else "BUY" if buy else "HOLD"),i
    if strategy=="recovery":
        # A dip below the lower band followed by a rebound, or trend resumption.
        prev=candles[-2].close
        mid=(i["bollinger_upper"]+i["bollinger_lower"])/2
        i.update(previous=prev,mid=mid,recent_low=min(b.low for b in candles[-5:]))
        rebound=i["recent_low"]<=i["bollinger_lower"] and 30<=i["rsi"]<=52
        trend=i["ema12"]>i["ema26"] and prev<=mid<p and i["rsi"]<68
        buy=p>prev and p>i["bollinger_lower"] and (rebound or trend)
        sell=p>=i["bollinger_upper"] or (p<prev and i["rsi"]<30)
        i.update(rebound=rebound,trend_resume=trend,exit_now=sell)
        return ("SELL" if sell else "BUY" if buy else "HOLD"),i
    if strategy=="breakout":
        ceiling=max(b.high for b in candles[-21:-1])
        floor=min(b.low for b in candles[-11:-1])
        i.update(ceiling=ceiling,floor=floor)
        buy=p>ceiling and i["ema12"]>i["ema26"] and i["volume_ratio"]>=1
        return ("SELL" if p<floor else "BUY" if buy else "HOLD"),i
    if strategy in ("notebook","guarded"):
        # Adapt the original notebook's Tenkan 9 / Kijun 5 / Span B 10.
        # The notebook uses future Chikou data and has an invalid exit expression.
        # Replace the future comparison by a causal close-to-past-close comparison
        # and omit the invalid expression rather than inventing a threshold.
        def mid(end,n):
            bars=candles[end-n:end]
            return (max(c.high for c in bars)+min(c.low for c in bars))/2
        n=len(candles)
        tenkan,kijun=mid(n,9),mid(n,5)
        a=(mid(n-5,9)+mid(n-5,5))/2
        b=mid(n-5,10)
        # Wilder-style RSI over observed prices only.
        ds=[q.close-r.close for r,q in zip(candles,candles[1:])]
        gain=sum(max(x,0) for x in ds[:14])/14
        loss=sum(max(-x,0) for x in ds[:14])/14
        for d in ds[14:]:
            gain=(gain*13+max(d,0))/14
            loss=(loss*13+max(-d,0))/14
        rsi=100-100/(1+gain/loss) if loss else (100 if gain else 50)
        i.update(span_b=b,prior26=candles[-27].close,tenkan=tenkan,kijun=kijun,cloud_top=max(a,b),cloud_bottom=min(a,b),rsi=rsi)
        buy=(p>candles[-27].close and p>b and tenkan>kijun) or rsi>75
        sell=p<a and p<b and tenkan<kijun and p<candles[-6].close
        return ("BUY" if buy else "SELL" if sell else "HOLD"),i
    if strategy == "ichimoku":
        buy = p > i["cloud_top"] and i["tenkan"] > i["kijun"]
        sell = p < i["cloud_bottom"] or i["tenkan"] < i["kijun"]
    else:
        buy = i["ema12"] > i["ema26"] and i["macd"] > i["macd_signal"]
        sell = i["ema12"] < i["ema26"] or i["rsi"] >= 75
    return ("BUY" if buy and 45 <= i["rsi"] <= 70 else "SELL" if sell else "HOLD"),i

class Portfolio:
    def __init__(self, settings=None, state=None):
        self.settings = settings or Settings()
        self.state = state if state is not None else dict(cash=self.settings.capital,
            qty=0.,entry=0.,cost=0.,peak=self.settings.capital,halted=False,
            last_buy_bar=None,trades=[],equity=[],last_price=None)
    def equity(self, price):
        return self.state["cash"] + self.state["qty"]*price
    def entry_budget(self,eq,stop_override=None):
        s,c=self.state,self.settings
        budget=min(s["cash"],eq*c.allocation)
        if c.strategy in ("guarded","adaptive","pulse"):
            # Aim to spend at most 20% of remaining drawdown room at the stop.
            room=max(0,eq-s["peak"]*(1-c.drawdown))
            budget=min(budget,.2*room/((stop_override or c.stop)+2*(c.fee+c.slippage)))
        return budget
    def barriers(self):
        s,c=self.state,self.settings
        return s["entry"]*(1-s.get("stop_frac",c.stop)),s["entry"]*(1+s.get("target_frac",c.target))
    def step(self, price, decision, bar, time, allow_entry=True, parameters=None):
        if not math.isfinite(price) or price<=0: raise ValueError("Invalid price")
        s,c = self.state,self.settings
        s["last_price"]=price
        eq=self.equity(price)
        s["peak"]=max(s["peak"],eq)
        if eq <= s["peak"]*(1-c.drawdown): s["halted"]=True
        reason=None
        if s["qty"]:
            stop,target=self.barriers()
            if s["halted"]: reason="Drawdown limit"
            elif price <= stop: reason="Stop loss"
            elif price >= target: reason="Take profit"
            elif decision=="SELL": reason="Strategy exit"
            elif c.strategy=="pulse" and parameters and parameters.get("atr"):
                # Ratchet only on completed signals. Never widen a stop.
                high=max(s.get("peak_trade",s["entry"]),price)
                s["peak_trade"]=high
                if high>s["entry"]*(1+1.5*parameters["friction"]):
                    trail=min(price*.9999,high-2*parameters["atr"])
                    s["stop_frac"]=min(s["stop_frac"],1-trail/s["entry"])
        if reason:
            fill=price*(1-c.slippage)
            qty=s["qty"]
            gross=qty*fill
            fee=gross*c.fee
            proceeds=gross-fee
            pnl=proceeds-s["cost"]
            s["cash"]+=proceeds
            s["qty"]=s["entry"]=s["cost"]=0.
            s["last_buy_bar"]=bar
            s["trades"].append(dict(time=time,side="SELL",price=fill,qty=qty,fee=fee,pnl=pnl,reason=reason))
        elif (allow_entry and not s["qty"] and not s["halted"] and decision=="BUY"
              and s["last_buy_bar"]!=bar):
            stop=min(c.stop,parameters["suggested_stop"]) if parameters and c.strategy in ("adaptive","pulse") else c.stop
            target=min(c.target,parameters["suggested_target"]) if parameters and c.strategy in ("adaptive","pulse") else c.target
            budget=self.entry_budget(eq,stop)
            if budget>=1:
                fill=price*(1+c.slippage)
                gross=budget/(1+c.fee)
                qty=gross/fill
                fee=gross*c.fee
                s["cash"]-=budget
                s.update(peak_trade=fill,qty=qty,entry=fill,cost=budget,last_buy_bar=bar,stop_frac=stop,target_frac=target)
                s["trades"].append(dict(time=time,side="BUY",price=fill,qty=qty,fee=fee,pnl=None,reason="Strategy entry"))
        eq=self.equity(price)
        s["peak"]=max(s["peak"],eq)
        s["worst_dd"]=max(s.get("worst_dd",0),1-eq/s["peak"])
        s["equity"].append(dict(time=time,value=eq))
        return eq
    def summary(self):
        s=self.state
        eq=self.equity(s["last_price"] or 0.)
        sells=[t for t in s["trades"] if t["side"]=="SELL"]
        peak=self.settings.capital
        dd=s.get("worst_dd",0)
        for point in s["equity"]:
            peak=max(peak,point["value"])
            dd=max(dd,1-point["value"]/peak)
        return dict(equity=eq,cash=s["cash"],qty=s["qty"],entry=s["entry"],
            pnl=eq-self.settings.capital,return_pct=100*(eq/self.settings.capital-1),
            closed_trades=len(sells),win_rate=100*sum(t["pnl"]>0 for t in sells)/len(sells) if sells else None,
            fees=sum(t["fee"] for t in s["trades"]),max_drawdown=100*dd,halted=s["halted"],
            realized=sum(t["pnl"] for t in sells))

def backtest(candles, settings):
    """Signals based on completed bars; simulated fill at the next bar open."""
    if len(candles)<79: raise ValueError("Need at least 79 candles")
    p=Portfolio(settings)
    for j in range(78,len(candles)):
        history=candles[max(0,j-500):j]
        decision,i=signal(history,settings.strategy,settings)
        c=candles[j]
        p.step(c.open,decision,history[-1].time,c.time,parameters=i)
        mark_bar(p,c,history[-1].time)
    return dict(summary=p.summary(),trades=p.state["trades"],equity=p.state["equity"],
                benchmark_pct=100*(candles[-1].close/candles[78].open-1))

def iso(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc).isoformat()


def mark_bar(p,c,bar):
    settings=p.settings
    # If both barriers were touched, assume stop first (unknown intrabar path).
    entry=p.state["entry"]
    if entry:
        stop,target=p.barriers()
        barrier=stop if c.low<=stop else target if c.high>=target else None
        if barrier is not None:
            p.step(barrier,"HOLD",bar,c.time+1,False)
    p.step(c.close,"HOLD",bar,c.time+2,False)
