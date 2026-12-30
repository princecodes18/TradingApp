"""Local trading workspace. Paper and historical simulation do not import the live router."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path

from flask import Blueprint, current_app, jsonify, render_template, request

from app.dhan.auth import IST
from app.dhan.client import DhanAPIError, DhanClient
from app.strategy import lab
from app.strategy.data import clean_session_bars, parse_candles

bp = Blueprint("lab", __name__)
paper_lock = threading.Lock()


def now():
    return datetime.now(IST).replace(tzinfo=None)


def folder():
    return Path(current_app.config["DATA_DIR"])


def day(value):
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError("Select a valid date.") from None


def inputs():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object.")
    return data


@bp.errorhandler(ValueError)
def bad_input(exc):
    return jsonify(error=str(exc)), 400


@bp.errorhandler(DhanAPIError)
def broker_error(exc):
    return jsonify(error="Dhan data unavailable. Check sign-in and the data plan."), 502


@bp.errorhandler(OSError)
def storage_error(exc):
    return jsonify(error="Could not access local market data or the paper ledger."), 503


@bp.get("/lab")
def page():
    dates = {sym: lab.latest(folder(), sym) for sym in lab.SYMBOLS}
    return render_template(
        "lab.html",
        dates={k: str(v or (now().date() - timedelta(days=1))) for k, v in dates.items()},
        strategies=lab.STRATEGIES,
        live=current_app.config["LIVE_ROUTING"] and not current_app.debug,
    )


def download(symbol, start, end):
    token = current_app.extensions["dhan_tokens"].load()
    if token is None:
        raise ValueError("Sign in to Dhan to read minute candles.")
    payload = DhanClient(token).intraday(
        lab.SYMBOLS[symbol], "IDX_I", "INDEX", f"{start} 09:00:00", f"{end} 15:30:00"
    )
    return clean_session_bars(
        [
            b
            for b in parse_candles(payload)
            if start <= b.t.date() <= end and b.t < now().replace(second=0, microsecond=0)
        ],
        min_bars=1,
    )


@bp.post("/api/lab/backtest")
def run_backtest():
    data = inputs()
    cfg = lab.settings(data)
    start, end = day(data.get("start")), day(data.get("end"))
    if end < start or end >= now().date():
        raise ValueError("Use completed dates in chronological order.")
    bars = None
    if cfg["strategy"] != "transfer" and data.get("source") == "dhan":
        if (end - start).days >= 90:
            raise ValueError("Choose up to 90 days for Dhan data.")
        bars = download(cfg["symbol"], start, end)
    return jsonify(lab.backtest(folder(), cfg, start, end, bars))


def ledger():
    return folder() / "lab" / "paper.json"


def read():
    path = ledger()
    return json.loads(path.read_text("utf-8")) if path.exists() else None


def save(state):
    path = ledger()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, allow_nan=False), "utf-8")
    tmp.replace(path)


def view(state):
    if not state:
        return jsonify(state=None)
    summary = lab.stats(state["trades"], state["config"]["capital"])
    return jsonify(state={**state, **summary, "unit": "₹"})


@bp.get("/api/lab/paper")
def paper_status():
    return view(read())


def session_bars(state, day_):
    if state["mode"] == "forward":
        bars = download(state["config"]["symbol"], day_, day_)
    else:
        bars = lab.cached(folder(), state["config"]["symbol"], day_, day_)
    bars = [b for b in bars if b.t.time() <= lab.FLAT]
    lab.check_bars(bars)
    if state["mode"] == "replay" and bars[-1].t.time() != lab.FLAT:
        raise ValueError("This session ends before 15:15. Select a complete day.")
    return bars


@bp.post("/api/lab/paper")
def paper_action():
    data = inputs()
    action = data.get("action")
    with paper_lock:
        state = read()
        if (state or {}).get("version") != data.get("version"):
            return jsonify(error="Session changed in another tab. Reload to sync."), 409
        clock = now()
        if action == "start":
            mode = data.get("mode")
            if mode not in ("forward", "replay"):
                raise ValueError("Choose a paper data source.")
            when = clock.date() if mode == "forward" else day(data.get("day"))
            if mode == "replay" and when >= clock.date():
                raise ValueError("Replay needs a completed day.")
            if mode == "forward" and not time(9, 16) <= clock.time() < lab.FLAT:
                raise ValueError("Forward mode starts between 09:16 and 15:15 IST.")
            if state and data.get("replace") is not True:
                raise ValueError("Confirm replacement of the existing paper session.")
            state = {
                **lab.blank(lab.settings(data, paper=True)),
                "day": str(when),
                "mode": mode,
                "done": False,
            }
            bars = session_bars(state, when)
            if mode == "forward":
                if clock - bars[-1].t >= timedelta(minutes=2):
                    raise ValueError("Waiting for fresh Dhan candles.")
                for b in bars:
                    lab.advance(state, b, warm=True)
            else:
                lab.advance(state, bars[0])
        elif not state or state["done"]:
            raise ValueError("Start a paper session first.")
        elif action == "step":
            bars = session_bars(state, day(state["day"]))
            if len(bars) < state["count"] or bars[state["count"] - 1].t != datetime.fromisoformat(
                state["time"]
            ):
                raise ValueError("Source changed. Restart the session.")
            n = (
                len(bars)
                if state["mode"] == "forward"
                else state["count"] + lab.number(data, "steps", 1, 375, integer=True)
            )
            for b in bars[state["count"] : n]:
                lab.advance(state, b)
            state["done"] = state["time"].endswith("15:15")
        elif action in ("long", "short", "exit", "cancel"):
            if action == "cancel":
                state["pending"] = None
                state.pop("after", None)
            else:
                t = datetime.fromisoformat(state["time"])
                if state["mode"] == "forward" and clock - t >= timedelta(minutes=2):
                    raise ValueError("Update to the latest closed candle before queuing an action.")
                if state["pending"] or bool(state["position"]) != (action == "exit"):
                    raise ValueError("Check your position and queued action.")
                if action != "exit" and (
                    len(state["trades"]) >= 3 or (t + timedelta(minutes=1)).time() >= lab.FLAT
                ):
                    raise ValueError("Entry limit reached for this session.")
                if state["mode"] == "forward":
                    earliest = clock.replace(second=0, microsecond=0) + timedelta(minutes=1)
                    if earliest.time() >= lab.FLAT:
                        raise ValueError("The next open is at or after the automatic exit.")
                    state["after"] = earliest.isoformat()
                state["pending"] = action
        else:
            raise ValueError("Unknown paper action.")
        state["version"] = uuid.uuid4().hex
        save(state)
        return view(state)
