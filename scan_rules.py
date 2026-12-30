"""Closed-bar projection of the phone chart. All times are IST wall clock, as in ict_chart."""
from datetime import datetime, timedelta, timezone
from app.ict_chart import bars_to_frame, ict
from app.ict_engine import Bars, DEFAULT, liquidity_inputs, ep3_setups
from oppo_charts import INDEX

SYMBOLS = ("NIFTY", "BANKNIFTY", "SENSEX")
EXCHANGES = {s: INDEX[s].partition("_")[0] for s in SYMBOLS}
MODEL = "Ep3 · 5m · v1"


def timestamp(t):
    return datetime.fromtimestamp(t, timezone.utc).replace(tzinfo=None)


def closed(minutes, interval=5):
    # Match the chart's IST bucket boundaries for both exchanges.
    result = ict.resample_htf(bars_to_frame(minutes), f"{interval}min", ict.NSE)
    return result.loc[result.complete, ["open", "high", "low", "close", "volume"]]


def chart_rows(frame):
    return [[int(t.timestamp()) if t.tzinfo else int(t.tz_localize("UTC").timestamp()),
             *map(float,row[:4])] for t,row in zip(frame.index,frame.itertuples(index=False,name=None))]


def inputs(frame):
    b = Bars(frame, DEFAULT)
    hi,lo,_,levels,*_ = liquidity_inputs(frame,b,DEFAULT)
    pdh = {lv.origin:lv.price for lv in levels if lv.kind=="PDH"}
    pdl = {lv.origin:lv.price for lv in levels if lv.kind=="PDL"}
    today = [lv for lv in levels if lv.hit is not None and lv.hit>=b.first[-1]]
    trace = []
    ep3_setups(b,today,hi,lo,pdh,pdl,DEFAULT,trace=trace)
    return b,trace


def evidence(frame,symbol,end=False):
    """Return current session snapshots. Observer output never enters the engine's decisions."""
    if len(frame)<5:
        return []
    b,trace = inputs(frame)
    n = b.n-1
    model = f"Ep3 · {EXCHANGES[symbol]} 5m · v1"
    events=[]
    for tr in trace:
        lv,m,st = tr['level'],tr['shift'],tr['setup']
        j=int(lv.hit)
        up=lv.side=="ssl"
        side="bull" if up else "bear"
        raid=b.T(j)
        key=f"e1-{symbol}-{side}-{raid}-{lv.kind}-{b.T(lv.origin)}"
        event=dict(key=key,model=model,symbol=symbol,side=side,raid=raid,pool=lv.kind,
                   level=float(lv.price),stage="Watching",at=raid,cut=raid+300,
                   reason="Liquidity taken · waiting for a shift",ambiguous=False)
        events.append(event)
        if not m:
            if "duplicate" in tr:
                event.update(stage="Ended",at=b.T(tr["duplicate"]),reason=tr["reason"])
            elif n>=j+DEFAULT.ep3_window or end:
                event.update(stage="Ended",at=b.T(min(n,j+DEFAULT.ep3_window)),reason="No shift in window")
            event["cut"]=event["at"]+300
            continue
        t=m['bar']
        z=t+1
        shift=b.T(t)
        event.update(stage="Shift",at=shift,shift=shift,swing=b.T(m["swing"]),
                     swingPrice=m['price'],closeBeyond=bool(b.c[t]>m['price'] if up else b.c[t]<m['price']),
                     displacement=bool(b.disp_bull[t] if up else b.disp_bear[t]),
                     cut=shift+300,reason="Waiting for the third candle")
        if not st:
            if z<=n or end:
                event.update(stage="Ended",at=b.T(z),cut=b.T(z)+300,
                             reason=tr["reason"] if z<=n else "Session ended before gap")
            continue
        bottom,top=(b.h[t-1],b.l[z]) if up else (b.h[z],b.l[t-1])
        event.update(stage="Confirmed",at=st["time"],cut=st["time"]+300,confirmed=st["time"]+300,
                     reference=st["entry"],basis=st["entry_basis"],target=st["tp1"],stop=st["stop"],
                     extreme=tr["extreme"],bottom=float(bottom),top=float(top),reason="Three-candle gap confirmed")
        if st["fill_time"] is not None:
            event.update(stage="Retest",at=st["fill_time"],touch=st["fill_time"],reason="Reference touched")
        terminal=st["status"] not in ("pending","filled")
        if terminal or end:
            reason={"invalidated":"Close beyond raid extreme","stopped":"Boundary reached",
                    "missed (target before fill)":"Target first","TP1 hit":"Target reached after touch"}.get(st["status"],"Session ended")
            event.update(stage="Ended",at=st["end_time"],reason=reason)
        if terminal:
            q=b.times.index(st['end_time'])
            target=b.h[q]>=st['tp1'] if up else b.l[q]<=st['tp1']
            touch=b.l[q]<=st['entry'] if up else b.h[q]>=st['entry']
            boundary=b.l[q]<=st['stop'] if up else b.h[q]>=st['stop']
            if (target and (boundary or (touch and (not st["fill_time"] or st["fill_time"]==b.T(q))))) or (
                    touch and (boundary or st["status"]=="invalidated") and (not st["fill_time"] or st["fill_time"]==b.T(q))):
                event.update(ambiguous=True,reason="Cannot tell · competing levels in one bar")
        if event.get('ambiguous') and event.get('touch')==event['at']:
            event.pop('touch',None)
    return events


def compare(minutes, case):
    """Educational comparison using only the historical cutoff. Never called in scanner loop."""
    cutoff=timestamp(case["cut"])
    prior=[b for b in minutes if b.t<cutoff]
    context=closed(prior,15)
    detail=closed(prior,2)
    candidates=[]
    if len(detail)>=5 and detail.index[-1].date()==cutoff.date():
        b,trace=inputs(detail)
        for tr in trace:
            st=tr["setup"]
            if st and st["side"]==case["side"] and case["raid"]-60<=st["sweep_time"]<case["raid"]+300:
                candidates.append(st["time"]+120)
    return dict(context=chart_rows(context.tail(24)),detail=chart_rows(detail.tail(50)),
                matches=candidates,agrees=bool(candidates)==bool(case.get("confirmed")))
