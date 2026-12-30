"""NIFTY contract research. Times are minutes from 09:15 IST, stamped at bar open."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from app.strategy.ict_transfer.config import Params
from app.strategy.options import option_charges

CATEGORIES = tuple(
    f"{distance} {kind}" for kind in ("CE", "PE") for distance in ("ATM", "ITM", "OTM")
)
ACCOUNTS = ("Futures", "Options", *CATEGORIES)
FEATURES = (
    "direction",
    "momentum_1",
    "momentum_setup",
    "momentum_trend",
    "volatility",
    "setup_range",
    "trend_range",
    "break_distance",
    "minute",
    "basis",
    "premium",
    "oi",
    "futures_oi",
    "days_to_expiry",
    "strike_distance",
    "option_side",
    "aligned",
    "contract_range",
    "lot",
)


@dataclass(frozen=True)
class Config:
    futures_capital: float = 500000
    options_capital: float = 500000
    risk: float = 5000
    daily: float = 10000
    futures_stop: float = 0.002
    options_stop: float = 0.20
    futures_slip: float = 0.5
    options_slip: float = 1.0
    trend: int = 15
    setup: int = 5
    offset: int = 1
    cutoff: int = 360

    def __post_init__(self):
        if not (
            1 <= self.options_capital <= 1e10
            and 1 <= self.futures_capital <= 1e10
            and 0 < self.risk <= self.daily <= min(self.options_capital, self.futures_capital)
            and 0 < self.futures_stop < 1
            and 0 < self.options_stop < 1
            and 0 <= self.futures_slip <= 100
            and 0 <= self.options_slip <= 100
            and 1 <= self.offset <= 10
            and 1 < self.setup < self.trend < self.cutoff <= 374
            and all(type(x) is int for x in [self.offset, self.setup, self.trend, self.cutoff])
        ):
            raise ValueError("Check capital, risk, stops, slippage and candle lengths.")


@dataclass(frozen=True)
class Contract:
    kind: str
    expiry: date
    strike: float
    lot: int
    tick: float


@dataclass(frozen=True, slots=True)
class Price:
    o: float
    h: float
    l: float  # noqa: E741
    c: float
    oi: float = math.nan


@dataclass
class Session:
    day: date
    spot: dict[int, Price] = field(default_factory=dict)
    prices: dict[Contract, dict[int, Price]] = field(default_factory=dict)

    def nearest(self, future):
        valid = [k for k in self.prices if k.expiry >= self.day and (k.kind == "FUT") == future]
        if not valid:
            raise ValueError(f"{self.day} missing listed {'futures' if future else 'options'}.")
        front = min(k.expiry for k in valid)
        return [k for k in valid if k.expiry == front]


def clock(i):
    minute = 555 + i
    return f"{minute // 60:02d}:{minute % 60:02d}"


def strikes(listing, spot, offset):
    levels = sorted({k.strike for k in listing})
    if not levels or not levels[0] <= spot <= levels[-1]:
        return {}
    mid = min(range(len(levels)), key=lambda j: abs(levels[j] - spot))
    by_key = {(k.kind, k.strike): k for k in listing}
    out = {}
    for kind, sign in (("CE", 1), ("PE", -1)):
        for bucket, j in (("ATM", mid), ("ITM", mid - sign * offset), ("OTM", mid + sign * offset)):
            if 0 <= j < len(levels) and (kind, levels[j]) in by_key:
                out[f"{bucket} {kind}"] = by_key[kind, levels[j]]
    return out


def direction(spot, i, length):
    end = (i + 1) // length * length
    if end < length:
        return 0
    move = spot[end - 1].c - spot[end - length].o
    return int(move > 0) - int(move < 0)


def signals(spot, cfg):
    """A single completed 1m close outside each prior aligned setup range."""
    used = set()
    for i in range(cfg.trend, min(len(spot), cfg.cutoff - 1)):
        end = i // cfg.setup * cfg.setup
        sign = direction(spot, i, cfg.trend)
        if not sign or end in used or direction(spot, i - 1, cfg.setup) != sign:
            continue
        window = [spot[j] for j in range(end - cfg.setup, end)]
        high = max(b.h for b in window)
        low = min(b.l for b in window)
        edge = high if sign == 1 else low
        if sign * (spot[i].c - edge) <= 0 or sign * (spot[i - 1].c - edge) > 0:
            continue
        used.add(end)
        trend_end = (i + 1) // cfg.trend * cfg.trend
        trend = [spot[j] for j in range(trend_end - cfg.trend, trend_end)]
        changes = [spot[j].c / spot[j - 1].c - 1 for j in range(i - cfg.trend + 1, i + 1)]
        avg = sum(changes) / len(changes)
        vol = math.sqrt(sum((x - avg) ** 2 for x in changes) / len(changes))
        yield (
            i,
            sign,
            (
                sign,
                changes[-1],
                window[-1].c / window[0].o - 1,
                trend[-1].c / trend[0].o - 1,
                vol,
                high - low,
                max(b.h for b in trend) - min(b.l for b in trend),
                abs(spot[i].c - edge),
                i,
            ),
        )


def charges(k, entry, exit_price, d):
    if k.kind != "FUT":
        return option_charges(entry, exit_price, k.lot, d).total
    # Existing estimated per-unit fee plus STT on the sale. Short sale is on entry.
    return Params(equity=1).charges(exit_price, d) * k.lot


def stop_and_risk(k, price, side, slip, d, cfg):
    frac = cfg.futures_stop if k.kind == "FUT" else cfg.options_stop
    entry = price + side * slip
    units = entry * (1 - side * frac) / k.tick
    stop = round((math.floor(units + 1e-9) if side > 0 else math.ceil(units - 1e-9)) * k.tick, 6)
    exit_price = max(k.tick, stop - side * slip)
    fees = charges(k, entry, exit_price if side == 1 else entry, d)
    return stop, round((entry - exit_price) * side * k.lot + fees, 2)


@dataclass
class Opportunity:
    i: int
    direction: int
    category: str
    contract: Contract
    x: tuple
    risk: float
    out: dict | None
    extra_slip: float = 0
    premium_cost: float = 0


@dataclass
class Examples:
    day: date
    expiries: dict
    events: dict = field(default_factory=dict)
    skipped: Counter = field(default_factory=Counter)


def simulate(s, k, i, sign, cfg, slip, trend, *, exit_after_gap=False):
    """Isolated one-lot label. Never switch contracts after entry, even across ATM changes."""
    bars = s.prices[k]
    if i + 1 not in bars:
        return None
    raw = bars[i + 1].o
    entry = raw + sign * slip
    stop, risk = stop_and_risk(k, raw, sign, slip, s.day, cfg)
    if risk > cfg.risk or entry <= 0 or stop <= 0:
        return None
    for j in range(i + 1, cfg.cutoff + 1):
        if j not in bars:
            if exit_after_gap:
                # Research sensitivity for incomplete tapes. Never switch strikes or
                # assume a stop filled at its trigger during an unobserved interval.
                resume = next((t for t in range(j + 1, cfg.cutoff + 1) if t in bars), None)
                if resume is not None:
                    j = resume
                    reason, px = "Data gap", bars[j].o
                    break
            raise ValueError(
                f"{s.day} {clock(j)} missing open-position price for {k}. Repair data."
            )
        b = bars[j]
        if j == cfg.cutoff:
            reason, px = "Cutoff", b.o
        elif j > i + 1 and direction(s.spot, j - 1, cfg.trend) == -trend:
            reason, px = "Reversal", b.o
        elif b.l <= stop if sign == 1 else b.h >= stop:
            reason, px = "Stop", (min if sign == 1 else max)(stop, b.o)
        else:
            continue
        break
    exit_price = max(k.tick, px - sign * slip)
    fees = charges(k, entry, exit_price if sign == 1 else entry, s.day)
    gross = (px - raw) * sign * k.lot
    slip_cost = ((entry - raw) + (px - exit_price)) * sign * k.lot
    costs = round(fees + slip_cost, 2)
    return dict(
        date=str(s.day),
        signal=clock(i + 1),
        entry_time=clock(i + 1),
        exit_time=clock(j),
        last=j,
        kind=k.kind,
        expiry=str(k.expiry),
        expiry_day=s.day == k.expiry,
        side="BUY" if sign > 0 else "SELL",
        strike=k.strike,
        lot=k.lot,
        stop=stop,
        entry=round(entry, 5),
        exit=round(exit_price, 5),
        reason=reason,
        risk=risk,
        gross=round(gross, 2),
        charges=round(fees, 2),
        slippage=round(slip_cost, 2),
        costs=costs,
        net=round(gross - costs, 2),
    )


def examples(s, cfg, multiple=1, *, options_only=False, exit_after_gap=False):
    if not all(i in s.spot for i in range(cfg.cutoff + 1)):
        raise ValueError(f"{s.day} incomplete NIFTY spot minutes through {clock(cfg.cutoff)}.")
    futures = [] if options_only else s.nearest(True)
    options = s.nearest(False)
    if not options_only and len(futures) != 1:
        raise ValueError(f"{s.day} ambiguous monthly future.")
    future = futures[0] if futures else None
    out = Examples(s.day, {"Options": options[0].expiry})
    if future:
        out.expiries["Futures"] = future.expiry
    for i, trend, features in signals(s.spot, cfg):
        spot = s.spot[i].c
        fb = s.prices[future].get(i) if future else None
        chosen = strikes(options, spot, cfg.offset)
        out.skipped["missing listing"] += 6 - len(chosen)
        instruments = {"Futures": future, **chosen} if future else chosen
        for cat, k in instruments.items():
            b = s.prices[k].get(i)
            if not b:
                out.skipped["missing decision price"] += 1
                continue
            fut = k.kind == "FUT"
            sign = trend if fut else 1
            slip = (
                math.ceil((cfg.futures_slip if fut else cfg.options_slip) / k.tick - 1e-9)
                * k.tick
                * multiple
            )
            stop, risk = stop_and_risk(k, b.c, sign, slip, s.day, cfg)
            if risk > cfg.risk or stop <= 0 or b.c <= slip:
                out.skipped["risk"] += 1
                continue
            cp = 0 if fut else (1 if k.kind == "CE" else -1)
            x = features + (
                fb.c - spot if fb else math.nan,
                math.nan if fut else b.c,
                b.oi,
                fb.oi if fb else math.nan,
                (k.expiry - s.day).days + (375 - i - 1) / 1440,
                0 if fut else k.strike - spot,
                cp,
                int(not cp or cp == trend),
                b.h - b.l,
                k.lot,
            )
            trade = simulate(s, k, i, sign, cfg, slip, trend, exit_after_gap=exit_after_gap)
            if trade is None:
                out.skipped["no fill or opening risk"] += 1
            extra = 2 * k.lot * slip * (multiple - 1) / multiple
            premium_cost = 0 if fut else (b.c + slip) * k.lot + charges(k, b.c + slip, stop, s.day)
            out.events.setdefault(i, []).append(
                Opportunity(i, trend, cat, k, x, risk, trade, extra, premium_cost)
            )
    return out
