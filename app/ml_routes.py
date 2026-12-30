"""Offline validation UI. Only the explicit final action can open the reserved tapes."""

from __future__ import annotations

import threading
from datetime import datetime

from flask import Blueprint, jsonify, render_template, request, send_file

from app.dhan.auth import IST
from app.lab_routes import folder, inputs
from app.strategy import ml_archive as archive
from app.strategy.lab import number
from app.strategy.ml_signals import ACCOUNTS, Config
from app.strategy.ml_validation import METHODS

bp = Blueprint("ml", __name__)
lock = threading.Lock()


def directory():
    return folder() / "ml" / "NIFTY"


def config(d):
    return Config(
        futures_capital=number(d, "futures_capital", 1, 1e10),
        options_capital=number(d, "options_capital", 1, 1e10),
        risk=number(d, "risk", 1, 1e9),
        daily=number(d, "daily", 1, 1e9),
        futures_stop=number(d, "futures_stop", 0.001, 99) / 100,
        options_stop=number(d, "options_stop", 0.001, 99) / 100,
        futures_slip=number(d, "futures_slip", 0, 100),
        options_slip=number(d, "options_slip", 0, 100),
        trend=number(d, "trend", 3, 120, integer=True),
        setup=number(d, "setup", 2, 60, integer=True),
        offset=number(d, "offset", 1, 10, integer=True),
        cutoff=number(d, "cutoff", 60, 374, integer=True),
    )


@bp.errorhandler(ValueError)
def invalid(exc):
    return jsonify(error=str(exc)), 400


@bp.get("/lab/ml")
def page():
    today = datetime.now(IST)
    return render_template(
        "ml.html", start=f"{today.year - 2}-{today.month:02d}", accounts=ACCOUNTS, methods=METHODS
    )


@bp.get("/api/ml/coverage")
def coverage():
    info = archive.coverage(directory(), request.args.get("first"))
    saved = options_study(info["months"][0])
    info["options_reports"] = [
        phase for phase in ("walk", "final") if (saved / f"{phase}.json").is_file()
    ]
    return jsonify(info)


def options_study(first):
    return directory().parent / "options" / "NIFTY" / "runs" / first


@bp.get("/api/ml/report/<first>/<phase>")
def report(first, phase):
    key = archive.sequence(first)[0]
    if phase in ("options-walk", "options-final"):
        path = options_study(key) / f"{phase.removeprefix('options-')}.json"
    elif phase in ("walk", "final"):
        path = directory() / "runs" / key / f"{phase}.json"
    else:
        raise ValueError("Unknown evaluation.")
    if not path.is_file():
        return jsonify(error="No saved evaluation."), 404
    return send_file(path.resolve(), as_attachment=True, download_name=f"NIFTY-{key}-{phase}.json")


@bp.post("/api/ml/run")
def evaluate():
    d = inputs()
    first = archive.sequence(d.get("first"))[0]
    phase = d.get("phase")
    if phase not in ("walk", "final") or (phase == "final" and d.get("release") is not True):
        raise ValueError("Explicit release required for the final evaluation.")
    if archive.sequence(first)[23 if phase == "final" else 20] >= datetime.now(IST).strftime(
        "%Y-%m"
    ):
        raise ValueError("Use completed calendar months.")
    if not lock.acquire(blocking=False):
        return jsonify(error="Another validation is running."), 409
    try:
        result = archive.run(directory(), first, config(d), phase == "final")
        return jsonify(result)
    except OSError:
        return jsonify(error="Could not read or save the research archive."), 503
    finally:
        lock.release()
