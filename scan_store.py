"""Phone-private history. Keep the first observation of each stage and reviewer notes separately."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from app.strategy.bars import Bar
from scan_rules import timestamp, MODEL


def pack(bars):
    return json.dumps([[b.t.isoformat(),b.o,b.h,b.l,b.c] for b in bars],separators=(',',':'),allow_nan=False)


def unpack(raw):
    return [Bar(datetime.fromisoformat(t),*prices) for t,*prices in json.loads(raw)]


class Archive:
    def __init__(self,root):
        self.file=root/"scanner-v1.sqlite3"
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    symbol TEXT, day TEXT, minutes TEXT, PRIMARY KEY(symbol,day));
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, key TEXT, symbol TEXT, day TEXT, stage TEXT,
                    body TEXT, recorded TEXT, alert TEXT, UNIQUE(key,stage));
                CREATE INDEX IF NOT EXISTS by_day ON events(day,id);
                CREATE INDEX IF NOT EXISTS alerts ON events(id) WHERE alert IS NOT NULL;
                CREATE TABLE IF NOT EXISTS reviews (
                    id INTEGER PRIMARY KEY, key TEXT UNIQUE, saved TEXT, body TEXT);
                CREATE TABLE IF NOT EXISTS timings (
                    symbol TEXT, day TEXT, bar TEXT, provider REAL, compute INTEGER, peak_kb INTEGER,
                    PRIMARY KEY(symbol,day,bar));
            """)

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.file,timeout=3)
        db.row_factory=sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def minutes(self,symbol,day,count=6):
        with self.db() as db:
            rows=db.execute("SELECT minutes FROM sessions WHERE symbol=? AND day<=? ORDER BY day DESC LIMIT ?",
                            (symbol,str(day),count)).fetchall()
        return [b for row in reversed(rows) for b in unpack(row[0])]

    def note(self,key):
        with self.db() as db:
            row=db.execute("SELECT body FROM reviews WHERE key=?",(key,)).fetchone()
        return json.loads(row[0]) if row else None

    def review(self,body):
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO reviews(key,saved,body) VALUES(?,?,?)",
                       (body["key"],body["saved"],json.dumps(body)))
        return self.note(body["key"])

    def journal(self):
        with self.db() as db:
            return [json.loads(r[0]) for r in db.execute("SELECT body FROM reviews ORDER BY id DESC LIMIT 200")]

    def record(self,symbol,today,back,items,observed,live,lag):
        day=str(today[-1].t.date())
        stamp=observed.isoformat(timespec="seconds")
        groups={}
        for b in back:
            groups.setdefault(str(b.t.date()),[]).append(b)
        with self.db() as db:
            for d,bars in groups.items():
                # Only append verified missing minutes from a prior partial session.
                db.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?)",(symbol,d,pack(bars)))
            db.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?)",(symbol,day,pack(today)))
            for item in items:
                alert=None
                if item["stage"]=="Confirmed" and live:
                    age=(observed-timestamp(item["confirmed"])).total_seconds()
                    if 0 <= age <= 60 and item["confirmed"]==item["at"]+300:
                        alert=stamp
                row={**item,"recorded":stamp,"alert":alert,"computeMs":lag}
                db.execute("""INSERT OR IGNORE INTO events(key,symbol,day,stage,body,recorded,alert)
                              VALUES(?,?,?,?,?,?,?)""",
                           (row["key"],symbol,day,row["stage"],json.dumps(row,allow_nan=False),stamp,alert))

    def groups(self,day=None,key=None,context=False):
        table="context_events" if context or (key or "").startswith("c1-") else "events"
        where,val=("day",day) if key is None else ("key",key)
        grouped={}
        with self.db() as db:
            for row in db.execute("SELECT id,body FROM "+table+" WHERE "+where+"=? ORDER BY id",(str(val),)):
                item=json.loads(row["body"])
                group=grouped.setdefault(item["key"],{"trail":[]})
                group.update(item)
                group["trail"].append(dict(id=row["id"],**item))
                if item.get("alert"):
                    group["notified"]=item["alert"]
        return list(grouped.values())

    def timing(self,sym,until,provider,compute):
        try:
            import resource
            peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        except (ImportError,AttributeError,OSError):
            peak=None
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO timings VALUES(?,?,?,?,?,?)",
                       (sym,str(until.date()),str(until.time()),provider,compute,peak))

    def summary(self,day,since):
        with self.db() as db:
            days=[r[0] for r in db.execute("SELECT DISTINCT day FROM events ORDER BY day DESC LIMIT 180")]
            alerts=[dict(id=r["id"],**json.loads(r["body"])) for r in db.execute(
                "SELECT id,body FROM events WHERE alert IS NOT NULL AND id>? ORDER BY id DESC LIMIT 40",
                (since,))]
            count=db.execute("SELECT COUNT(*) FROM events WHERE day=? AND alert IS NOT NULL",(day,)).fetchone()[0]
            timing=[dict(r) for r in db.execute("""SELECT symbol,COUNT(*) AS samples,
                ROUND(AVG(provider),1) AS arrival,MAX(compute) AS worst,
                SUM(CASE WHEN compute<=15000 THEN 1 ELSE 0 END) AS within,
                ROUND(MAX(peak_kb)/1024.0) AS peak
                FROM timings WHERE day=? AND provider IS NOT NULL GROUP BY symbol""",(day,))]
        rows=self.groups(day)
        for item in rows:
            item.pop("trail")
        return dict(days=days,events=rows,alerts=alerts,count=count,model=MODEL,timing=timing)
