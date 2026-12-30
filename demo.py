"""An isolated, offline tour of the actual scanner and chart. Never starts provider workers."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import math
import os

from flask import abort, jsonify, render_template_string, request, send_from_directory
import phone
import scanner
import oppo_charts
from app.ict_chart import INSTRUMENTS
from app.strategy.bars import Bar
from app.strategy.data import MarketData
from scan_rules import SYMBOLS, closed, evidence
from scan_worker import display_values

OPEN = datetime(2026, 10, 14, 9, 15)
END = OPEN.replace(hour=15, minute=30)
MIN = timedelta(minutes=1)
ROOT = Path(__file__).resolve().parent
# Invented paths, selected to exercise opposite directions and a rejected signal.
FIVE = [
    (1010,1020,1000,1012), (1012,1015,1005,1010), (1010,1012,1006,1009),
    (1009,1016,1007,1012), (1012,1013,1002,1003), (1003,1005,995,998),
    (998,1006,996,1004), (1004,1024,1002,1022), (1022,1035,1009,1030),
    (1030,1032,1007,1020), (1020,1105,1018,1103)
]


def generate(symbol):
    mirror = symbol == "BANKNIFTY"
    scale = {"NIFTY": 25, "BANKNIFTY": 58, "SENSEX": 80}[symbol]

    def make(t,o,h,l,c):
        if mirror:
            o,h,l,c = 2000-o, 2000-l, 2000-h, 2000-c
        return Bar(t, *(round(p*scale, 2) for p in (o,h,l,c)))

    dates = sorted(OPEN-i*timedelta(days=1) for i in range(1,57)
                   if (OPEN-i*timedelta(days=1)).weekday()<5)
    daily = [make(d,990,992,988,990) for d in dates]
    back = []
    for d in dates[-5:]:
        for i in range(375):
            a = 990 + math.sin(i/7)
            z = 990 + math.sin((i+1)/7) if i<374 else 990
            back.append(make(d+i*MIN,a,max(a,z)+1,min(a,z)-1,z))
    path = FIVE.copy()
    if mirror:
        path[-1] = (1020,1021,992,993)
    today = []
    for i,(o,h,l,c) in enumerate(path):
        # Five minutes with the exact high, low and close of the prescribed bar.
        values = [o,(o+l)/2,l,(h+l)/2,h,c]
        for j,(a,z) in enumerate(zip(values,values[1:])):
            today.append(make(OPEN+(5*i+j)*MIN,a,max(a,z),min(a,z),z))
    prev = path[-1][-1]
    for i in range(len(today),375):
        z = path[-1][-1] + 2.5*math.sin(i/9) + math.sin(i/4)
        today.append(make(OPEN+i*MIN,prev,max(prev,z)+.2,min(prev,z)-.2,z))
        prev = z
    plan = dict(bias="bear" if mirror else "bull", draw=(900 if mirror else 1100)*scale,
                reviewed=True, note="Synthetic training session. No real quotes or positions.")
    if symbol == "SENSEX":
        plan.update(bias="skip",draw=None)
    return daily,back,today,plan


def populate(worker,state):
    archive = worker.store
    samples = {}
    for symbol in SYMBOLS:
        daily,back,today,plan = generate(symbol)
        sid,seg,_ = INSTRUMENTS[symbol]
        folder = state/"cache"/f"{seg}-{sid}"
        folder.mkdir(exist_ok=True,parents=True)
        MarketData._write(folder/"2026-10.csv",back+today)
        bars = closed(back+today)
        # Freeze the same stage transitions that a live five-minute loop would have saved.
        items = []
        for n in range(len(bars)-74, len(bars)+1):
            for e in evidence(bars.iloc[:n],symbol,end=n==len(bars)):
                if e["at"]==int(bars.index[n-1].tz_localize("UTC").timestamp()):
                    items.append(e)
        archive.record(symbol,today,back,items,END,False,0)
        worker.set(symbol,"Synthetic",last=END.isoformat(timespec="minutes"),
                   checked=END.isoformat(timespec="seconds"),**display_values(today,back[-1].c))
        with archive.db() as db:
            db.execute("INSERT INTO context_plan VALUES(?,?,?)",
                       (str(OPEN.date()),symbol,json.dumps(plan)))
        samples[symbol] = daily
    # Only the daily-data boundary is stubbed. All Context decisions use the actual engine.
    worker.config = lambda: ("upstox","local-demo")
    worker.clock = lambda: END
    for symbol in SYMBOLS:
        with patch("context_service.daily_history",return_value=samples[symbol]):
            worker.context.advance(symbol,"local-demo",END,False)
    cases = archive.groups(str(OPEN.date()),context=True)
    selected = []
    for symbol in SYMBOLS:
        group = [e for e in cases if e["symbol"]==symbol]
        if not group:
            raise RuntimeError("Synthetic exercise missing for "+symbol)
        selected.append(next((e for e in group if e.get("confirmed")),group[0]))
    return selected


INFO = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>TheQuantT | Offline preview</title>
<style>body{background:#f4f5fa;font:16px/1.6 system-ui;color:#172239;margin:4vw}
main{max-width:1300px;margin:auto} a{color:#6046ae;margin-right:14px} img{width:100%;border-radius:12px}
p{max-width:70ch}</style><main><nav><a href="/scanner">Scanner</a><a href="/chart?symbol=NIFTY">ICT chart</a>
<a href="/markets">Markets</a><a href="/research">Research</a></nav>
<h1>{{ title }}</h1><p>{{ message }}</p>
{% if picture %}<a href="/example/{{ picture }}"><img src="/example/{{ picture }}" alt="{{ title }}"></a>{% endif %}
</main></html>"""


def create_demo(state):
    site = phone.build(state, offline=True)
    worker = site.extensions["scanner"]
    cases = populate(worker,state)
    # These bindings live only in the standalone preview process.
    scanner.ist_now = lambda: END
    oppo_charts.ist_now = lambda: END
    scanner.EXAMPLES = tuple(e["key"] for e in cases)

    def practice(index):
        e = cases[index]
        frozen = next((v for v in e["trail"] if v["stage"]=="Confirmed"),e["trail"][-1])
        return dict(frozen,key=f"sample{index+1}"),worker.store.minutes(e["symbol"],OPEN.date())
    scanner.practice = practice

    @site.before_request
    def preview_routes():
        path = request.path
        # The app's original HTTP auth, loopback check and CSRF middleware still apply.
        if path in ("/markets","/research") and request.method=="GET":
            return render_template_string(INFO,title=path[1:].title()+" · OPPO screenshot",
              message="This view needs online sources. The picture shows a past session on the phone.",
              picture=path[1:]+".png")
        if path in ("/example/markets.png","/example/research.png") and request.method=="GET":
            return send_from_directory(ROOT/"docs/images",path.split("/")[-1])
        if path in ("/","/login","/chart/source") and request.method=="GET":
            return render_template_string(INFO,title="Offline preview",
              message="Account and provider settings are disabled. Open Scanner or ICT chart to explore synthetic data.")
        if request.endpoint and request.endpoint.startswith("scanner."):
            return
        if request.method=="GET" and (request.endpoint=="static" or
              path in ("/chart","/api/ict/chart","/api/ict/latest","/api/ict/symbols")):
            return
        if path=="/api/feed/status" and request.method=="GET":
            return jsonify(state="off",connected=False,enabled=False,detail="Offline preview")
        abort(403)

    @site.after_request
    def label(response):
        if response.mimetype=="text/html" and not response.direct_passthrough:
            html=response.get_data(as_text=True)
            html=html.replace("OPPO A57 · New orders blocked · Exit-only risk controls",
                              "OFFLINE DEMO · Synthetic prices · 14 Oct 2026 · Broker disabled")
            response.set_data(html)
        return response

    return site


def main():
    from waitress import serve
    os.umask(0o077)
    with TemporaryDirectory(prefix="thequantt-demo-") as folder:
        state=Path(folder)
        with patch("requests.sessions.Session.request",side_effect=RuntimeError("Offline preview")):
            print("Replaying one synthetic session for three indices...",flush=True)
            site=create_demo(state)
            print("Local demo   http://127.0.0.1:5051/scanner")
            print("Username     research")
            print("Password    ",phone.secret(state,"phone.key"))
            print("Synthetic data only. Ctrl+C stops the demo and removes the temporary journal.",flush=True)
            serve(site,host="127.0.0.1",port=5051,threads=4,expose_tracebacks=False)


if __name__=="__main__":
    main()
