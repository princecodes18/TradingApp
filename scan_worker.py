"""One phone worker, no account dependencies. Read completed Upstox minutes only."""
import math
import threading
import time
from datetime import datetime, timedelta
from app.ict_chart import SESSION_OPEN, SESSION_CLOSE, ist_now
from app.market.calendar import session_rules
from oppo_charts import DataError
from scan_rules import SYMBOLS, EXCHANGES, closed, evidence, timestamp

MIN=timedelta(minutes=1)
STEP=MIN*5


def check_minutes(bars,start,count):
    if len(bars)!=count or any(b.t!=start+i*MIN for i,b in enumerate(bars)):
        raise DataError("Missing or delayed minutes · scanning paused")


def display_values(today,previous):
    close=today[-1].c
    return dict(price=close,change=round(close-previous,2) if previous is not None else None,
                trend=[b.c for b in today[4::5]][-32:])


def valid_price(b):
    return (all(type(p) in (int,float) and math.isfinite(p) and p>0 for p in (b.o,b.h,b.l,b.c))
            and b.l<=min(b.o,b.c)<=max(b.o,b.c)<=b.h)


def validate_back(back,day):
    by={}
    for row in back:
        if row.t.date()>=day:
            raise DataError("Unexpected historical timestamp")
        by.setdefault(row.t.date(),[]).append(row)
    if len(by)!=5:
        raise DataError("Need five complete prior sessions")
    for d,rows in by.items():
        # The chart uses regular 09:15 to 15:30 buckets. Accept known short
        # sessions only when all their constituent minutes are contiguous.
        short=session_rules(d).get("special")
        count=len(rows) if short else 375
        if count%5 or count>375:
            raise DataError("Incomplete prior session")
        check_minutes(rows,rows[0].t if short else datetime.combine(d,SESSION_OPEN),count)


class Worker:
    def __init__(self,archive,quotes,config,calendar,clock=ist_now):
        self.store,self.quotes,self.config=archive,quotes,config
        self.calendar,self.clock=calendar,clock
        self.status={s:dict(state="Starting") for s in SYMBOLS}
        self.cache={}
        self.stop_event=threading.Event()
        self.thread=None
        self.context=None
        self.last_config=None
        self.market_date=None
        self.next_tick={}
        self.failures={}
        self.last_loop=None

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread=threading.Thread(target=self.loop,name="ict-scanner",daemon=True)
        self.thread.start()
        if self.context:self.context.start()

    def stop(self):
        self.stop_event.set()
        if self.context:self.context.stop()
        if self.thread:
            self.thread.join(timeout=2)

    def loop(self):
        while not self.stop_event.is_set():
            try:
                self.cycle()
            except Exception:
                for sym in SYMBOLS:
                    self.set(sym,"Paused",error="Scanner unavailable · retrying")
            self.stop_event.wait(2)

    def set(self,sym,state,**items):
        self.status[sym]={**self.status[sym],"state":state,"error":"","retryAt":None,**items}

    def restore_close(self,sym,start,finish):
        """Display a completed local session only. Never pass it to the live detector."""
        try:
            bars=self.store.minutes(sym,start.date(),2)
            count=(finish-start)//MIN
            today=[b for b in bars if b.t.date()==start.date()]
            check_minutes(today,start,count)
            if not all(valid_price(b) for b in today):
                return False
            before=[b for b in bars if b.t.date()<start.date()]
            prior=before[-1].c if before and valid_price(before[-1]) else None
        except (DataError,ValueError,TypeError,IndexError,OverflowError):
            return False
        self.set(sym,"Saved close",saved=True,last=finish.isoformat(timespec="minutes"),
                 checked=None,scanMs=None,**display_values(today,prior))
        return True

    def retry(self,sym,finish,exc):
        now=self.clock()
        closed_session=now>=finish
        attempt=self.failures.get(sym,0)
        self.failures[sym]=min(attempt+1,5)
        delay=min(300,15*(2**attempt)) if closed_session else 6
        delay=max(delay,getattr(exc,"retry_after",0))
        retry_at=now+timedelta(seconds=delay)
        self.next_tick[sym]=retry_at
        self.set(sym,"Market closed" if closed_session else "Paused",
                 error=str(exc),retryAt=retry_at.isoformat(timespec="seconds"))

    def snapshot(self):
        now=self.clock()
        values={s:dict(v,exchange=EXCHANGES[s]) for s,v in self.status.items()}
        if self.last_loop and (now-self.last_loop).total_seconds()>100:
            for row in values.values():
                row.update(state="Paused",error="Worker overdue · check phone")
        return values

    def cycle(self):
        now=self.clock()
        self.last_loop=now
        mode,token=self.config()
        day=now.date()
        if self.last_config!=(mode,token) or day!=self.market_date:
            self.cache.clear()
            self.next_tick.clear()
            self.failures.clear()
            self.last_config=(mode,token)
            self.market_date=day
            self.status={s:dict(state="Starting") for s in SYMBOLS}
            self.session=None
        start=datetime.combine(day,SESSION_OPEN)
        finish=datetime.combine(day,SESSION_CLOSE)
        message=None
        if mode!="upstox" or not token:
            message="Select Upstox in Chart data"
        elif now<start or day.weekday()>4:
            message="Market closed"
        else:
            if self.session is None:
                self.session=self.calendar.is_trading_day(day)
            if not self.session:
                message="Market closed"
            elif now < start+STEP:
                message="Awaiting first close"
        if message:
            for sym in SYMBOLS:
                self.set(sym,message)
            return
        until=start+min((now-start)//STEP,75)*STEP
        for sym in SYMBOLS:
            if self.stop_event.is_set():
                return
            self.last_loop=self.clock()
            if self.last_loop.date()!=day or self.config()!=(mode,token):
                return
            if self.next_tick.get(sym,datetime.min)>self.last_loop:
                continue
            try:
                if not (until==finish and sym not in self.cache and self.restore_close(sym,start,finish)):
                    self.advance(sym,token,until,finish)
                self.failures.pop(sym,None)
                self.next_tick[sym]=until+STEP if until<finish else start+timedelta(days=1)
            except DataError as exc:
                self.retry(sym,finish,exc)
            except Exception:
                self.retry(sym,finish,DataError("Could not validate candles or save history",12))

    def advance(self,sym,token,until,finish):
        day=until.date()
        start=datetime.combine(day,SESSION_OPEN)
        count=(until-start)//MIN
        warm=sym not in self.cache
        if warm:
            self.set(sym,"Warming up")
        back,daybars=self.quotes.scanner_rows(token,sym,self.clock(),warm)
        arrived=self.clock()
        if self.config()!=("upstox",token):
            raise DataError("Data source changed")
        today=[b for b in daybars if b.t<until]
        check_minutes(today,start,count)
        if warm:
            validate_back(back,day)
            previous=self.store.minutes(sym,day,1)
            if previous and previous[-1].t.date()!=day:
                previous=[]
            for old_day in {b.t.date() for b in back}:
                stored=self.store.minutes(sym,old_day,1)
                if stored and stored[-1].t.date()==old_day:
                    same=[b for b in back if b.t.date()==old_day]
                    if stored!=same[:len(stored)]:
                        raise DataError("Historical revision · prior session differs")
        else:
            back,previous=self.cache[sym]
        if previous!=today[:len(previous)]:
            raise DataError("Revised minutes · original evidence preserved")
        last=len(previous)
        if last<count:
            self.set(sym,"Catching up" if count-last>5 else "Checking")
            frame=closed(back+today)
            start_idx=len(frame)-count//5
            for n in range(last+5,count+1,5):
                if self.stop_event.is_set():
                    return
                if self.config()!=("upstox",token):
                    raise DataError("Data source changed")
                begin=time.monotonic()
                batch=frame.iloc[:start_idx+n//5]
                closing=start+n*MIN==finish
                rows=evidence(batch,sym)
                seen=self.clock()
                # Startup, catch-up, stale or late bars are always history.
                live=(not warm and count-last==5 and n==count and
                      until<finish and 0<=(seen-until).total_seconds()<=60)
                changed=[r for r in rows if timestamp(r["at"])+STEP==start+n*MIN]
                if closing:
                    for r in rows:
                        if r["stage"]!="Ended":
                            reason="Session ended" if r.get("confirmed") else (
                                "Session ended before gap" if r.get("shift") else "No shift in window")
                            changed.append(dict(r,stage="Ended",at=int(batch.index[-1].tz_localize("UTC").timestamp()),
                                                reason=reason,cut=r["cut"] if r.get("confirmed") else int(batch.index[-1].tz_localize("UTC").timestamp())+300))
                # A previously watched level can merge into a later equal level.
                # Preserve its observed stages and account for superseded watches.
                if n==last+5:
                    active={x["key"]:x for x in self.store.groups(day) if x["symbol"]==sym and x["stage"]!="Ended"}
                keys={r["key"] for r in rows}
                for key,item in list(active.items()):
                    if key not in keys:
                        frozen=dict(item)
                        frozen.pop("trail",None)
                        frozen.update(stage="Ended",reason="Level reclassified · evidence retained",
                                      at=int(batch.index[-1].tz_localize("UTC").timestamp()))
                        changed.append(frozen)
                for r in changed:
                    if r["stage"]=="Ended":
                        active.pop(r["key"],None)
                    else:
                        active[r["key"]]=r
                self.store.record(sym,today[:n],back if n==last+5 else [],changed,seen,live,
                                  round((time.monotonic()-begin)*1000))
                if n<count:
                    self.stop_event.wait(.025)
        self.cache[sym]=(back,today)
        now=self.clock()
        self.store.timing(sym,until,None if warm or count-last!=5 else (arrived-until).total_seconds(),
                          round((now-arrived).total_seconds()*1000))
        self.set(sym,"Market closed" if until>=finish else "Live",
                 last=until.isoformat(timespec="minutes"),checked=now.isoformat(timespec="seconds"),
                 providerDelay=None if warm or count-last!=5 else round((arrived-until).total_seconds(),1),
                 scanMs=round((now-arrived).total_seconds()*1000),
                 saved=False,**display_values(today,back[-1].c))
