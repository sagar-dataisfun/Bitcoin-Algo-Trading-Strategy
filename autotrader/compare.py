"""Compare fixed rules on independent time windows. Run from autotrader/."""
from engine import backtest, Settings
from research import load_csv, DEFAULT_CSV
from datetime import datetime, timezone
import market

def compare(label,bars):
    for strategy in ('notebook','trend','ichimoku','breakout','recovery','guarded'):
        result=backtest(bars,Settings(capital=100000,strategy=strategy,stop=.05,target=.06,drawdown=.01))
        s=result['summary']
        print(label,strategy,len(bars),s['closed_trades'],round(s['return_pct'],3),round(s['max_drawdown'],3),round(result['benchmark_pct'],3),s['halted'],flush=True)
if __name__=='__main__':
    bars=load_csv(DEFAULT_CSV)
    for start,end in [(2018,2021),(2021,2023),(2023,2025)]:
        compare(str(start),[b for b in bars if start<=datetime.fromtimestamp(b.time/1000,timezone.utc).year<end])
    for interval in ('5m','15m','1h'):
        compare(interval,market.candles(interval,1000))
