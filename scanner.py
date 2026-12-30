"""Authenticated, read-only scanner pages and a separate review journal."""
from datetime import date, timedelta
from pathlib import Path
from flask import Blueprint, abort, jsonify, redirect, render_template, request
from app.ict_chart import INSTRUMENTS, chart_payload, ist_now
from app.strategy.data import MarketData
from scan_rules import SYMBOLS, timestamp, chart_rows, closed, evidence, compare, MODEL
from scan_store import Archive
from scan_worker import Worker

# The local training set already lives on the phone. Never put market data in the installer.
EXAMPLES=[
    ("e1-NIFTY-bull-1793793000-EQL-1793790000",1793795700),
    ("e1-BANKNIFTY-bear-1791454200-EQH-1791451800",1791456300),
    ("e1-NIFTY-bear-1793697300-PDH-1793697300",1793700600),
    ("e1-BANKNIFTY-bear-1791537900-swing-1791458100",1791541500),
    ("e1-NIFTY-bull-1793875200-swing-1793873400",1793878800),
    ("e1-NIFTY-bear-1794575700-swing-1794573300",1794578100),
    ("e1-BANKNIFTY-bull-1791200700-swing-1791199200",1791203400),
    ("e1-NIFTY-bull-1793703600-EQL-1793702100",1793706600),
    ("e1-BANKNIFTY-bear-1791191700-swing-1790850900",1791195000),
]
EVIDENCE=["Bias","Objective","Raid","Shift","Displacement","Gap","Invalidation"]
OPTIONS=["Setup","No setup","Cannot tell"]


def practice(i):
    key,cut=EXAMPLES[i]
    sym=key.split("-")[1]
    sid,segment,_=INSTRUMENTS[sym]
    folder=f"{segment}-{sid}"
    when=timestamp(cut)
    path=Path(__file__).resolve().parent/"seed"/folder/when.strftime("%Y-%m.csv")
    if not path.is_file():
        abort(404)
    all_bars=[b for b in MarketData._read(path) if b.t.date()<=when.date()]
    days=set(sorted({b.t.date() for b in all_bars})[-6:])
    all_bars=[b for b in all_bars if b.t.date() in days]
    if not all_bars:
        abort(404)
    f=closed([b for b in all_bars if b.t<when])
    case=next((x for x in evidence(f,sym) if x["key"]==key),None)
    if not case or case["cut"]!=cut:
        abort(409)
    return {**case,"key":f"sample{i+1}"},all_bars


def lesson(item):
    if item.get("variant")=="context":
        return ("Context · Review the draw and the opposing leg first. Check displacement, where the gap formed, "
                "and whether the target was still available. Ep 3–6, 22–25 and 39–41. The timing and thresholds are local adaptations.")
    if item.get("confirmed"):
        return "Ep 3 · slides 16–21, 52. Separate the swing cross, gap and return. Ep 6 · slides 24, 35. Compare displacement and a close beyond the swing."
    if not item.get("shift"):
        return "Ep 4 · slide 28. A raid alone leaves the pattern incomplete."
    return "Ep 4 · slides 7–8. Inspect the three candles. Evaluate later attempts separately. The target filter is an app setting."


def attach(site,state,pool,config):
    try:
        store=Archive(state)
    except Exception:
        # The independent guard and the rest of the app must start even if the
        # scanner database is damaged or storage is unavailable.
        site.logger.error("Scanner storage unavailable. Check free space and database.")
        class Paused:
            def start(self): pass
            def stop(self): pass
        site.extensions["scanner"]=Paused()
        fallback=Blueprint("scanner",__name__)
        @fallback.get("/scanner")
        def page():
            return 'Scanner storage unavailable. <a href="/">Return to Dashboard</a>',503
        @fallback.get("/lab")
        def legacy():
            return redirect("/",302)
        site.register_blueprint(fallback)
        return
    worker=Worker(store,pool,config,site.extensions["market"].calendar)
    site.extensions["scanner"]=worker
    bp=Blueprint("scanner",__name__)
    try:
        from context_service import Context
        worker.context=Context(worker)
    except Exception:
        site.logger.error("Context unavailable. Check calendar and scanner storage.")
    if worker.context:
        bp.add_url_rule("/api/scanner/plan","plan",worker.context.plan_route,methods=["GET","POST"])

    @bp.get("/lab",strict_slashes=False)
    def legacy():
        return redirect("/scanner",302)

    @bp.get("/scanner")
    def page():
        return render_template("scanner.html",symbols=SYMBOLS,evidence=EVIDENCE,options=OPTIONS,
                               samples=range(1,len(EXAMPLES)+1),version="Episode 3 + Context · 5m")

    @bp.get("/api/scanner")
    def status():
        today=str(ist_now().date())
        try:
            day=str(date.fromisoformat(request.args.get("day") or today))
            since=max(0,min(int(request.args.get("since","0")),2**62))
        except (ValueError,OverflowError):
            abort(400)
        result=store.summary(day,since)
        result.update(context={},contextStatus={s:"Context service unavailable" for s in SYMBOLS})
        if worker.context:
            try:worker.context.summary(day,result)
            except Exception:site.logger.error("Context archive unavailable.")
        return jsonify(**result,today=today,day=day,status=worker.snapshot(),
                       now=ist_now().isoformat(timespec="seconds"),provider=config()[0])

    @bp.get("/api/scanner/alerts")
    def alerts():
        import json
        now=ist_now()
        with store.db() as db:
            rows=db.execute("SELECT id,body FROM events WHERE alert>=? ORDER BY id",
                            ((now-timedelta(seconds=60)).isoformat(timespec="seconds"),)).fetchall()
            if worker.context:
                rows.extend(db.execute("SELECT id,body FROM context_events WHERE alert>=? ORDER BY id",
                             ((now-timedelta(seconds=60)).isoformat(timespec="seconds"),)).fetchall())
        return jsonify([dict(id=row["id"],**json.loads(row["body"])) for row in rows])

    @bp.get("/api/scanner/journal")
    def journal():
        return jsonify(entries=store.journal())

    def get_case(key):
        if key in {f"sample{i+1}" for i in range(len(EXAMPLES))}:
            return practice(int(key[6:])-1)
        items=store.groups(key=key)
        if not items:
            abort(404)
        group=items[0]
        # Freeze the review at confirmation, or when a failed pattern was established.
        case=next((row for row in group["trail"] if row["stage"]=="Confirmed"),group["trail"][-1])
        bars=store.minutes(case["symbol"],timestamp(case["raid"]).date())
        if not bars:
            abort(409)
        return group,bars

    @bp.get("/api/scanner/<key>/detail")
    def detail(key):
        event,bars=get_case(key)
        return jsonify(event=event,candles=chart_rows(closed(bars).tail(110)))

    @bp.get("/api/scanner/<key>/chart")
    def chart(key):
        event,bars=get_case(key)
        meta=dict(live=False,market_open=False,source="Scanner archive",provider="archive",
                  quality="Saved",notice="Recorded levels · "+event["model"],minute=bars[-1].t.strftime("%d %b %H:%M"),
                  symbol=event["symbol"],sessions=len({b.t.date() for b in bars}),today_bars=0)
        return jsonify(**chart_payload(bars,"5m",meta,False),scanner=event)

    @bp.route("/api/scanner/<key>/review",methods=["GET","POST"])
    def review(key):
        event,all_bars=get_case(key)
        case=next((row for row in event.get("trail",[]) if row["stage"]=="Confirmed"),event)
        if case["stage"] not in ("Confirmed","Ended"):
            abort(409)
        saved=store.note(key)
        if request.method=="POST":
            payload=request.get_json(silent=True)
            if not isinstance(payload,dict):
                abort(400)
            verdict=payload.get("verdict")
            reason=payload.get("reason")
            marks=payload.get("marks")
            if (verdict not in OPTIONS or not isinstance(reason,str) or not 1<=len(reason.strip())<=800
                    or not isinstance(marks,dict) or set(marks)!=set(EVIDENCE)
                    or any(x not in ["Visible","Inferred","Missing"] for x in marks.values())):
                abort(400)
            saved=store.review(dict(key=key,symbol=case["symbol"],cut=case["cut"],verdict=verdict,
                               reason=reason.strip(),marks=marks,saved=ist_now().isoformat(timespec="seconds")))
        cutoff=timestamp(case["cut"])
        before=[b for b in all_bars if b.t<cutoff]
        if not before or before[-1].t+timedelta(minutes=1)!=cutoff:
            abort(409)
        response=dict(symbol=case["symbol"],cut=case["cut"],saved=saved,
                      candles=chart_rows(closed(before).tail(49)),
                      context=chart_rows(closed(before,15).tail(24)))
        if case.get("variant")=="context":
            from context_engine import stamp
            from scan_store import unpack
            with store.db() as db:
                row=db.execute("SELECT daily FROM context_day WHERE day=? AND symbol=?",
                               (str(cutoff.date()),case["symbol"])).fetchone()
            if row:
                response["daily"]=[[stamp(b.t),b.o,b.h,b.l,b.c] for b in unpack(row[0])[-40:]
                                   if b.t.date()<cutoff.date()]
        if saved:
            # Only after a judgment, never feed future bars into the comparison.
            response.update(case=case,lesson=lesson(case),comparison=compare(before,case))
            if request.args.get("reveal")=="1":
                response["after"]=[r for r in chart_rows(closed(all_bars)) if r[0]>=case["cut"]]
        return jsonify(response)

    site.register_blueprint(bp)
