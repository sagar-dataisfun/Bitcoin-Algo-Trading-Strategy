"""Read-only public spot data; no exchange credentials or order endpoint."""
import json, math, time, random
from urllib.request import Request,urlopen
from engine import Candle

BASE="https://data-api.binance.vision/api/v3"
INTERVALS={"1m":60_000,"5m":300_000,"15m":900_000,"1h":3_600_000,"4h":14_400_000}

def get(path):
    with urlopen(Request(BASE+path,headers={"User-Agent":"BTC-AutoTrader/1.0"}),timeout=10) as r:
        return json.load(r)

def candles(interval="5m",limit=500):
    if interval not in INTERVALS or not 79<=limit<=1000: raise ValueError("Invalid request")
    rows=get(f"/klines?symbol=BTCUSDT&interval={interval}&limit={limit}")
    now=int(time.time()*1000)
    result=[Candle(int(r[0]),*map(float,r[1:6])) for r in rows if int(r[6])<now]
    if len(result)<78: raise ValueError("Not enough completed candles")
    if any(not math.isfinite(v) or v<=0 for c in result for v in (c.open,c.high,c.low,c.close)):
        raise ValueError("Invalid market price")
    if any(b.time-a.time != INTERVALS[interval] for a,b in zip(result,result[1:])):
        raise ValueError("Missing or unordered candles")
    if now-result[-1].time>2*INTERVALS[interval]+30_000: raise ValueError("Stale market data")
    return result

def price():
    p=float(get("/ticker/price?symbol=BTCUSDT")["price"])
    if not math.isfinite(p) or p<=0: raise ValueError("Invalid ticker")
    return p

def demo(interval="5m",limit=500,now=None):
    """Deterministic synthetic data; explicitly not a live market feed."""
    step=INTERVALS[interval]
    end=int((now if now is not None else time.time()*1000)//step)*step
    result=[]
    for t in range(end-limit*step,end,step):
        k=t//step
        rng=random.Random(k)
        o=60000+1200*math.sin(k/22)+400*math.sin(k/7)
        close=o+50*rng.uniform(-1,1)
        result.append(Candle(t,o,max(o,close)+40,min(o,close)-40,close,20+rng.random()*10))
    return result
