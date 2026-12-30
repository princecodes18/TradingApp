"""Context 1.0. Indian index research model. Input is closed spot bars, never order data."""
from collections import defaultdict
from datetime import timedelta, timezone
from statistics import median
from math import isfinite
from copy import deepcopy
from app.strategy.bars import Bar

MODEL="Context · 5m · v1"
WINDOWS=((570,690),(810,900))
STEP=timedelta(minutes=1)
MIN_R=1.0
POINT_BUFFER=0.05
MAX_WAIT=10
NEWS_PAD=15

def stamp(t):
    return int(t.replace(tzinfo=timezone.utc).timestamp())

def minute(t):
    return t.hour*60+t.minute

def px(n):
    return f"{n:,.2f}"

def side(s):
    return {1:"Bullish",-1:"Bearish",0:"Neutral"}[s]

def valid(b):
    return all(isfinite(x) and x>0 for x in (b.o,b.h,b.l,b.c)) and b.l<=min(b.o,b.c)<=max(b.o,b.c)<=b.h

def merge(bars):
    return Bar(bars[0].t,bars[0].o,max(b.h for b in bars),min(b.l for b in bars),bars[-1].c)

def tf(bars,width):
    return [merge(bars[i:i+width]) for i in range(0,len(bars)-width+1,width)]

def sessions(rows):
    days=defaultdict(list)
    for b in rows:
        days[b.t.date()].append(b)
    return [days[d] for d in sorted(days)]

def swing(bars,i,s,r=1):
    p=ext(bars[i],s)
    return all(s*(p-ext(bars[k],s))>0 for k in range(i-r,i+r+1) if k!=i)

def ext(b,s):
    return b.h if s>0 else b.l

def extreme(bars,s):
    return max(s*ext(b,s) for b in bars)*s

def gap(a,b,c,s):
    # The middle candle must actually trade across the imbalance.
    lo,hi=(a.h,c.l) if s>0 else (c.h,a.l)
    if hi>lo and (b.c-b.o)*s>0 and b.l<=lo and b.h>=hi:
        return lo,hi

def zones(rows,label):
    for j in range(2,len(rows)):
        if label in ("15m","1h") and rows[j].t.date()!=rows[j-2].t.date():
            continue
        for s in (1,-1):
            z=gap(*rows[j-2:j+1],s)
            if z:
                yield (s,*z,label,rows[j].t,rows[j+1:])

def fresh_gaps(rows,label):
    for s,lo,hi,tfname,t,later in zones(rows,label):
        edge=hi if s>0 else lo
        if not any(s*(ext(b,-s)-edge)<=0 for b in later):
            yield s,lo,hi,tfname,t

def vote(rows):
    """Directional proxy on completed periods only. A double outside raid is ambiguous."""
    a,b,c=rows[-3:]
    if c.h>b.h and c.l<b.l and b.l<=c.c<=b.h:
        return 0,"Both sides taken"
    if c.c>b.h:return 1,"Close above prior high"
    if c.c<b.l:return -1,"Close below prior low"
    if c.l<b.l and c.c>b.l:return 1,"Prior low reclaimed"
    if c.h>b.h and c.c<b.h:return -1,"Prior high rejected"
    if b.l<min(a.l,c.l) and not b.h>max(a.h,c.h):return 1,"Confirmed swing low"
    if b.h>max(a.h,c.h) and not b.l<min(a.l,c.l):return -1,"Confirmed swing high"
    return 0,"Inside range"

def week(t):
    return t.date()-timedelta(days=t.weekday())

def framework(daily,day,plan):
    if len(daily)<25 or daily[-1].t.date()>=day or (day-daily[-1].t.date()).days>7:
        raise ValueError("Need at least 25 prior sessions")
    if any(not valid(b) for b in daily) or any(a.t.date()>=b.t.date() for a,b in zip(daily,daily[1:])):
        raise ValueError("Unordered daily history")
    grouped=defaultdict(list)
    for d in daily:
        if week(d.t)<day-timedelta(days=day.weekday()):
            grouped[week(d.t)].append(d)
    weeks=[merge(r) for r in list(grouped.values())[1:]]
    if len(weeks)<3:raise ValueError("Weekly history incomplete")
    wd,wr=vote(weeks)
    dd,dr=vote(daily)
    reason="Completed periods agree" if dd==wd else "Daily direction with a neutral week"
    direction=dd
    if wd*dd<0:direction,reason=0,"Weekly and daily conflict"
    elif not dd:direction,reason=0,"Daily bias unclear"
    manual=plan.get("bias","auto")
    if manual!="auto":
        direction={"bull":1,"bear":-1,"skip":0}[manual]
        reason="Pre-session plan"
    price=daily[-1].c
    gaps=list(fresh_gaps(daily,"Day"))+list(fresh_gaps(weeks,"Week"))
    candidates=[]
    if direction:
        for j in range(len(daily)-1,-1,-1):
            level=ext(daily[j],direction)
            if direction*(level-price)<=0:continue
            if any(direction*(ext(b,direction)-level)>=0 for b in daily[j+1:]):continue
            label=("PDH" if direction==1 else "PDL") if j==len(daily)-1 else "Daily swing"
            if level==ext(weeks[-1],direction):label="Prior week "+("high" if direction==1 else "low")
            if j==len(daily)-1 or label.startswith("Prior") or (0<j<len(daily)-1 and swing(daily,j,direction)):
                candidates.append((level,label))
        for gs,lo,hi,name,t in gaps:
            edge=lo if direction>0 else hi
            if gs==-direction and direction*(edge-price)>0 and not any(
                direction*(ext(b,direction)-edge)>=0 for b in daily if b.t>t and (name=="Day" or week(b.t)>week(t))):
                candidates.append((edge,name+" imbalance"))
        if plan.get("draw") is not None:
            val=plan["draw"]
            candidates=[(val,"Pre-session draw")] if direction*(val-price)>0 else []
    draw,label=min(candidates,key=lambda q:abs(q[0]-price)) if candidates else (None,"No open draw")
    return dict(bias=side(direction),daily=side(dd),weekly=side(wd),dailyReason=dr,weeklyReason=wr,
                reason=reason,draw=draw,drawType=label,source=manual,priorClose=price,
                weekHigh=weeks[-1].h,weekLow=weeks[-1].l,dayHigh=daily[-1].h,dayLow=daily[-1].l,
                imbalances=[dict(name=n,side=side(d),lo=l,hi=h) for d,l,h,n,_ in gaps[-4:]]),direction

def window(m):
    return next((a for a,z in WINDOWS if a<=m<z),None)

def schedule(calendar,day,plan):
    date=str(day)
    events=[(int(r["time"][:2])*60+int(r["time"][3:5]),r["title"]) for r in calendar.get("events",[]) if r["date"]==date]
    events.extend((int(t[:2])*60+int(t[3:]),"Planned event") for t in plan.get("times",[]))
    covered=calendar.get("mpc_covered_from","9999")<=date<=calendar.get("valid_until","")
    return sorted(events),bool(covered or plan.get("reviewed"))

def blocked(events,first,last):
    return next((name for m,name in events if first<=m+NEWS_PAD and last>=m-NEWS_PAD),None)

def liquidity(bars,htf,prior,s):
    """Levels visible and unbroken at the start of this candle."""
    def available(p,after):
        return not after or s*(extreme(after,s)-p)<=0
    levels=[]
    p=ext(prior,s)
    if available(p,bars):levels.append((p,"PDH" if s>0 else "PDL"))
    if len(bars)>=3:
        p=extreme(bars[:3],s)
        if available(p,bars[3:]):levels.append((p,"ORH" if s>0 else "ORL"))
    for name,seq,r in htf+[("5m",bars,1)]:
        swings=[]
        for i in range(max(r,len(seq)-36),len(seq)-r):
            if not swing(seq,i,s,r):continue
            p=ext(seq[i],s)
            if not available(p,seq[i+1:]):continue
            if name!="5m" and not available(p,[b for b in bars if b.t>=seq[i].t]):continue
            if name=="5m":
                tol=.1*median(b.h-b.l for b in bars[-14:])
                if swings and abs(swings[-1]-p)<=tol:
                    p=max(swings[-1],p) if s>0 else min(swings[-1],p)
                    kind="EQH" if s>0 else "EQL"
                elif 3<=i<len(seq)-3 and swing(seq,i,s,3):kind="Major swing"
                else:
                    swings.append(p)
                    continue
                swings.append(p)
            else:kind=name+" swing"
            levels.append((p,kind))
    return levels

def smt(bars,i,peers,s):
    """Compare the same six preceding 5m bars, never a peer's eventual daily range."""
    if i<3:return "Insufficient bars"
    if s*(ext(bars[i],-s)-extreme(bars[max(0,i-6):i],-s))>=0:return "No new local extreme"
    held=[]
    seen=[]
    for name,other in peers.items():
        if len(other)<=i or any(other[j].t!=bars[j].t for j in range(max(0,i-6),i+1)):continue
        seen.append(name)
        if s*(ext(other[i],-s)-extreme(other[max(0,i-6):i],-s))>=0:held.append(name)
    if held:return "Divergence · "+", ".join(held)+" held"
    return "Peers also broke" if seen else "Peers unavailable"

def impulse_gaps(minutes,j,s):
    """5 down to 1. Only complete triplets with C2 starting inside the shift bar."""
    end=(j+2)*5
    for width in (5,4,3,2,1):
        for m in range(j*5,j*5+5):
            if m%width or m+2*width>end:continue
            a,b,c=[merge(minutes[k:k+width]) for k in (m-width,m,m+width)]
            z=gap(a,b,c,s)
            if not z:continue
            near=z[1] if s>0 else z[0]
            if any((ext(k,-s)-near)*s<=0 for k in minutes[m+2*width:end]):continue
            yield width,z,m+2*width

def setup_levels(bars,j,s,raid,z,targets,draw):
    x=min(range(raid,j),key=lambda k:s*ext(bars[k],-s))
    anchor=ext(bars[x],-s)
    tip=extreme(bars[x:j+2],s)
    eq=(anchor+tip)/2
    i=next((k for k in range(x,raid-1,-1) if s*(bars[k].c-bars[k].o)<0),None)
    ob=None
    obmid=oblow=obhigh=None
    if i is not None:
        last=i
        while i>0 and s*(bars[i-1].c-bars[i-1].o)<0:i-=1
        ob=bars[i].o
        oblow=extreme(bars[i:last+1],-1)
        obhigh=extreme(bars[i:last+1],1)
        obmid=(oblow+obhigh)/2
    lo,hi=z
    inside=ob is not None and lo<=ob<=hi
    ref=ob if inside else (lo+hi)/2
    bodies=[v for bar in bars[x:j+2] for v in (bar.o,bar.c)]
    body_tip,body_start=(max(bodies),min(bodies)) if s>0 else (min(bodies),max(bodies))
    retrace=(body_tip-ref)/(body_tip-body_start) if body_tip!=body_start else None
    stop=round(anchor-s*POINT_BUFFER,2)
    risk=(ref-stop)*s
    candidates=[(p,name) for p,name in targets if s*(p-tip)>0 and s*(draw-p)>=0]
    candidates.append((draw,"Higher-timeframe draw"))
    target,name=min(candidates,key=lambda x:s*(x[0]-ref))
    rr=s*(target-ref)/risk if risk>0 else 0
    return dict(bottom=lo,top=hi,extreme=anchor,tip=tip,mid=eq,reference=ref,ob=ob,
                obLow=oblow,obHigh=obhigh,obMid=obmid,retrace=retrace,
                basis="OB open inside FVG" if inside else "FVG midpoint",stop=stop,
                target=target,targetType=name,risk=round(risk,3),rr=round(rr,3),
                location="Discount" if ref<eq else "Premium" if ref>eq else "Equilibrium"),rr


def replay(symbol,daily,previous,minutes,peers,calendar,plan=None,observations=None):
    """Progress through one session. Higher-timeframe and peer inputs end at each decision."""
    plan=plan or {}
    if not minutes or len(minutes)%5 or len(minutes)>375:
        raise ValueError("Need completed five-minute intervals")
    start=minutes[0].t
    day=start.date()
    if minute(start)!=555 or start.second or any(b.t!=start+STEP*i or not valid(b) for i,b in enumerate(minutes)):
        raise ValueError("Missing or conflicting minutes")
    prev=sessions(previous)
    if len(prev)!=5 or [a[0].t.date() for a in prev]!=[a.t.date() for a in daily[-5:]]:
        raise ValueError("Daily and intraday history disagree")
    for arr in prev:
        if len(arr)%5 or not arr or any(b.t!=arr[0].t+STEP*i or not valid(b) for i,b in enumerate(arr)):
            raise ValueError("Incomplete prior session")
    if observations is None:observations={}
    context,d=framework(daily,day,plan)
    times,covered=schedule(calendar,day,plan)
    context.update(calendar="Reviewed" if plan.get("reviewed") else "Scheduled events only" if covered else "Unverified",
                   news=[f"{m//60:02}:{m%60:02} {name}" for m,name in times],note=plan.get("note",""))
    bars=tf(minutes,5)
    by_tf={w:[b for a in prev for b in tf(a,w)] for w in (15,60)}
    # Discard the unmatched quarter hour of a prior session only for hourly aggregation.
    slow=[]
    for w,name in [(15,"15m"),(60,"1h")]:
        for sign,lo,hi,n,t in fresh_gaps(by_tf[w],name):
            if any((ext(b,-sign)-(hi if sign>0 else lo))*sign<=0 for b in previous if b.t>=t+STEP*w):continue
            slow.append((sign,lo,hi,n,t))
    for sign,lo,hi,n,t in fresh_gaps(daily,"Day"):
        slow.append((sign,lo,hi,n,t))
    active=None
    draw=context["draw"]
    history=[]
    losses=0
    used=set()
    draw_hit=False
    stop_reason=""
    def mark(e,label,passed,note):
        e["checks"].append([label,passed,note])
    def emit(e,stage,b,reason):
        e.update(stage=stage,at=stamp(b.t),reason=reason)
        if not e.get("confirmed"):e["cut"]=stamp(b.t)+300
        history.append(deepcopy(e))
    def finish(e,b,reason):
        emit(e,"Ended",b,reason)
    def frames(k):
        return [("15m",by_tf[15][-36:]+tf(minutes[:k*5],15),1),
                ("1h",by_tf[60][-18:]+tf(minutes[:k*5],60),1)]
    def book(k,s):
        return liquidity(bars[:k],frames(k),daily[-1],s)
    for k,b in enumerate(bars):
        now=minute(b.t)
        close=now+5
        if d and draw is not None and d*(ext(b,d)-draw)>=0:draw_hit=True
        if k%3==0 and k>=9:
            for w in (15,60):
                if k*5%w or k*5<3*w:continue
                seq=tf(minutes[:k*5],w)
                for sign in (1,-1):
                    bounds=gap(*seq[-3:],sign)
                    if bounds:slow.append((sign,*bounds,"15m" if w==15 else "1h",seq[-1].t))
        touched=[z for z in slow if (ext(b,-z[0])-(z[2] if z[0]>0 else z[1]))*z[0]<=0]
        if touched:slow=[z for z in slow if z not in touched]
        event=blocked(times,now,close)
        stop_reason=("Outside study window" if window(now) is None else
                     "Event window · "+event if event else
                     "Calendar needs review" if not covered else
                     "Two stopped examples" if losses>=2 else
                     context["reason"] if not d else
                     "No unconsumed daily objective" if draw is None else
                     "Daily draw reached" if draw_hit else "")
        if active:
            e=active
            s=1 if e["side"]=="bull" else -1
            j=e["i"]
            if e.get("confirmed"):
                if not e.get("touch") and (event or window(now)!=window(555+j*5)):
                    finish(e,b,"Scheduled event" if event else "Window expired")
                    active=None
                    continue
                for m in minutes[k*5:k*5+5]:
                    e["observedMinute"]=stamp(m.t)+60
                    stop=s*(ext(m,-s)-e["stop"])<=0
                    target=s*(ext(m,s)-e["target"])>=0
                    hit=s*(ext(m,-s)-e["reference"])<=0
                    if (target and stop) or (not e.get("touch") and hit and (target or stop)):
                        e["ambiguous"]=True
                        finish(e,b,"Cannot tell · competing levels in one minute")
                        active=None
                        break
                    if not e.get("touch") and target:
                        finish(e,b,"Target first")
                        active=None
                        break
                    if not e.get("touch") and hit:
                        if not m.l<=e["reference"]<=m.h:
                            finish(e,b,"Gap through reference · no verified touch")
                            active=None
                            break
                        e["touch"]=stamp(b.t)
                        e["touchMinute"]=stamp(m.t)+60
                        emit(e,"Retest",b,"Reference touched")
                    if e.get("touch") and (stop or target):
                        if stop:losses+=1
                        finish(e,b,"Boundary reached" if stop else "Target reached after touch")
                        active=None
                        break
                if active and close>=930:
                    finish(e,b,"Session ended")
                    active=None
                continue
            if stop_reason or window(now)!=window(555+j*5):
                finish(e,b,stop_reason or "Window expired")
                active=None
                continue
            if e.get("shift"):
                t=k-1
                targets=book(k+1,s)
                skipped=[]
                levels=None
                for width,z,formed in impulse_gaps(minutes,t,s):
                    levels,rr=setup_levels(bars,t,s,j,z,targets,draw)
                    located=s*(levels["reference"]-levels["mid"])<0
                    if located:break
                    skipped.append(str(width)+"m")
                if levels is None:
                    mark(e,"Imbalance",False,"No fresh 5m to 1m gap in the shift")
                    finish(e,b,"No qualifying displacement gap")
                    active=None
                    continue
                e.update(gapMinutes=width,gapAt=stamp(start+formed*STEP))
                mark(e,"Imbalance",True,f"{width}m · {px(z[0])} to {px(z[1])}")
                e.update(levels)
                if skipped:
                    mark(e,"Gap search",None,", ".join(skipped)+" outside the required half")
                mark(e,"Order block",None,e["basis"]+" · "+px(e["reference"]))
                mark(e,"Location",located,e["location"]+" · midpoint "+px(e["mid"]))
                depth=e["retrace"]
                if depth is not None:
                    note="62–70% overlap" if .62<=depth<=.70 else "62–79% only" if .70<depth<=.79 else "Outside OTE"
                    mark(e,"Body retrace",None,f"{depth:.1%} · {note}")
                validrisk=rr>=MIN_R and e["risk"]>0 and s*(e["target"]-e["mid"])>0
                mark(e,"Risk / reward",validrisk,f"{rr:.2f}R · {e['targetType']} {px(e['target'])}")
                clean=(s*(ext(b,-s)-e["extreme"])>0 and s*(ext(bars[t],-s)-e["extreme"])>0
                       and s*(b.c-e["reference"])>0)
                if not clean or not located or not validrisk or window(close)!=window(now) or blocked(times,close,close+1):
                    why=("Impulse invalidated" if not clean else "Wrong half of the displacement leg" if not located
                         else "Insufficient room to target" if not validrisk else "No execution window left")
                    finish(e,b,why)
                    active=None
                    continue
                e.update(confirmed=stamp(b.t)+300,cut=stamp(b.t)+300)
                emit(e,"Confirmed",b,"Context aligned · waiting for a return")
                continue
            x=min(range(j,k),key=lambda a:s*ext(bars[a],-s))
            swing_index=next((a for a in range(x-1,max(0,x-31),-1) if swing(bars,a,s)),None)
            if (k>=5 and swing_index is not None and s*(b.c-ext(bars[swing_index],s))>0 and
                    s*(bars[k-1].c-ext(bars[swing_index],s))<=0):
                threshold=median(abs(q.c-q.o) for q in bars[max(0,k-5):k])
                body=s*(b.c-b.o)
                strength=body>threshold and body>=.65*(b.h-b.l)
                reclaim=s*(b.c-e["level"])>0
                e.update(swing=stamp(bars[swing_index].t),swingPrice=ext(bars[swing_index],s),
                         closeBeyond=True,displacement=strength)
                mark(e,"Swing close",True,"Through "+px(e["swingPrice"]))
                mark(e,"Displacement",strength,f"Body {body:.2f} · prior median {threshold:.2f}")
                mark(e,"Reclaim",reclaim,"Back through "+px(e["level"]) if reclaim else "Run continued")
                if not strength or not reclaim or s*(ext(b,-s)-ext(bars[x],-s))<=0:
                    finish(e,b,"Weak displacement" if not strength else "Level not reclaimed" if not reclaim else "Ambiguous new extreme")
                    active=None
                else:
                    e["shift"]=stamp(b.t)
                    emit(e,"Shift",b,"Displaced through swing · awaiting gap")
                continue
            if k-j>=MAX_WAIT:
                finish(e,b,"No closing shift within 10 bars")
                active=None
            continue
        if k<3 or window(now) is None:continue
        hits=[]
        for s in (1,-1):
            levels=book(k,-s)
            swept=[(p,n) for p,n in levels if s*(ext(b,-s)-p)<0 and s*(bars[k-1].c-p)>=0]
            if swept:
                p,n=min(swept,key=lambda q:s*q[0])
                hits.append((s,p,n,"Raid"))
        dual=len(hits)>1
        if not hits:
            for sign,lo,hi,label,origin in touched:
                if sign!=d or b.h<lo or b.l>hi or sign*(b.c-(lo if sign>0 else hi))<=0:continue
                hits.append((sign,hi if sign>0 else lo,label+" gap","Old gap"))
                break
        if not hits:continue
        s,p,n,route=next((v for v in hits if v[0]==d),hits[0])
        key=f"c1-{symbol}-{stamp(b.t)}"
        if key in used:continue
        used.add(key)
        if key not in observations:
            observations[key]=smt(bars,k,peers,s)
        divergence=observations[key]
        e=dict(key=key,i=k,variant="context",model=MODEL,symbol=symbol,side="bull" if s==1 else "bear",
               pool=n,level=p,raid=stamp(b.t),route=route,ambiguous=dual,checks=[],smt=divergence,
               open=bars[0].o,context=deepcopy(context),riskFactor=.5 if losses else 1)
        mark(e,"Bias",d==s,context["weekly"]+" week · "+context["daily"]+" day · "+context["reason"])
        mark(e,"Draw",bool(draw and not draw_hit),context["drawType"]+(" "+px(draw) if draw else ""))
        mark(e,"Session",not event and covered,event or context["calendar"])
        mark(e,route,not dual,n+" · "+px(p))
        mark(e,"Session open",None,("Opposing leg seen" if s*(extreme(bars[:k+1],-s)-bars[0].o)<0 else "No opposing leg")+" · "+px(bars[0].o))
        mark(e,"SMT",None,divergence)
        if stop_reason or dual or s!=d:
            finish(e,b,stop_reason or ("Both sides crossed" if dual else "Against daily bias"))
            continue
        emit(e,"Watching",b,"Waiting for a closing shift")
        active=e
    context.update(asof=stamp(bars[-1].t)+300,drawHit=draw_hit,losses=losses,
                   state=active["stage"] if active else stop_reason or "Waiting for a raid or gap",
                   price=bars[-1].c)
    return history,context
