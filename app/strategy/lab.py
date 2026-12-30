"""Intraday index research. Both paper modes and backtests consume the same closed bars."""

from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, time, timedelta
from itertools import groupby

from app.market.calendar import TradingCalendar
from app.strategy.data import MarketData, clean_session_bars
from app.strategy.ict_transfer.config import Params
from app.strategy.ict_transfer.run import replay

STRATEGIES = {
    "range": "15-minute opening breakout",
    "cross": "9 / 21 EMA crossover",
    "manual": "Manual entries",
    "transfer": "ICT Version A · futures",
}
SYMBOLS = {"NIFTY": "13", "BANKNIFTY": "25"}
OPEN, FLAT = time(9, 15), time(15, 15)


def number(data, key, low, high, *, integer=False):
    try:
        if isinstance(data[key], bool):
            raise ValueError
        value = float(data[key])
    except (TypeError, ValueError, OverflowError, KeyError):
        raise ValueError(f"Enter a valid {key}.") from None
    if not low <= value <= high or (integer and not value.is_integer()):
        raise ValueError(f"{key} must be between {low} and {high}.")
    return int(value) if integer else value


def settings(data, paper=False):
    symbol, strategy = data.get("symbol"), data.get("strategy")
    if (
        not isinstance(symbol, str)
        or not isinstance(strategy, str)
        or symbol not in SYMBOLS
        or strategy not in STRATEGIES
    ):
        raise ValueError("Choose a supported instrument and strategy.")
    if (paper and strategy == "transfer") or (not paper and strategy == "manual"):
        raise ValueError("Strategy unavailable in this mode.")
    cfg = dict(symbol=symbol, strategy=strategy, capital=number(data, "capital", 1, 1e10))
    if strategy != "transfer":
        cfg.update(
            qty=number(data, "qty", 1, 100000, integer=True),
            stop=number(data, "stop", 0.01, 10000),
            reward=number(data, "reward", 0.1, 50),
            fee=number(data, "fee", 0, 1e5),
            slip=number(data, "slip", 0, 1000),
        )
    return cfg


def cache_files(folder, symbol):
    return sorted((folder / "cache" / f"IDX_I-{SYMBOLS[symbol]}").glob("????-??.csv"))


def cached(folder, symbol, start, end):
    bars = []
    for path in cache_files(folder, symbol):
        if start.strftime("%Y-%m") <= path.stem <= end.strftime("%Y-%m"):
            bars += [b for b in MarketData._read(path) if start <= b.t.date() <= end]
    return clean_session_bars(bars, min_bars=1)


def latest(folder, symbol):
    for path in reversed(cache_files(folder, symbol)):
        bars = MarketData._read(path)
        if bars:
            return bars[-1].t.date()
    return None


def check_bars(bars):
    if not bars or bars[0].t.time() != OPEN:
        raise ValueError("The 09:15 opening candle is missing.")
    prev = bars[0].t - timedelta(minutes=1)
    for b in bars:
        if (
            b.t - prev != timedelta(minutes=1)
            or not all(math.isfinite(v) and v > 0 for v in (b.o, b.h, b.l, b.c))
            or not b.l <= min(b.o, b.c) <= max(b.o, b.c) <= b.h
        ):
            raise ValueError("Missing or invalid candles. Choose another session or refresh data.")
        prev = b.t


def blank(cfg):
    return {
        "config": cfg,
        "position": None,
        "pending": None,
        "trades": [],
        "price": None,
        "time": None,
        "fast": None,
        "slow": None,
        "high": None,
        "low": None,
        "count": 0,
    }


def signal(s, b):
    # A crossover uses the current close and both EMAs as of the preceding close.
    n = s["count"]
    f, m = s["fast"], s["slow"]
    s["fast"] = b.c if not n else f + (b.c - f) / 5
    s["slow"] = b.c if not n else m + (b.c - m) / 11
    if n < 15:
        s["high"] = max(s["high"] or b.h, b.h)
        s["low"] = min(s["low"] or b.l, b.l)
    elif s["config"]["strategy"] == "range":
        if s["price"] <= s["high"] < b.c:
            return "long"
        if s["price"] >= s["low"] > b.c:
            return "short"
    elif s["config"]["strategy"] == "cross" and n >= 21:
        if f <= m and s["fast"] > s["slow"]:
            return "long"
        if f >= m and s["fast"] < s["slow"]:
            return "short"
    return None


def advance(s, b, *, warm=False):
    cfg = s["config"]
    # Manual forward requests cannot fill at an open that predates the click.
    wait = s.get("after") and b.t < datetime.fromisoformat(s["after"])
    action = None if wait else s["pending"]
    if not wait:
        s["pending"] = None
        s.pop("after", None)
    stamp = b.t.isoformat(timespec="minutes")
    if action in ("long", "short") and b.t.time() < FLAT:
        sign = 1 if action == "long" else -1
        entry = b.o + sign * cfg["slip"]
        s["position"] = dict(
            side=action,
            opened=stamp,
            entry=round(entry, 4),
            stop=round(entry - sign * cfg["stop"], 4),
            target=round(entry + sign * cfg["stop"] * cfg["reward"], 4),
        )
    p = s["position"]
    if p:
        sign = 1 if p["side"] == "long" else -1
        why = None
        if b.t.time() >= FLAT or action == "exit":
            why, price = ("Time" if b.t.time() >= FLAT else "Manual"), b.o
        elif b.l <= p["stop"] if sign == 1 else b.h >= p["stop"]:
            why, price = "Stop", (min if sign == 1 else max)(b.o, p["stop"])
        elif b.t != datetime.fromisoformat(p["opened"]) and (
            b.h >= p["target"] if sign == 1 else b.l <= p["target"]
        ):
            why, price = "Target", p["target"]
        if why:
            price = round(price - sign * cfg["slip"], 4)
            net = round(sign * (price - p["entry"]) * cfg["qty"] - cfg["fee"], 2)
            s["trades"].append(dict(**p, closed=stamp, exit=price, reason=why, net=net))
            s["position"] = None
            s["pending"] = None
            s.pop("after", None)
    side = signal(s, b)
    if (
        not warm
        and not p
        and not s["pending"]
        and side
        and len(s["trades"]) < 3
        and time(9, 30) <= (b.t + timedelta(minutes=1)).time() <= time(11)
    ):
        s["pending"] = side
    s.update(count=s["count"] + 1, price=b.c, time=stamp)


def stats(trades, capital):
    peak = balance = capital
    dd = 0
    curve = [capital]
    for t in trades:
        balance += t["net"]
        peak = max(peak, balance)
        dd = max(dd, peak - balance)
        curve.append(round(balance, 4))
    n = len(trades)
    wins = sum(t["net"] > 0 for t in trades)
    return dict(
        net=round(balance - capital, 4),
        drawdown=round(dd, 4),
        curve=curve,
        win=round(100 * wins / n, 1) if n else None,
        mean=round((balance - capital) / n, 4) if n else None,
    )


def backtest(folder, cfg, start, end, bars=None):
    trades = []
    reasons = Counter()
    sessions = 0
    futures = cfg["strategy"] == "transfer"
    if futures:
        if not (folder / "ict_transfer" / "contracts.json").is_file():
            raise ValueError("No futures archive. Run the ICT transfer collector first.")
        records = replay(
            folder / "ict_transfer",
            cfg["symbol"],
            Params(equity=cfg["capital"]),
            TradingCalendar(folder, enabled=False),
        )
        for rec in records:
            if not start.isoformat() <= rec["date"] <= end.isoformat():
                continue
            sessions += 1
            if rec["status"] != "TRADE":
                reasons[rec["status"]] += 1
                continue
            for side, info in rec["sides"].items():
                result = info.get("result", {})
                if result.get("r") is None:
                    continue
                order = info["order"]
                exits = result["exits"]
                avg = sum(q * price for _, q, price in exits) / sum(q for _, q, _ in exits)
                trades.append(
                    dict(
                        side=side,
                        opened=result["fill_time"],
                        closed=result["end_time"],
                        entry=order["entry"],
                        exit=round(avg, 4),
                        stop=order["stop"],
                        target=order["tp2"],
                        reason=result["status"],
                        net=result["r"],
                    )
                )
    else:
        if bars is None:
            bars = cached(folder, cfg["symbol"], start, end)
        for _, group in groupby(bars, key=lambda b: b.t.date()):
            day = [b for b in group if b.t.time() <= FLAT]
            try:
                check_bars(day)
                if day[-1].t.time() != FLAT:
                    raise ValueError
            except ValueError:
                reasons["Incomplete"] += 1
                continue
            sessions += 1
            state = blank(cfg)
            for bar in day:
                advance(state, bar)
            trades.extend(state["trades"])
            if not state["trades"]:
                reasons["No signal"] += 1
    if not sessions:
        raise ValueError("No usable sessions in that range. Check the source and dates.")
    return dict(
        config=cfg,
        trades=trades,
        reasons=dict(reasons),
        sessions=sessions,
        unit="R" if futures else "₹",
        **stats(trades, 0 if futures else cfg["capital"]),
    )
