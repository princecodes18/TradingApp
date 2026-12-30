"""Isolated context reader and journal. Uses only market data and the research archive."""
import json,math,re,threading,time
from datetime import date,datetime,timedelta
from pathlib import Path
from urllib.parse import quote
from flask import abort,jsonify,request
from context_engine import replay,tf,stamp,valid,minute,MODEL
from scan_rules import SYMBOLS,timestamp
from scan_worker import validate_back,check_minutes
from scan_store import pack,unpack
from oppo_charts import api,INDEX,checked,DataError

def daily_history(sym,day,token):
    key=quote(INDEX[sym],safe="")
    path=f"/v3/historical-candle/{key}/days/1/{day-timedelta(days=1)}/{day-timedelta(days=155)}"
    data=api(token,path)
    lookup={}
    for row in data["candles"]:
        b=checked(datetime.fromisoformat(row[0]),row[1:5])
        d=b.t.date()
        if d>=day or (d in lookup and lookup[d]!=b):
            raise DataError("Unexpected daily candle date or conflict.")
        lookup[d]=b
    return [lookup[d] for d in sorted(lookup)]

def normalize(payload):
    if not isinstance(payload,dict):raise ValueError
    bias=payload.get("bias","auto")
    if bias not in ("auto","bull","bear","skip"):raise ValueError
    note=payload.get("note","")
    reviewed=payload.get("reviewed",False)
    times=payload.get("times",[])
    if (not isinstance(note,str) or len(note)>220 or type(reviewed)!=bool or not isinstance(times,list)
        or len(times)>16 or any(not isinstance(t,str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",t) for t in times)):
        raise ValueError
    draw=payload.get("draw")
    if draw is not None:
        if bias not in ("bull","bear") or type(draw) not in (int,float) or not math.isfinite(draw) or not 0<draw<1_000_000:raise ValueError
    return dict(bias=bias,draw=draw,times=sorted(set(times)),note=note.strip(),reviewed=reviewed)

class Context:
    def __init__(self,worker):
        self.worker=worker
        self.store=worker.store
        self.calendar=json.loads((Path(__file__).parent/"app/market/events.json").read_text("utf8"))
        self.status={}
        self.processed={}
        self.delay={}
        self.last_config=None
        self.thread=None
        self.halt=threading.Event()
        with self.store.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS context_plan(day TEXT,symbol TEXT,body TEXT,PRIMARY KEY(day,symbol));
                CREATE TABLE IF NOT EXISTS context_day(day TEXT,symbol TEXT,daily TEXT,plan TEXT,events TEXT,
                     smt TEXT,snapshot TEXT,PRIMARY KEY(day,symbol));
                CREATE TABLE IF NOT EXISTS context_events(
                    id INTEGER PRIMARY KEY, key TEXT, symbol TEXT, day TEXT, stage TEXT,
                    body TEXT, recorded TEXT, alert TEXT, UNIQUE(key,stage));
                CREATE INDEX IF NOT EXISTS context_day_log ON context_events(day,id);
                CREATE INDEX IF NOT EXISTS context_recent ON context_events(alert) WHERE alert IS NOT NULL;
            """)

    def start(self):
        if self.thread and self.thread.is_alive():return
        self.processed.clear()
        self.halt.clear()
        self.thread=threading.Thread(target=self.loop,name="ict-context",daemon=True)
        self.thread.start()

    def stop(self):
        self.halt.set()
        if self.thread:self.thread.join(timeout=2)

    def loop(self):
        while not self.halt.is_set():
            try:self.cycle()
            except Exception:self.status={s:"Context unavailable · retrying" for s in SYMBOLS}
            self.halt.wait(2)

    def cycle(self):
        now=self.worker.clock()
        mode,token=self.worker.config()
        day=now.date()
        if self.last_config!=(mode,token,day):
            self.processed.clear()
            self.delay.clear()
            self.status={}
            self.last_config=mode,token,day
        states=self.worker.snapshot()
        for sym in SYMBOLS:
            if self.halt.is_set():return
            snap=states[sym]
            if mode!="upstox" or not token:
                self.status[sym]="Select Upstox in Chart data"
                continue
            if snap.get("error") or not snap.get("last") or snap.get("state") not in ("Market closed","Saved close","Live"):
                if snap.get("error") or snap.get("state") in ("Paused","Catching up","Warming up"):
                    self.processed.pop(sym,None)
                self.status[sym]="Feed paused" if snap.get("error") else "Awaiting completed candles"
                continue
            until=datetime.fromisoformat(snap["last"])
            if until.date()!=day:continue
            if until==self.processed.get(sym):
                self.status[sym]=""
                continue
            if time.monotonic()<self.delay.get(sym,0):continue
            try:
                self.status[sym]="Checking context"
                self.advance(sym,token,until,snap["state"]=="Live" and snap.get("providerDelay") is not None)
                self.processed[sym]=until
                self.status[sym]=""
            except DataError as exc:
                self.processed.pop(sym,None)
                self.status[sym]=str(exc)
                self.delay[sym]=time.monotonic()+max(30,exc.retry_after)
            except Exception:
                self.processed.pop(sym,None)
                self.status[sym]="Check daily history and session completeness · retry in 60 s"
                self.delay[sym]=time.monotonic()+60

    def advance(self,sym,token,until,live):
        day=until.date()
        key=(str(day),sym)
        with self.store.db() as db:
            saved=db.execute("SELECT * FROM context_day WHERE day=? AND symbol=?",key).fetchone()
            manual=db.execute("SELECT body FROM context_plan WHERE day=? AND symbol=?",key).fetchone()
        if saved:
            old=json.loads(saved["snapshot"])
            if old["asof"]>=stamp(until):return
            daily=unpack(saved["daily"])
            plan=json.loads(saved["plan"])
            calendar=json.loads(saved["events"])
            smt=json.loads(saved["smt"])
        else:
            daily=daily_history(sym,day,token)
            plan=json.loads(manual[0]) if manual else {}
            calendar=self.calendar
            smt={}
        all_rows=self.store.minutes(sym,day,6)
        prev=[b for b in all_rows if b.t.date()<day]
        validate_back(prev,day)
        today=[b for b in all_rows if b.t.date()==day and b.t<until]
        start=until.replace(hour=9,minute=15)
        count=minute(until)-555
        check_minutes(today,start,count)
        peers={}
        for peer in SYMBOLS:
            if peer==sym:continue
            try:
                m=[b for b in self.store.minutes(peer,day,1) if start<=b.t<until]
                check_minutes(m,start,len(m))
                if m and all(valid(b) for b in m):peers[peer]=tf(m,5)
            except (DataError,ValueError,TypeError,IndexError):pass
        events,snapshot=replay(sym,daily,prev,today,peers,calendar,plan,smt)
        seen=self.worker.clock()
        if self.halt.is_set() or self.worker.config()!=("upstox",token) or seen.date()!=day:
            raise DataError("Source changed during replay")
        latest=self.worker.snapshot()[sym]
        fresh=(live and latest.get("state")=="Live" and not latest.get("error") and
               latest["last"]==until.isoformat(timespec="minutes") and
               self.processed.get(sym)==until-timedelta(minutes=5) and
               saved is not None and old["asof"]==stamp(until)-300 and
               0<=(seen-until).total_seconds()<=60)
        recorded=seen.isoformat(timespec="seconds")
        with self.store.db() as db:
            for e in events:
                if saved and e["at"]+300<=old["asof"]:continue
                alert=recorded if fresh and e["stage"]=="Confirmed" and e["confirmed"]==stamp(until) else None
                body=json.dumps(dict(e,recorded=recorded,alert=alert),allow_nan=False)
                db.execute("INSERT OR IGNORE INTO context_events(key,symbol,day,stage,body,recorded,alert) VALUES(?,?,?,?,?,?,?)",
                           (e["key"],sym,str(day),e["stage"],body,recorded,alert))
            db.execute("INSERT OR REPLACE INTO context_day VALUES(?,?,?,?,?,?,?)",(*key,pack(daily),json.dumps(plan),
                       json.dumps(calendar),json.dumps(smt),json.dumps(snapshot,allow_nan=False)))

    def summary(self,day,result):
        with self.store.db() as db:
            snapshots={r["symbol"]:json.loads(r["snapshot"]) for r in db.execute("SELECT symbol,snapshot FROM context_day WHERE day=?",(day,))}
            days=[r[0] for r in db.execute("SELECT DISTINCT day FROM context_day ORDER BY day DESC LIMIT 180")]
        rows=self.store.groups(day,context=True)
        for row in rows:
            for f in ("trail","context","checks"):row.pop(f,None)
        result["events"].extend(rows)
        result["days"]=sorted(set(days+result["days"]),reverse=True)[:180]
        result.update(context=snapshots,contextStatus=dict(self.status) if str(self.worker.clock().date())==day else {})

    def plan_route(self):
        try:
            day=date.fromisoformat(request.args["day"])
            sym=request.args["symbol"]
            if sym not in SYMBOLS:raise ValueError
            body=normalize(request.get_json(silent=True)) if request.method=="POST" else None
        except (KeyError,TypeError,ValueError,OverflowError):abort(400)
        key=str(day),sym
        with self.store.db() as db:
            now=self.worker.clock()
            locked=(day<now.date() or day==now.date() and minute(now)>=555
                    or bool(db.execute("SELECT 1 FROM context_day WHERE day=? AND symbol=?",key).fetchone()))
            if body is not None:
                if locked:abort(409)
                if (day-now.date()).days>31:abort(400)
                db.execute("INSERT OR REPLACE INTO context_plan VALUES(?,?,?)",(*key,json.dumps(body)))
            row=db.execute("SELECT body FROM context_plan WHERE day=? AND symbol=?",key).fetchone()
        return jsonify(plan=json.loads(row[0]) if row else normalize({}),locked=locked)
