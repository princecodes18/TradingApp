"""Offline unit + HTTP integration tests. Run from the patched app tree or use the build fixture."""
import os,sys,tempfile,unittest,re,json
from pathlib import Path
from unittest.mock import patch
from datetime import date,datetime
root=Path(__file__).resolve().parents[1]
os.chdir(root)
sys.path.insert(0,str(root))
from context_engine import *
from context_service import Context,normalize,daily_history
from scan_rules import timestamp
import phone
from scan_store import Archive
start=datetime(2026,10,14,9,15)
day=start.date()
sym="BANKNIFTY"
dates=sorted(t for i in range(1,57) if (t:=start-timedelta(days=i)).weekday()<5)
history=[Bar(t,990,992,988,990) for t in dates]
past=[Bar(t+STEP*i,990,992,988,990) for t in dates[-5:] for i in range(375)]
rows=[(1010,1020,1000,1012),(1012,1015,1005,1010),(1010,1012,1006,1009),
      (1009,1016,1007,1012),(1012,1013,1002,1003),(1003,1005,995,998),
      (998,1006,996,1004),(1004,1024,1002,1022),(1022,1035,1009,1030),
      (1030,1032,1007,1020),(1020,1105,1018,1103)]
def series(rows):
    bars=[]
    for k,(o,h,l,c) in enumerate(rows):
        for j in range(5):
            bars.append(Bar(start+STEP*(5*k+j),o,h,l,c) if j==0 else Bar(start+STEP*(5*k+j),c,c,c,c))
    return bars
today=series(rows)
plan=dict(bias="bull",draw=1100,reviewed=True)
def run(minutes=today,p=plan,daily=history,prev=past,peers=None,cal=None):
    return replay(sym,daily,prev,minutes,peers or {},cal or {},p)
def invert(seq):
    return [Bar(b.t,2000-b.o,2000-b.l,2000-b.h,2000-b.c) for b in seq]
class Rules(unittest.TestCase):
    def test_mirrored(self):
        up=run()[0]
        down=run(invert(today),dict(plan,bias="bear",draw=900),invert(history),invert(past))[0]
        for events in (up,down):
            self.assertEqual([e["stage"] for e in events],["Watching","Shift","Confirmed","Retest","Ended"])
            self.assertEqual(events[-1]["reason"],"Target reached after touch")
            self.assertEqual(events[2]["confirmed"],stamp(start+45*STEP))
            self.assertEqual(events[2]["gapMinutes"],5)
            self.assertGreater(events[2]["rr"],1)
        self.assertEqual(up[2]["reference"],1007.5)
        self.assertEqual(up[2]["stop"],994.95)
        self.assertEqual(up[2]["rr"],down[2]["rr"])
    def test_prefix(self):
        complete,_=run()
        for n in range(5,len(today)+1,5):
            ev,c=run(today[:n])
            self.assertEqual(ev,[e for e in complete if e['at']<c['asof']])
    def test_uncertain(self):
        for p in ({},dict(plan,times=["10:00"]),dict(plan,draw=1019),dict(plan,draw=980),
                  dict(plan,reviewed=False),dict(bias="skip",reviewed=True)):
            events,c=run(p=p)
            self.assertFalse(any(e.get("confirmed") for e in events))
        self.assertEqual(run(p=dict(plan,draw=1019))[0][0]["reason"],"Daily draw reached")
        self.assertIn("Event window",run(p=dict(plan,times=["09:45"]))[0][0]["reason"])
        self.assertEqual(run(p=dict(plan,reviewed=False))[0][0]["reason"],"Calendar needs review")
        self.assertEqual(run(p={"reviewed":True})[1]["bias"],"Neutral")
    def test_bad_feed(self):
        for candles in [today[:-1],today[:5]+today[10:],today[5:],today[:5]*3]:
            with self.assertRaises(ValueError):run(candles)
        for daily in [history+today[:1],history[:-1],history[-16:]]:
            with self.assertRaises(ValueError):run(daily=daily)
        for body in [None,{"draw":10},{"bias":"evil"},{"times":["24:00"]},{"note":"x"*221},{"reviewed":"true"},dict(plan,draw=float("nan"))]:
            with self.assertRaises(ValueError):normalize(body)
    def test_wick_or_weak_body(self):
        for bar in [(1004,1024,1002,1015),(1015,1024,1002,1017)]:
            a=rows[:7]+[bar]+rows[8:9]
            self.assertFalse(any(e.get("confirmed") for e in run(series(a))[0]))
    def test_gap_selection(self):
        with patch("context_engine.impulse_gaps",return_value=iter([(5,(1019,1021),45),(2,(1006,1009),44)])):
            events,_=run(today[:45])
        self.assertEqual(events[-1]["stage"],"Confirmed")
        self.assertEqual(events[-1]["gapMinutes"],2)
        self.assertTrue(any(row[0]=="Gap search" for row in events[-1]["checks"]))
    def test_old_gap_path(self):
        # Lunch sweeps the opening low. First touch of the old gap is at 13:40.
        hist=history[:-3]+[Bar(dates[-3],990,994,987,992),Bar(dates[-2],992,1020,989,1015),
                           Bar(dates[-1],1016,1030,998,1026)]
        a=rows[:5]+[(1003,1005,995,998)]+rows[6:]
        a[0]=(1010,1020,1001,1012)
        a[5]=(1003,1005,998,1000)
        a[6]=(1000,1006,999,1004)
        morning=[rows[0]]+[(1012,1013,1004,1012)]*29+[(1012,1013,999,1012)]*18
        ev,_=run(series(morning+a),daily=hist)
        self.assertEqual(ev[0]["route"],"Old gap")
        self.assertIn("Confirmed",[e["stage"] for e in ev])
    def test_automatic_bias(self):
        d=history[:-1]+[Bar(dates[-1],990,1100,989,995)]
        c,direction=framework(d,day,{})
        self.assertEqual((direction,c["draw"]),(1,1100))
        self.assertEqual(run(p=dict(reviewed=True),daily=d)[0][2]["stage"],"Confirmed")
    def test_ob_and_room(self):
        levels,rr=setup_levels(tf(today,5),7,1,5,(1011,1013),[(1036,"near")],1100)
        self.assertEqual(levels["basis"],"OB open inside FVG")
        self.assertEqual(levels["target"],1036)
        self.assertLess(setup_levels(tf(today,5),7,1,5,(1020,1022),[(1036,"near")],1100)[1],1)
    def test_after_confirmation(self):
        for bar,reason in [((1029,1101,1028,1100),"Target first"),((1029,1031,994,1000),"Cannot tell"),
                           ((1000,1001,997,999),"Gap through reference")]:
            ev,_=run(series(rows[:9]+[bar]))
            self.assertTrue(ev[-1]["reason"].startswith(reason),ev[-1]["reason"])
            self.assertFalse(ev[-1].get("touch"))
        ev,c=run(series(rows[:10]+[(1020,1021,992,993)]))
        self.assertEqual(c["losses"],1)
        self.assertEqual(ev[-1]["reason"],"Boundary reached")
    def test_smt(self):
        peers={"NIFTY":tf(series(rows[:5]+[(1003,1004,1001,1002)]),5)}
        self.assertIn("Divergence",run(peers=peers)[0][0]["smt"])
        self.assertIn("unavailable",run(peers={"NIFTY":peers["NIFTY"][:-1]})[0][0]["smt"])
    def test_upstox(self):
        with patch("context_service.api",return_value=dict(candles=[["2026-10-13T00:00:00+05:30",10,11,9,10,0,0]])) as api:
            self.assertEqual(daily_history(sym,day,"offline")[0].t.date(),date(2026,10,13))
            self.assertIn("NSE_INDEX%7CNifty%20Bank/days/1/2026-10-13/",api.call_args.args[1])
class Integration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state=Path(tmp.name)
        self.site=phone.build(self.state,offline=True)
        self.site.testing=True
        self.c=self.site.test_client()
        self.login=("research",phone.secret(self.state,"phone.key"))
        self.worker=self.site.extensions["scanner"]
        self.now=start-STEP
        self.worker.clock=lambda:self.now
        self.worker.config=lambda:("upstox","offline")
        self.service=self.worker.context
        self.assertTrue(self.service)
        self.db=self.worker.store
        html=self.get("/scanner").data
        self.assertIn(b'sc-model',html)
        self.headers={"X-CSRF-Token":re.search(br'scanner-csrf" content="([^"]+)',html)[1].decode()}
        self.url=f"/api/scanner/plan?day={day}&symbol={sym}"
        self.assertEqual(self.c.post(self.url,auth=self.login,json=plan).status_code,400)
        self.assertEqual(self.post(self.url,plan).status_code,200)
    def post(self,url,data):return self.c.post(url,auth=self.login,headers=self.headers,json=data)
    def get(self,url):return self.c.get(url,auth=self.login)
    def tick(self,n,age=2,warm=False):
        until=start+n*STEP
        self.now=until+timedelta(seconds=age)
        self.db.record(sym,today[:n],past,[],self.now,False,0)
        self.worker.set(sym,"Live",last=until.isoformat(timespec="minutes"),providerDelay=None if warm else 1.5)
        with patch("context_service.daily_history",return_value=history):
            self.service.cycle()
        self.assertEqual(self.service.status[sym],"")
    def alerts(self):
        with patch("scanner.ist_now",return_value=self.now):
            return self.get("/api/scanner/alerts").get_json()
    def test_live_and_blind(self):
        self.now=start
        self.assertEqual(self.post(self.url,{}).status_code,409)
        self.assertEqual(self.c.get(self.url).status_code,401)
        self.assertTrue(self.get(self.url).get_json()["locked"])
        self.tick(40)
        self.tick(45)
        self.service.cycle()
        self.assertEqual(len(self.alerts()),1)
        self.tick(55)
        self.assertFalse(self.alerts())
        self.assertFalse(self.db.groups(day))
        result=self.get(f"/api/scanner?day={day}").get_json()
        self.assertEqual(result["context"][sym]["drawHit"],True)
        row=result["events"][0]
        self.assertTrue(row["notified"])
        base="/api/scanner/"+row["key"]
        self.assertEqual(self.get(base+"/chart").get_json()["scanner"]["target"],1100)
        self.assertEqual(len(self.get(base+"/detail").get_json()["event"]["trail"]),5)
        blind=self.get(base+"/review?reveal=1").get_json()
        self.assertNotIn("case",blind)
        self.assertNotIn("after",blind)
        self.assertTrue(all(timestamp(b[0]).date()<day for b in blind["daily"]))
        self.assertEqual(blind["candles"][-1][0]+300,stamp(start+45*STEP))
        from scanner import EVIDENCE
        body=dict(verdict="Setup",reason="offline",marks={n:"Visible" for n in EVIDENCE})
        reviewed=self.post(base+"/review",body).get_json()
        self.assertEqual(reviewed["case"]["stage"],"Confirmed")
        self.assertNotIn("touch",reviewed["case"])
        self.assertEqual(len(self.get(base+"/review?reveal=1").get_json()["after"]),2)
    def test_startup(self):
        self.tick(45)
        self.assertFalse(self.alerts())
    def test_frozen_evidence(self):
        self.tick(40)
        until=start+45*STEP
        self.now=until
        self.db.record(sym,today[:45],past,[],self.now,False,0)
        self.worker.set(sym,"Live",last=until.isoformat(timespec="minutes"),providerDelay=1)
        with patch("context_service.daily_history") as api:
            self.service.cycle()
            api.assert_not_called()
        self.assertEqual(len(self.alerts()),1)
    def test_restart(self):
        self.tick(40)
        self.service=Context(self.worker)
        self.tick(45)
        self.assertFalse(self.alerts())
    def test_stale(self):
        self.tick(40)
        self.tick(45,61)
        self.assertFalse(self.alerts())
    def test_catchup(self):
        self.tick(35)
        self.tick(45)
        self.assertFalse(self.alerts())
    def test_feed_paused(self):
        self.tick(40)
        self.worker.set(sym,"Paused",error="offline")
        self.service.cycle()
        self.tick(45)
        self.assertFalse(self.alerts())
    def test_warm(self):
        self.tick(40)
        self.tick(45,warm=True)
        self.assertFalse(self.alerts())
if __name__=="__main__":unittest.main(verbosity=2)
