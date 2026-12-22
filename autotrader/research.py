"""Offline CSV backtest and optional chronological Random Forest evaluation."""
import argparse,csv,json,math
from datetime import datetime,timezone
from pathlib import Path
from engine import Candle,Settings,backtest,indicators
import market

DEFAULT_CSV=Path(__file__).resolve().parent.parent/"btc_4h_data_2018_to_2024-2024-12-10.csv"

def load_csv(path):
    out=[]
    with open(path,encoding="utf-8-sig",newline="") as f:
        for row in csv.DictReader(f):
            t=datetime.strptime(row["datetime"],"%d-%m-%Y %H:%M").replace(tzinfo=timezone.utc)
            vals=[float(row[k]) for k in ("open","high","low","close","volume")]
            if not all(math.isfinite(v) and v>0 for v in vals[:4]) or not math.isfinite(vals[4]) or vals[4]<0:
                raise ValueError("Invalid CSV candle")
            out.append(Candle(int(t.timestamp()*1000),*vals))
    if any(b.time<=a.time for a,b in zip(out,out[1:])):
        raise ValueError("CSV must be sorted with unique timestamps")
    return out

def evaluate_ml(bars):
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.metrics import accuracy_score, balanced_accuracy_score
    x,y=[],[]
    for j in range(77,len(bars)-1):
        i=indicators(bars[max(0,j-499):j+1]);p=bars[j].close
        x.append([i["ema12"]/p-1,i["ema26"]/p-1,i["rsi"]/100,i["macd"]/p,
                  i["atr"]/p,i["volume_ratio"],i["cloud_top"]/p-1])
        y.append(int(bars[j+1].close>p))
    split=int(len(x)*.8)
    if split<50 or len(x)-split<10 or len(set(y[:split]))<2:
        raise ValueError("Not enough diverse observations")
    # Embargo the final training observation: its label touches the first test candle.
    train_x,train_y=x[:split-1],y[:split-1]
    model=RandomForestClassifier(n_estimators=100,max_depth=5,min_samples_leaf=10,random_state=42,n_jobs=1)
    model.fit(train_x,train_y)
    test_y=y[split:]
    preds=model.predict(x[split:])
    base=int(sum(train_y)>=len(train_y)/2)
    return dict(train_samples=len(train_y),test_samples=len(test_y),
                holdout_accuracy=float(accuracy_score(test_y,preds)),
                balanced_accuracy=float(balanced_accuracy_score(test_y,preds)),
                majority_baseline=float(accuracy_score(test_y,[base]*len(test_y))),
                note="Direction classification only; not a trading return or integrated execution signal.")

def main():
    p=argparse.ArgumentParser();p.add_argument("--csv",type=Path,default=DEFAULT_CSV)
    p.add_argument("--demo",action="store_true");p.add_argument("--ml",action="store_true")
    p.add_argument("--strategy",choices=["trend","ichimoku","notebook"],default="trend")
    p.add_argument("--limit",type=int,default=1000,help="Most recent rows; 0 for full CSV")
    args=p.parse_args()
    if args.limit<0: p.error("limit must be nonnegative")
    bars=market.demo(limit=args.limit or 1000) if args.demo else load_csv(args.csv)
    if args.limit: bars=bars[-args.limit:]
    result=backtest(bars,Settings(strategy=args.strategy))
    summary={"summary":result["summary"],"benchmark_pct":result["benchmark_pct"],"candles":len(bars),
             "source":"synthetic demo" if args.demo else str(args.csv)}
    if args.ml: summary["ml"]=evaluate_ml(bars)
    print(json.dumps(summary,indent=2,allow_nan=False))

if __name__=="__main__":main()
