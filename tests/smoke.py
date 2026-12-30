"""Run with python -m tests.smoke from the repository root. Uses an isolated temporary directory."""
# Offline phone self-test. No live broker clients or production account state.
import phone, tempfile, pathlib, json
from unittest.mock import patch
with tempfile.TemporaryDirectory() as tmp, patch("requests.sessions.Session.request",side_effect=AssertionError("offline check")):
    state=pathlib.Path(tmp)
    site=phone.build(state,offline=True)
    c=site.test_client()
    login=("research",phone.secret(state,"phone.key"))
    assert c.get("/scanner").status_code==401
    assert c.get("/api/scanner").status_code==401
    assert c.get("/lab",auth=login,follow_redirects=True).status_code==200
    from oppo_charts import Quotes
    assert Quotes().instrument("", "SENSEX")=="BSE_INDEX|SENSEX"
    status=c.get("/api/scanner",auth=login).get_json()["status"]
    assert {k:r["exchange"] for k,r in status.items()}=={"NIFTY":"NSE","BANKNIFTY":"NSE","SENSEX":"BSE"}
    assert b"<option>SENSEX</option>" in c.get("/scanner",auth=login).data
    assert b'data-symbol="SENSEX"' in c.get("/chart?symbol=SENSEX",auth=login).data
    assert c.get("/chart",auth=login).status_code==200
    assert c.get("/chart/source",auth=login).status_code==200
    assert c.get("/api/scanner/alerts",auth=login).status_code==200
    assert site.extensions["scanner"].context is not None
    assert b'id="sc-model"' in c.get("/scanner",auth=login).data
    route="/api/scanner/plan?day=2026-10-14&symbol=BANKNIFTY"
    assert c.get(route).status_code==401
    assert c.get(route,auth=login).get_json()["plan"]["bias"]=="auto"
    assert c.post(route,auth=login,json={}).status_code==400
    assert c.post("/api/lab/live",auth=login).status_code==403
    assert c.post("/risk/kill",auth=login).status_code==400
    assert c.post("/api/scanner/sample1/review",auth=login,json={}).status_code==400
    if pathlib.Path("seed/IDX_I-13/2026-11.csv").is_file():
        r=c.get("/api/scanner/sample1/review?reveal=1",auth=login)
        assert r.status_code==200 and "case" not in r.get_json()
        assert r.get_json()["candles"][-1][0]+300==r.get_json()["cut"]
    from datetime import datetime,timedelta
    from app.strategy.bars import Bar
    from scan_worker import Worker
    from scan_store import Archive
    from unittest.mock import Mock
    stamp=datetime(2026,10,14,21,29)
    start=stamp.replace(hour=9,minute=15)
    bars=[Bar(start+timedelta(minutes=i),10.,11.,9.,10.) for i in range(375)]
    archive=Archive(state)
    for sym in status:
        archive.record(sym,bars,[],[],stamp,False,0)
    provider=Mock()
    worker=Worker(archive,provider,lambda:("upstox","offline"),Mock(),lambda:stamp)
    worker.cycle()
    provider.scanner_rows.assert_not_called()
    assert all(row["saved"] and row["price"]==10 and row["last"].endswith("15:30")
               for row in worker.snapshot().values())
    from context_engine import replay
    dates=sorted(start-timedelta(days=i) for i in range(1,57) if (start-timedelta(days=i)).weekday()<5)
    prev=[Bar(d+timedelta(minutes=i),990,992,988,990) for d in dates[-5:] for i in range(375)]
    hist=[Bar(d,990,992,988,990) for d in dates]
    sample=[(1010,1020,1000,1012),(1012,1015,1005,1010),(1010,1012,1006,1009),
            (1009,1016,1007,1012),(1012,1013,1002,1003),(1003,1005,995,998),
            (998,1006,996,1004),(1004,1024,1002,1022),(1022,1035,1009,1030)]
    live=[Bar(start+timedelta(minutes=5*i+k),*v) for i,v in enumerate(sample) for k in range(5)]
    ev,_=replay("BANKNIFTY",hist,prev,live,{},{},dict(bias="bull",draw=1100,reviewed=True))
    assert [e["stage"] for e in ev]==["Watching","Shift","Confirmed"]
    print("Context, saved close recovery, access and exit-only checks passed.",flush=True)
