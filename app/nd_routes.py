"""NiftyDesk option selection page. Pure calculation: no broker call, no order path, no storage."""

from __future__ import annotations

from datetime import date, timedelta

from flask import Blueprint, jsonify, render_template

from app.lab_routes import inputs
from app.strategy import ml_signals as ml
from app.strategy import nd_select as sel
from app.strategy.lab import number

bp = Blueprint("nd", __name__)


@bp.errorhandler(ValueError)
def invalid(exc):
    return jsonify(error=str(exc)), 400


@bp.get("/lab/niftydesk")
def page():
    return render_template("nd_select.html", defaults=sel.Settings())


def day_of(data, key):
    try:
        return date.fromisoformat(str(data[key]))
    except (KeyError, ValueError):
        raise ValueError(f"Enter a valid {key}.") from None


def settings_of(d):
    return sel.Settings(
        per_trade=number(d, "per_trade", 1, 1e9),
        daily_loss=number(d, "daily_loss", 1, 1e9),
        option_stop_pct=number(d, "option_stop_pct", 0.001, 99.9),
        max_lots=number(d, "max_lots", 1, 6, integer=True),
        slippage_ticks=number(d, "slippage_ticks", 0, 100, integer=True),
        strike_steps=number(d, "strike_steps", 0, 5, integer=True),
        brokerage=number(d, "brokerage", 0, 1000),
        include_expiry=d.get("include_expiry") is not False,
    )


def numbers(data, key):
    raw = data.get(key) or []
    if not isinstance(raw, list) or len(raw) > 500:
        raise ValueError(f"{key} must be a short list of strikes.")
    try:
        return {float(x) for x in raw}
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{key} must be numbers.") from None


@bp.post("/api/nd/select")
def select():
    """NiftyDesk's strike rule beside Algo_Trading's ML-lab rule on the same ladder."""
    d = inputs()
    spot = number(d, "spot", 1, 1e7)
    kind = d.get("kind")
    if kind not in ("CE", "PE"):
        raise ValueError("Choose CE or PE.")
    step = number(d, "step", 1, 1000)
    low, high = number(d, "low", 1, 1e7), number(d, "high", 1, 1e7)
    if high < low or (high - low) / step > 400:
        raise ValueError("Use a ladder of at most 400 strikes.")
    steps = number(d, "steps", 0, 5, integer=True)
    ladder = [low + i * step for i in range(int((high - low) / step) + 1)]
    unlisted = numbers(d, "unlisted")
    unpriced = numbers(d, "unpriced")
    direction = 1 if kind == "CE" else -1
    listed = {(k, s) for k in ("CE", "PE") for s in ladder if s not in unlisted}
    found = sel.universe(ladder, spot, direction, steps, listed)
    quotes = {s: {"close": 100.0, "volume": 1000.0} for s in ladder if s not in unpriced}
    nd = sel.screen(found, quotes)
    # Algo_Trading's rule (ml_signals.strikes): nearest listed strike, then index offsets
    # in the listed ladder, so a hole is bridged rather than skipped.
    expiry = date.today() + timedelta(days=7)
    listing = [
        ml.Contract(k, expiry, s, 65, 0.05)
        for k in ("CE", "PE")
        for s in ladder
        if s not in unlisted
    ]
    ours = [
        {"bucket": label.split()[0], "kind": c.kind, "strike": c.strike}
        for label, c in ml.strikes(listing, spot, steps).items()
        if c.kind == kind
    ]
    note = "" if found else "No contract. Spot is not within half a grid step of a listed strike."
    return jsonify(nd=nd, ours=ours, note=note)


@bp.post("/api/nd/size")
def size():
    d = inputs()
    s = settings_of(d)
    kind = d.get("kind")
    if kind not in ("CE", "PE"):
        raise ValueError("Choose CE or PE.")
    trade, expiry = day_of(d, "day"), day_of(d, "expiry")
    order, reason = sel.size_order(
        day=trade.isoformat(),
        expiry=expiry.isoformat(),
        kind=kind,
        direction=1 if kind == "CE" else -1,
        reference=number(d, "reference", 0.05, 1e6),
        lot=number(d, "lot", 1, 100000, integer=True),
        tick=number(d, "tick", 0.001, 100),
        settings=s,
        cash=number(d, "cash", 1, 1e10),
        today=number(d, "today", -1e9, 1e9),
    )
    return jsonify(order=order, reason=reason)
