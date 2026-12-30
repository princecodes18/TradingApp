"""Private OPPO chart providers. Keep broker sessions separate from chart settings."""
import math,os,re,time,threading
from datetime import datetime,date,timedelta
from pathlib import Path
from urllib.parse import quote
import requests
from flask import request,render_template,jsonify,redirect,abort
from app.ict_chart import (TIMEFRAMES, INSTRUMENTS, SESSION_OPEN, SESSION_CLOSE,
                           IST, ist_now, chart_payload, epoch)
from app.strategy.bars import Bar
from app.strategy.data import MarketData,clean_session_bars
from app.dhan.instruments import valid_symbol
from app.dhan.client import DhanClient

INDEX={"NIFTY":"NSE_INDEX|Nifty 50","BANKNIFTY":"NSE_INDEX|Nifty Bank",
       "FINNIFTY":"NSE_INDEX|Nifty Fin Service","MIDCPNIFTY":"NSE_INDEX|NIFTY MID SELECT",
       "SENSEX":"BSE_INDEX|SENSEX"}

class DataError(Exception):
    def __init__(self,message,retry_after=0):
        super().__init__(message)
        self.retry_after=retry_after

def api(token,path,params=None):
    try:
        r=requests.get("https://api.upstox.com"+path,params=params,
                       headers={"Accept":"application/json","Authorization":"Bearer "+token},
                       timeout=(4,10),allow_redirects=False)
        if r.status_code in (401,403):
            raise DataError(f"Upstox denied access ({r.status_code}). Check the Analytics Token and permissions in Chart data.",300)
        if r.status_code==429:
            wait=r.headers.get("Retry-After","")
            raise DataError("Upstox rate limit.",max(60,int(wait)) if wait.isdigit() and len(wait)<=5 else 60)
        if r.status_code!=200: raise DataError(f"Upstox request failed (HTTP {r.status_code}).")
        body=r.json()
        if body["status"]=="success":return body["data"]
    except requests.Timeout:
        raise DataError("Upstox request timed out.") from None
    except requests.ConnectionError:
        raise DataError("Could not connect to Upstox.") from None
    except (ValueError,KeyError,TypeError):
        raise DataError("Incomplete or unreadable Upstox response.") from None
    except requests.RequestException:
        raise DataError("Upstox request interrupted.") from None
    raise DataError("Upstox did not return usable data.")

def checked(t,prices):
    if t.tzinfo is None: raise ValueError()
    stamp=t.astimezone(IST).replace(tzinfo=None)
    o,h,l,c=map(float,prices)
    if (stamp.second or stamp.microsecond or not all(math.isfinite(x) and x>0 for x in (o,h,l,c))
        or not l<=min(o,c)<=max(o,c)<=h): raise ValueError()
    return Bar(stamp,o,h,l,c)

def candles(token,path):
    try:
        raw=api(token,"/v3/historical-candle/"+path)["candles"]
        rows = {}
        for v in raw:
            b = checked(datetime.fromisoformat(v[0]), v[1:5])
            if b.t in rows and rows[b.t] != b:
                raise DataError("Conflicting Upstox candles. Waiting for a clean response.")
            rows[b.t] = b
        return clean_session_bars(list(rows.values()), 1)
    except (ValueError,IndexError,TypeError,KeyError,OverflowError):
        raise DataError("Unrecognized Upstox candle response.") from None

def current(token,key):
    raw=api(token,"/v3/market-quote/ohlc",{"instrument_key":key,"interval":"I1"})
    try:
        item=next(q for q in raw.values() if q.get("instrument_token")==key)
        x=item["live_ohlc"]
        ts=int(x["ts"])
        t=datetime.fromtimestamp(ts/1000 if ts>10**11 else ts,IST)
        return checked(t,[x[name] for name in ("open","high","low","close")])
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError,OSError,StopIteration):
        raise DataError("No current one-minute quote for this symbol.") from None

def in_session(now):
    return now.weekday()<5 and SESSION_OPEN<=now.time()<SESSION_CLOSE

def trim(bars,n,end):
    dates=set(sorted({x.t.date() for x in bars if x.t.date()<=end})[-n:])
    return [b for b in bars if b.t.date() in dates]

def offline(state,sym,n,end):
    if sym not in INSTRUMENTS:return []
    sid,seg,_=INSTRUMENTS[sym]
    folder=state/"cache"/(seg+"-"+sid)
    bars=[]
    for path in sorted(folder.glob("????-??.csv"),reverse=True):
        if path.stem>end.strftime("%Y-%m"):continue
        try: bars.extend(b for b in MarketData._read(path) if b.t.date()<=end)
        except (OSError,ValueError,IndexError): continue
        if len({b.t.date() for b in bars})>=n:break
    return trim(clean_session_bars(bars,1),n,end)

class Quotes:
    def __init__(self):
        self.memo={}
        self.lock=threading.RLock()
    def once(self,key,ttl,fn):
        with self.lock:
            now=time.monotonic()
            if key in self.memo and self.memo[key][0]>now:return self.memo[key][1]
            val=fn()
            self.memo={k:v for k,v in self.memo.items() if v[0]>now}
            if len(self.memo)>=14:self.memo.pop(next(iter(self.memo)))
            self.memo[key]=(time.monotonic()+ttl,val)
            return val
    def instrument(self,token,sym):
        if sym in INDEX:return INDEX[sym]
        def resolve():
            hits=api(token,"/v2/instruments/search",{"query":sym,"records":30})
            keys={q.get("instrument_key","") for q in hits if q.get("segment")=="NSE_EQ"
                  and q.get("trading_symbol")==sym and q.get("instrument_type")=="EQ"}
            if len(keys)==1 and re.fullmatch(r"NSE_EQ\|[A-Z0-9]{12}",next(iter(keys))):return next(iter(keys))
            raise DataError("No exact NSE equity match. Try NIFTY or BANKNIFTY.")
        return self.once(("key",sym),7200,resolve)
    def latest(self,token,sym,now):
        key=self.instrument(token,sym)
        bar=self.once(("tick",key,now.replace(second=0,microsecond=0)),3,lambda:current(token,key))
        if bar.t!=now.replace(second=0,microsecond=0) or not in_session(now):
            raise DataError("Waiting for a fresh Upstox minute.")
        return bar
    def scanner_rows(self,token,sym,now,warm):
        key=quote(self.instrument(token,sym),safe="")
        today=now.date()
        back=[]
        if warm:
            end=today-timedelta(days=1)
            path=f"{key}/minutes/1/{end}/{end-timedelta(days=16)}"
            back=trim(self.once(path,1200,lambda:candles(token,path)),5,end)
        path="intraday/"+key+"/minutes/1"
        # Upstox intraday supplies a session snapshot. Never use a partial tick or
        # chart cache fallback as a completed minute. Short TTL allows catch-up.
        day=self.once(("scan",sym,today,now.hour,now.minute),3,lambda:candles(token,path))
        return back,[b for b in day if b.t.date()==today and b.t<now.replace(second=0,microsecond=0)]
    def get(self,token,sym,n,end,now):
        key=quote(self.instrument(token,sym),safe="")
        today=now.date()
        last=min(end or today,today-timedelta(days=1))
        # Bound one-minute backfill on the 3 GB phone. Show the actual session count.
        n=min(n,65)
        first=last-timedelta(days=int(n*1.65)+8)
        bars=[]
        while last>=first:
            start=max(first,last-timedelta(days=26))
            path=f"{key}/minutes/1/{last}/{start}"
            bars.extend(self.once(path,1200,lambda:candles(token,path)))
            last=start-timedelta(days=1)
            if len({b.t.date() for b in bars})>=n:break
        if not end or end==today:
            path="intraday/"+key+"/minutes/1"
            try:
                day=self.once((path,today,now.hour,now.minute),60,lambda:candles(token,path))
                bars.extend(b for b in day if b.t.date()==today and b.t<=now)
            except DataError:
                if not bars:raise
            if not end and in_session(now):
                try: bars.append(self.latest(token,sym,now))
                except DataError:pass
        return trim(clean_session_bars(bars,1),n,end or today)

def attach(site,state):
    path=Path(state)/"chart-source.key"
    pool=Quotes()
    def config():
        try:value=path.read_text("ascii").strip()
        except (OSError,ValueError):value=""
        if value=="dhan":return "dhan",""
        if value:return "upstox",value
        return "saved",""
    def source(error=""):
        script=Path(site.static_folder)/"pine"/"ict_skill_levels.pine"
        return render_template("oppo_source.html",provider=config()[0],error=error,
                               pine=script.read_text("utf8") if script.is_file() else "")
    @site.route("/chart/source",methods=["GET","POST"])
    def chart_source():
        if request.method=="GET":return source()
        mode=request.form.get("mode","")
        if mode not in ("upstox","saved","dhan"):abort(400)
        if mode=="upstox":
            value=request.form.get("token","").strip()
            if not re.fullmatch(r"[a-zA-Z0-9._~+=/-]{20,8192}",value):
                return source("Enter just the read-only Analytics Token."),400
            try:
                k=INDEX["NIFTY"]
                check=api(value,"/v3/market-quote/ohlc",{"instrument_key":k,"interval":"1d"})
                if not any(v.get("instrument_token")==k for v in check.values()):raise ValueError()
            except (DataError,ValueError,TypeError,AttributeError):
                return source("Could not verify the new key with Upstox. Your prior settings are unchanged."),400
        else:value="dhan" if mode=="dhan" else ""
        with pool.lock:
            if not value:path.unlink(missing_ok=True)
            else:
                temp=path.with_suffix(".new")
                temp.write_text(value,"ascii")
                temp.chmod(0o600)
                os.replace(temp,path)
            pool.memo.clear()
        return redirect("/chart/source",303)

    @site.get("/api/ict/latest")
    def latest_quote():
        sym=request.args.get("symbol","").upper()
        now=ist_now()
        mode,token=config()
        if mode!="upstox" or not in_session(now) or not valid_symbol(sym):return jsonify(live=False)
        try:
            b=pool.latest(token,sym,now)
            return jsonify(live=True,symbol=sym,bar=dict(time=epoch(b.t),open=b.o,high=b.h,low=b.l,close=b.c))
        except Exception:return jsonify(live=False)

    def chart():
        mode,token=config()
        sym=request.args.get("symbol","NIFTY").upper()
        tf=request.args.get("tf","5m")
        if not valid_symbol(sym) or tf not in TIMEFRAMES:return jsonify(error="Check the symbol or timeframe."),400
        try:
            raw=request.args.get("end","live")
            end=None if raw in ("","live") else date.fromisoformat(raw)
            _,_,default,maximum=TIMEFRAMES[tf]
            n=max(1,min(maximum,int(request.args.get("sessions") or default)))
        except (ValueError,OverflowError):return jsonify(error="Check sessions or end date."),400
        now=ist_now()
        if end and (end>now.date() or end.year<2000):return jsonify(error="Choose a past session."),400
        bars=[]
        problem=""
        if mode=="upstox":
            try: bars=pool.get(token,sym,n,end,now)
            except DataError as e:problem=str(e)
            except Exception:problem="Upstox feed unavailable."
        elif mode=="dhan":
            cred=site.extensions["dhan_tokens"].load()
            if cred:
                try:
                    client=DhanClient(cred,base_url=site.config["DHAN_API_BASE_URL"],timeout=12)
                    bars,meta=site.extensions["ict_chart"].data.minutes(client,sym,n,end)
                except Exception:problem="Dhan Data API unavailable."
            else:problem="Sign in to Dhan for the Dhan Data API."
        if not bars:
            bars=offline(state,sym,n,end or now.date())
            mode="saved"
        if not bars:return jsonify(error=(problem+" No saved candles here. Open Data or try NIFTY → Latest.").strip()),404
        now=ist_now()
        last=bars[-1].t
        active=not end and in_session(now)
        fresh=mode!="saved" and active and last==now.replace(second=0,microsecond=0)
        label={"upstox":"Upstox","dhan":"Dhan","saved":"Saved on OPPO"}[mode]
        quality="Live snapshot" if fresh else "Historical" if mode=="saved" or end or not active else "Delayed / waiting"
        info=dict(source=label,provider=mode,quality=quality,live=fresh,market_open=active,
                  today_bars=sum(b.t.date()==now.date() for b in bars),notice=problem,
                  minute=last.strftime("%d %b %Y %H:%M"),symbol=sym,sessions=len({b.t.date() for b in bars}))
        payload=chart_payload(bars,tf,{**info,"live":last==now.replace(second=0,microsecond=0),
                                     "market_open":in_session(now)},request.args.get("models","1")!="0")
        payload.update(info)
        return jsonify(payload)
    site.view_functions["chart.chart_data"]=chart
    return pool, config
