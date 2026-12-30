"""Independently persisted, browser-driven ICT options simulation. No live order access."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta

from flask import Blueprint, current_app, jsonify, render_template

from app.dhan import ict_quotes
from app.dhan.client import DhanAPIError, DhanClient
from app.lab_routes import folder, inputs, now
from app.market.calendar import OPEN, session_rules
from app.strategy.data import parse_candles
from app.strategy.ict_options import INDICES, MINUTE, Policy, fees
from app.strategy.ict_transfer.config import Params
from app.strategy.ict_transfer.levels import round_tick

bp = Blueprint("ict_options", __name__)
lock = threading.Lock()
CFG = Policy()
WINDOW = Params(equity=CFG.capital)
last_poll = None


def root():
    return folder() / "ict_options"


def read():
    p = root() / "paper.json"
    return json.loads(p.read_text()) if p.exists() else dict(position=None, trades=[])


def save(state):
    root().mkdir(parents=True, exist_ok=True)
    p = root() / "paper.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, allow_nan=False))
    tmp.replace(p)


def account(state, day):
    equity = round(CFG.capital + sum(r["net"] for r in state["trades"]), 2)
    daily = round(sum(r["net"] for r in state["trades"] if r["day"] == str(day)), 2)
    return dict(
        **state, equity=equity, daily=daily, budget=max(0, min(equity, CFG.risk, CFG.daily + daily))
    )


def open_paper(state, view, at):
    option = view.get("selected")
    if state["position"] or not option or option.get("provisional"):
        raise ValueError("No available entry.")
    key = f"{option['symbol']} {view['day']} {view['asof']}"
    if any(t["key"] == key for t in state["trades"]):
        raise ValueError("Already traded this signal.")
    if str(at.date()) != view["day"] or at.strftime("%H:%M") != view["asof"]:
        raise ValueError("Retest is no longer current.")
    acct = account(state, at.date())
    if option["risk"] > acct["budget"] or option["debit"] + option["fees"] > acct["equity"]:
        raise ValueError("Risk or cash limit reached.")
    state["position"] = dict(
        **option,
        key=key,
        day=view["day"],
        opened=at.isoformat(timespec="seconds"),
        signal=view["signal"],
        mark=option["bid"],
    )
    state["position"].pop("reason", None)


def close_reason(pos, spot_bars, option_bars, bid, at, manual):
    if manual:
        return "Manual exit"
    if at.time() >= WINDOW.flatten:
        return "Intraday cutoff"
    if bid <= pos["premium_stop"]:
        return "Premium stop"
    # Ignore any minute containing pre-entry trades. A gap exits at the current bid.
    stamp = datetime.fromisoformat(pos["opened"])
    first = stamp.replace(second=0, microsecond=0) + (MINUTE if stamp.second else timedelta(0))
    end = at.replace(second=0, microsecond=0)
    while first < end:
        s = spot_bars.get(first)
        opt = option_bars.get(first)
        if s is None or opt is None:
            return "Missing candle"
        if opt.l <= pos["premium_stop"]:
            return "Premium stop"
        call = pos["kind"] == "CE"
        if s.l <= pos["signal"]["stop"] if call else s.h >= pos["signal"]["stop"]:
            return "Spot invalidation"
        if s.h >= pos["signal"]["target"] if call else s.l <= pos["signal"]["target"]:
            return "Spot target"
        first += MINUTE
    return None


def manage(broker, state, at, manual):
    pos = state["position"]
    symbol = pos["symbol"]
    if str(at.date()) != pos["day"]:
        # No overnight fill invented after the browser or broker went offline.
        if not manual:
            raise ValueError(
                "Prior session missed its exit. Use Close paper to mark it unresolved."
            )
        state.setdefault("unresolved", []).append(pos)
        state["position"] = None
        return "Unresolved prior session excluded from P&L"
    if at.time() >= session_rules(at.date())["fo_close"]:
        raise ValueError("Market closed. A current exit price cannot be established.")
    start = pos["opened"].split("T")[0] + " " + pos["opened"].split("T")[1][:5] + ":00"
    end = at.strftime("%Y-%m-%d %H:%M:%S")
    spot = {}
    option = {}
    if not manual and at.time() < WINDOW.flatten and end[:16] > start[:16]:

        def bars(sid, segment, instrument):
            return {
                b.t: b for b in parse_candles(broker.intraday(sid, segment, instrument, start, end))
            }

        spot = bars(str(INDICES[symbol][0]), "IDX_I", "INDEX")
        option = bars(pos["sid"], INDICES[symbol][1] + "_FNO", "OPTIDX")
    q = ict_quotes.quotes(broker, symbol, [pos["sid"]], now).get(pos["sid"])
    if not q or not float(q["top_bid_quantity"]) >= pos["lot"]:
        raise ValueError("No fresh bid for a full lot. Position remains open.")
    bid = float(q["top_bid_price"])
    if not 0 < bid < 1e7:
        raise ValueError("Unusable bid. Position remains open.")
    pos["mark"] = bid
    px = max(pos["tick"], round_tick(bid - CFG.slip, pos["tick"], False))
    charges = fees(symbol, pos["entry"], px, pos["lot"], at.date())
    gross = (px - pos["entry"]) * pos["lot"]
    net = round(gross - charges, 2)
    pos["marked_net"] = net
    reason = close_reason(pos, spot, option, bid, now(), manual)
    if account(state, at.date())["daily"] + net <= -CFG.daily:
        reason = "Daily loss limit"
    if reason:
        state["trades"].append(
            dict(
                **pos,
                exit=px,
                closed=now().isoformat(timespec="seconds"),
                gross=round(gross, 2),
                charges=round(charges, 2),
                net=net,
                reason=reason,
            )
        )
        state["position"] = None
    return reason or "Monitoring fixed strike"


@bp.get("/lab/ict-options")
def page():
    return render_template("ict_options.html")


@bp.get("/api/ict-options")
def status():
    return jsonify(account(read(), now().date()))


@bp.get("/api/ict-options/examples/<symbol>/<int:size>/<model>")
def examples(symbol, size, model):
    if symbol not in INDICES or size not in (1, 5) or model not in ("gap", "block"):
        return jsonify(error="Unknown index or timeframe."), 400
    suffix = "-block" if model == "block" else ""
    p = root() / "examples" / f"{symbol}-{size}{suffix}.json"
    return jsonify(json.loads(p.read_text()) if p.exists() else [])


@bp.post("/api/ict-options")
def poll():
    global last_poll
    try:
        data = inputs()
        action = data.get("action")
        symbol = data.get("symbol")
        if action not in ("scan", "paper", "close") or symbol not in INDICES:
            raise ValueError("Select an index and action.")
        cfg = Policy(
            execution=int(data.get("execution", 1)),
            bias=data.get("bias", "both"),
            model=data.get("model", "gap"),
        )
        with lock:
            at = now()
            state = read()
            acct = account(state, at.date())
            if action == "close" and not state["position"]:
                raise ValueError("No paper position.")
            if not state["position"] and not OPEN <= at.time() < WINDOW.entry_end:
                raise ValueError(
                    "Spot scan runs from 09:15 to 11:30 IST. See saved examples below."
                )
            if last_poll and 0 <= (at - last_poll).total_seconds() < 4:
                return jsonify(error="Please wait four seconds between Dhan updates."), 429
            last_poll = at
            token = current_app.extensions["dhan_tokens"].load()
            if not token:
                raise ValueError("Sign in to Dhan to read live market data.")
            client = DhanClient(token)
            if state["position"]:
                reason = manage(client, state, at, action == "close")
                save(state)
                return jsonify(account=account(state, at.date()), view=dict(status=reason))
            if session_rules(at.date())["special"]:
                raise ValueError("Special session excluded.")
            view = ict_quotes.spot_view(client, symbol, at.replace(second=0, microsecond=0), cfg)
            if view.get("signal"):
                contracts = ict_quotes.master(root(), at.date())
                view.update(
                    ict_quotes.entry_chain(
                        client,
                        symbol,
                        at.date(),
                        view["signal"],
                        contracts,
                        cfg,
                        acct["budget"],
                        acct["equity"],
                        now,
                    )
                )
                if now().strftime("%H:%M") != view["asof"]:
                    raise ValueError("Quote arrived after the signal expired. Scan again.")
                if not view["selected"]:
                    view["status"] = "No eligible contract"
                elif action == "paper":
                    open_paper(state, view, now())
                    save(state)
                    view["status"] = "One paper lot opened"
            return jsonify(account=account(state, at.date()), view=view)
    except (DhanAPIError, OSError, KeyError, TypeError, IndexError, OverflowError):
        return jsonify(
            error="Market data or ledger unavailable. Check the account before retrying."
        ), 503
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
