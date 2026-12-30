"""Read-only 2026 cache check. Run from the v4 app root in an offline development copy."""
import argparse,collections,json,sys,os
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from app.strategy.data import MarketData
from context_engine import sessions,merge,tf,replay,stamp
from scan_rules import evidence,closed,timestamp

def read(base,sid,october):
    series={}
    for path in sorted((base/f"IDX_I-{sid}").glob("2026-*.csv")):
        if october and path.stem[-2:] not in ("08","09","10"):continue
        for chunk in sessions(MarketData._read(path)):
            if len(chunk) in ((375,) if october else (375,70)):
                day=chunk[0].t.date()
                if day in series:raise ValueError("Duplicate date")
                series[day]=chunk
    if not series:raise ValueError(f"Missing cache for {sid}")
    return series

def episode3(past,now,symbol):
    frame=closed(past+now)
    for n in range(1,76):
        for e in evidence(frame.iloc[:len(frame)-75+n],symbol):
            if e['at']+300==stamp(now[n*5-1].t)+60:yield e

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache",type=Path)
    p.add_argument("--october",action="store_true",help="Only matched October sessions with Aug and Sep warm-up")
    p.add_argument("--ep3",action="store_true",help="Also run Episode 3 bar by bar, which takes longer")
    p.add_argument("--prefix",action="store_true",help="Verify decision-time snapshots for each confirmation")
    args=p.parse_args()
    calendar=json.loads((root/"app/market/events.json").read_text("utf8"))
    all_data={s:read(args.cache,sid,args.october) for s,sid in [("NIFTY",13),("BANKNIFTY",25),("SENSEX",51)]}
    common=set.intersection(*(set(v) for v in all_data.values()))
    for symbol,data in all_data.items():
        daily=[]
        days=[]
        totals=collections.Counter()
        for day in sorted(data):
            now=data[day]
            eligible=(day in common and day.month==10) if args.october else day.month>=4
            if len(daily)>=25 and eligible and len(now)==375:
                past=[b for d in daily[-5:] for b in data[d.t.date()]]
                peers={s:tf(rows[day],5) for s,rows in all_data.items() if args.october and s!=symbol}
                events,context=replay(symbol,daily[-100:],past,now,peers,calendar)
                days.append(day)
                totals.update(e["stage"] for e in events)
                if args.ep3:
                    totals.update("Ep3 "+e["stage"] for e in episode3(past,now,symbol) if e["stage"] in ("Confirmed","Retest"))
                for e in events:
                    if e["stage"]!="Confirmed":continue
                    cut=e["confirmed"]
                    print(symbol,timestamp(cut),e["route"],e["gapMinutes"],"min",e["rr"],"R",
                          next(r["reason"] for r in reversed(events) if r["key"]==e["key"]))
                    if args.prefix:
                        earlier=[b for b in now if stamp(b.t)<cut]
                        peers0={s:bars[:len(earlier)//5] for s,bars in peers.items()}
                        first,_=replay(symbol,daily[-100:],past,earlier,peers0,calendar)
                        assert first==[v for v in events if v["at"]<cut]
            daily.append(merge(now))
        print(symbol,len(days),days[0] if days else None,days[-1] if days else None,dict(totals))

if __name__=="__main__":main()
