"""Research journal pages: historical runs of the lab strategies. Research only, no orders."""

from __future__ import annotations

from datetime import date, timedelta

from flask import Blueprint, jsonify, render_template

from app.lab_routes import day, folder, inputs
from app.strategy import lab, options_history
from app.strategy import research_journal as rj

bp = Blueprint("rj", __name__)
RUNNABLE = {k: v for k, v in lab.STRATEGIES.items() if k != "manual"}


@bp.errorhandler(ValueError)
def invalid(exc):
    return jsonify(error=str(exc)), 400


@bp.get("/lab/journal")
def page():
    end = lab.latest(folder(), "NIFTY") or date.today() - timedelta(days=1)
    return render_template(
        "rj.html",
        strategies=RUNNABLE,
        symbols=lab.SYMBOLS,
        start=end - timedelta(days=180),
        end=end,
        options=options_history.coverage(folder()),
    )


@bp.post("/api/rj/run")
def run():
    d = inputs()
    cfg = lab.settings(d)
    start, end = day(d.get("start")), day(d.get("end"))
    if not start < end < date.today() or (end - start).days > 366 * 6:
        raise ValueError("Use a finished range of at most six years, start before end.")
    qty = None
    if d.get("price") == "option":
        qty = lab.number(d, "qty", 1, 100000, integer=True)
    return jsonify(run=rj.run(folder(), cfg, start, end, qty)), 201


@bp.get("/api/rj/runs")
def runs():
    return jsonify(runs=rj.runs(folder()))


@bp.get("/api/rj/runs/<run_id>")
def one(run_id):
    return jsonify(rj.load(folder(), run_id))
