"""Public Kraken spot BTC/USDT market data; no auth or order endpoints."""
import json, math, time, random
from dataclasses import dataclass
from urllib.request import Request,urlopen
from urllib.parse import urlencode
from engine import Candle

BASE="https://api.kraken.com/0/public"
PAIR="XBTUSDT"  # Kraken's symbol for BTC/USDT
INTERVALS={"1m":60_000,"5m":300_000,"15m":900_000,"1h":3_600_000,"4h":14_400_000}

@dataclass(frozen=True)
class Snapshot:
    completed: list
    forming: Candle
    price: float

def get(path,params=None):
    url=BASE+path+("?"+urlencode(params) if params else "")
    with urlopen(Request(url,headers={"User-Agent":"BTC-AutoTrader/1.1"}),timeout=10) as r:
        payload=json.load(r)
    if payload.get("error"): raise ValueError("Kraken: "+", ".join(map(str,payload["error"])))
    return payload["result"]

def live_snapshot(interval="5m",limit=500):
    """Fetch public OHLC. Kraken's final row is the uncommitted current bar.
    Use it for display/mark price only, never for strategy signals.
    Historical limit is imposed by Kraken (up to 720 completed bars).
    """
    if interval not in INTERVALS or not 79<=limit<=1000: raise ValueError("Invalid request")
    step=INTERVALS[interval]
    result=get("/OHLC",{"pair":PAIR,"interval":step//60_000})
    rows=[v for k,v in result.items() if k!="last"]
    if len(rows)!=1 or not rows[0]: raise ValueError("Missing BTC/USDT candle data")
    candles=[]
    for row in rows[0]:
        candle=Candle(int(row[0])*1000,*map(float,row[1:5]),float(row[6]))
        vals=(candle.open,candle.high,candle.low,candle.close)
        if (not all(math.isfinite(v) and v>0 for v in vals) or
            candle.high<max(candle.open,candle.close) or candle.low>min(candle.open,candle.close) or
            not math.isfinite(candle.volume) or candle.volume<0):
            raise ValueError("Invalid OHLC candle")
        candles.append(candle)
    if len(candles)<79: raise ValueError("Not enough completed candles")
    now=int(time.time()*1000)
    forming=candles[-1]
    if not forming.time<=now<forming.time+step+5_000:
        raise ValueError("Stale or future live candle")
    completed=candles[:-1][-limit:]
    if any(b.time-a.time!=step for a,b in zip(completed,completed[1:]+[forming])):
        raise ValueError("Missing or unordered candles")
    return Snapshot(completed,forming,forming.close)

def candles(interval="5m",limit=500):
    """Completed history only for backtesting."""
    return live_snapshot(interval,limit).completed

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

# One shared quote per minute. No real exchange order or account access.
import threading
_rate_lock=threading.Lock()
_rate=None

def inr_rate():
    global _rate
    with _rate_lock:
        now=time.time()
        if _rate and 0<=now-_rate[1]<60:
            return _rate
        errors=[]
        for name,url in [
            ("Coinbase","https://api.coinbase.com/v2/exchange-rates?currency=USDT"),
            ("CoinGecko","https://api.coingecko.com/api/v3/simple/price?ids=tether&vs_currencies=inr&include_last_updated_at=true")]:
            try:
                with urlopen(Request(url,headers={"User-Agent":"BTC-AutoTrader/1.2"}),timeout=5) as r:
                    raw=json.load(r)
                if name=="Coinbase":
                    if raw["data"]["currency"]!="USDT": raise ValueError("Wrong FX pair")
                    rate=float(raw["data"]["rates"]["INR"])
                else:
                    if not -30<=now-raw["tether"]["last_updated_at"]<=600: raise ValueError("Stale quote")
                    rate=float(raw["tether"]["inr"])
                if not math.isfinite(rate) or rate<=0: raise ValueError("Invalid conversion")
                _rate=(rate,now,name)
                return _rate
            except Exception as exc:
                errors.append(name+" "+str(exc)[:80])
        raise ValueError("INR feed unavailable. "+" / ".join(errors))

def convert(bar,rate):
    return Candle(bar.time,bar.open*rate,bar.high*rate,bar.low*rate,bar.close*rate,bar.volume)


def order_book():
    """One snapshot of resting BTC/USDT orders, best price first."""
    raw = next(iter(get('/Depth', {'pair':PAIR,'count':10}).values()))
    result = {}
    for side in ('bids','asks'):
        rows = [[float(r[0]),float(r[1])] for r in raw[side][:10]]
        if not rows or not all(math.isfinite(v) and v>0 for row in rows for v in row):
            raise ValueError('Invalid book')
        result[side] = sorted(rows, reverse=side=='bids')
    if result['bids'][0][0]>=result['asks'][0][0]:
        raise ValueError('Crossed book')
    return dict(**result, fetched=int(time.time()*1000))


def deribit(method, **params):
    url='https://www.deribit.com/api/v2/public/'+method+'?'+urlencode(params)
    with urlopen(Request(url,headers={'User-Agent':'BTC-AutoTrader/1.2'}),timeout=7) as r:
        payload=json.load(r)
    if 'error' in payload:
        raise ValueError('Deribit market data unavailable')
    return payload['result']


def finite(value):
    try:
        x=float(value)
        return x if math.isfinite(x) else None
    except (ValueError,TypeError):
        return None


def futures_metrics():
    t=deribit('ticker',instrument_name='BTC-PERPETUAL')
    mark,index=finite(t.get('mark_price')),finite(t.get('index_price'))
    return dict(mark_usd=mark,index_usd=index,open_interest_usd=finite(t.get('open_interest')),
                funding_8h=finite(t.get('funding_8h')), basis_pct=100*(mark/index-1) if mark and index else None,
                fetched=int(time.time()*1000))


def options_metrics():
    rows=deribit('get_book_summary_by_currency',currency='BTC',kind='option')
    usable=[]
    for row in rows:
        name=row.get('instrument_name','')
        if name.endswith(('-P','-C')):
            usable.append(row)
    if not usable:
        raise ValueError('No BTC options')
    def total(field,side):
        return sum(finite(r.get(field)) or 0 for r in usable if r['instrument_name'].endswith(side))
    puts,calls=total('volume','-P'),total('volume','-C')
    po,co=total('open_interest','-P'),total('open_interest','-C')
    # Highest reported call volume for an identifiable contract, not a trade suggestion.
    contract=max((r for r in usable if r['instrument_name'].endswith('-C')),key=lambda r:finite(r.get('volume')) or 0)
    result=dict(put_call_volume=puts/calls if calls>0 else None,put_call_oi=po/co if co>0 else None,
                contracts=len(usable),instrument=contract['instrument_name'],mark_iv=finite(contract.get('mark_iv')),
                fetched=int(time.time()*1000))
    try:
        t=deribit('ticker',instrument_name=result['instrument'])
        result['mark_iv']=finite(t.get('mark_iv'))
        result['greeks']={k:finite(t.get('greeks',{}).get(k)) for k in ('delta','gamma','theta','vega')}
    except Exception:
        result['greeks']={}
    return result


def trend_metrics(interval):
    from engine import ema
    bars=candles(interval,200)
    p=[b.close for b in bars]
    fast,slow=ema(p,12)[-1],ema(p,26)[-1]
    return dict(direction='Bullish' if fast>slow else 'Bearish' if fast<slow else 'Flat',
                ema_gap_pct=100*(fast/slow-1),candle_time=bars[-1].time)
