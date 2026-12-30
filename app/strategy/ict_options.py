"""ICT 2022 episodes 2/3 and 16. Spot transfer and option ranking are research extensions.

All times are naive IST. Input bars are stamped at open. No option participates in
setup formation. The existing futures profile keeps its own sizing and fill rules.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd

from app.ict_skill import ict
from app.market.calendar import OPEN
from app.strategy.ict_transfer.config import Params
from app.strategy.ict_transfer.levels import build_levels, round_tick
from app.strategy.ict_transfer.setup import find_setup, session_bars
from app.strategy.ict_transfer.trade import order_gate, pick_target
from app.strategy.options import option_charges

INDICES = {"NIFTY": (13, "NSE"), "SENSEX": (51, "BSE")}
POINT = 0.01  # spot index precision, never used as a derivative tick
MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class Policy:
    capital: float = 500000
    risk: float = 5000
    daily: float = 10000
    premium_stop: float = 0.20
    slip: float = 1.0
    max_spread: float = 0.02
    min_delta: float = 0.35
    max_delta: float = 0.75
    desired_delta: float = 0.55
    min_rr: float = 2.0
    max_drift: float = 0.001
    execution: int = 1
    bias: str = "both"
    model: str = "gap"

    def __post_init__(self):
        if not (
            0 < self.risk <= self.daily <= self.capital <= 1e9
            and 0 < self.premium_stop < 1
            and 0 <= self.slip <= 100
            and 0 < self.max_spread <= 0.1
            and 0 < self.min_delta <= self.desired_delta <= self.max_delta <= 1
            and self.min_rr >= 2
            and 0 < self.max_drift <= 0.01
            and self.execution in (1, 5)
            and self.bias in ("both", "CE", "PE")
            and self.model in ("gap", "block")
        ):
            raise ValueError("Check the timeframe, bias and risk limits.")


def frame(bars, day, through):
    """Reject missing minutes, duplicate times and malformed prices; never fill gaps."""
    start = datetime.combine(day, OPEN)
    rows = [(b.t, b.o, b.h, b.l, b.c) for b in bars if start <= b.t < through]
    df = (
        pd.DataFrame(rows, columns=["time", "open", "high", "low", "close"])
        .set_index("time")
        .sort_index()
    )
    expected = pd.date_range(start, through - MINUTE, freq="min")
    if (
        df.empty
        or not df.index.equals(expected)
        or any(
            not (0 < b.low <= min(b.open, b.close) <= max(b.open, b.close) <= b.high < 1e7)
            or not math.isfinite(b.close)
            for b in df.itertuples()
        )
    ):
        raise ValueError("Missing, duplicate or invalid spot minutes. No entry.")
    return df


def block_open(bars, candidate):
    """Ep3 slides 17–18, Ep18 slide 47. First open in the raid's full up-close run.

    Prices are mirrored for calls. The extreme may itself be a reversal candle.
    Require the run to include the raid or to end just before its extreme.
    """
    raid = bars.loc[candidate.sweep_time : candidate.mss_time]
    j = bars.index.get_loc(raid.high.idxmax())
    if bars.close.iloc[j] <= bars.open.iloc[j]:
        j -= 1
    if j < 0 or bars.close.iloc[j] <= bars.open.iloc[j]:
        return None
    while j > 0 and bars.close.iloc[j - 1] > bars.open.iloc[j - 1]:
        j -= 1
    return float(bars.open.iloc[j])


def scan(df, pdh, pdl, cfg=Policy(), *, mpc=False):
    """R02, R06–12, R15, N-R03/04/08/09. First completed retest per side.

    Mirror calls so the same bearish setup handles both. Entry and invalidation
    are evaluated only after the third candle closes. Never chase a past retest.
    """
    if not 0 < pdl < pdh < 1e7:
        raise ValueError("Previous-session high and low are required.")
    day = df.index[0].date()
    asof = df.index[-1] + MINUTE
    p = Params(equity=cfg.capital, min_rr=cfg.min_rr)
    result = dict(
        day=str(day),
        asof=asof.strftime("%H:%M"),
        spot=float(df.close.iloc[-1]),
        levels={"PDH": pdh, "PDL": pdl},
        status="Opening range",
        setups=[],
    )
    if asof.time() < p.sweep_start:
        return result
    highs, lows, crossed = build_levels(pdh, pdl, 0, df, df, POINT)
    result.update(
        levels={**highs, **lows}, crossed=crossed, status="Waiting for sweep, shift and gap"
    )
    for kind, sign, own, other in (("PE", 1, highs, lows), ("CE", -1, lows, highs)):
        if cfg.bias not in ("both", kind):
            continue
        data = df if sign == 1 else ict.mirror(df)
        bars = session_bars(data, day, cfg.execution)
        higher = session_bars(data, day, 15)
        c, log = find_setup(
            bars,
            higher,
            {k: v * sign for k, v in own.items()},
            POINT,
            p,
            execution_minutes=cfg.execution,
        )
        if not c:
            result["setups"].append(dict(kind=kind, state=log[-1] if log else "Watching"))
            continue
        # Episode 2 swing-extreme stop. Pick targets using only levels known at confirmation.
        stop = round(c.extreme + POINT, 2)
        block = block_open(bars, c)
        refined = block is not None and c.gap[0] <= block <= c.gap[1] and block >= c.eq
        entry = block if cfg.model == "block" and refined else c.entry
        target = pick_target(
            entry,
            stop,
            0,
            {k: v * sign for k, v in other.items()},
            bars[bars.index + cfg.execution * MINUTE <= c.signal_time],
            higher[higher.index + 15 * MINUTE <= c.signal_time],
            p,
        )
        item = dict(
            kind=kind,
            swept=list(c.swept),
            sweep=c.sweep_time.strftime("%H:%M"),
            mss=(c.mss_time + cfg.execution * MINUTE).strftime("%H:%M"),
            shift=sign * c.mss_level,
            confirmed=c.signal_time.strftime("%H:%M"),
            gap=sorted(sign * x for x in c.gap),
            midpoint=c.eq * sign,
            stop=sign * stop,
            target=None if target is None else sign * target,
            level=sign * entry,
            model=cfg.model,
            block=sign * block if block is not None else None,
        )
        result["setups"].append(item)
        if cfg.model == "block" and not refined:
            item["state"] = "No block open inside the gap"
            continue
        if target is None or stop <= entry:
            item["state"] = "No opposing target at 2R"
            continue
        blocked = order_gate(c.signal_time, day, mpc, p)
        if blocked:
            item["state"] = blocked
            continue
        item["state"] = "Waiting for retest"
        for b in data[data.index >= c.signal_time].itertuples():
            t = b.Index + MINUTE
            blocked = order_gate(t, day, mpc, p)
            if blocked or b.high >= stop or b.low <= target or b.close > c.gap[1]:
                item["state"] = blocked or "Invalidated before entry"
                break
            if b.high < entry:
                continue
            if b.low > entry:
                item["state"] = "Gapped through retest"
                break
            # First retest only. No retrospective fill at the FVG.
            if (
                b.close < c.eq
                or b.close <= target
                or (b.close - target) < p.min_rr * (stop - b.close)
            ):
                item["state"] = "Retest lost premium/discount or 2R"
                break
            item.update(
                state="Ready" if t == asof else "Past signal",
                trigger=t.strftime("%H:%M"),
                reference=b.close * sign,
                rr=round((b.close - target) / (stop - b.close), 2),
            )
            break
    ready = [s for s in result["setups"] if s["state"] == "Ready"]
    if len(ready) == 1:
        result.update(status="Confirmed retest", signal=ready[0])
    elif ready:
        result["status"] = "Conflicting directions"
    elif asof.time() >= p.entry_end:
        result["status"] = "Entry window closed"
    elif any(s["state"] == "Waiting for retest" for s in result["setups"]):
        result["status"] = "Waiting for retest"
    elif all(s["state"] != "Watching" for s in result["setups"]):
        result["status"] = "No eligible retest"
    return result


def fees(symbol, entry, exit_price, lot, day):
    charges = option_charges(entry, exit_price, lot, day)
    # BSE planning reserve only. This is not a verified exchange tariff.
    if symbol == "SENSEX":
        reserve = (entry + exit_price) * lot * 0.0004
        return charges.total + max(0, reserve - charges.exchange) * 1.18
    return charges.total


def rank(symbol, day, signal, chain, contracts, cfg, budget, equity, *, historical=False):
    """ATM and the immediate listed neighbors. Match each quote to dated master metadata.
    Delta preference is an execution heuristic, never a forecast or an ICT teaching.
    """
    spot = float(chain["last_price"])
    if not math.isfinite(spot) or abs(spot / signal["reference"] - 1) > cfg.max_drift:
        raise ValueError("Chain and spot disagree. Wait for synchronized data.")
    kind = signal["kind"]
    direction = 1 if kind == "CE" else -1
    distance = (spot - signal["stop"]) * direction
    reward = (signal["target"] - spot) * direction
    if (
        distance <= 0
        or reward < cfg.min_rr * distance
        or (spot - signal["midpoint"]) * direction > 0
    ):
        raise ValueError("Spot moved outside the original setup. No entry.")
    valid = [
        k
        for k in contracts
        if k["symbol"] == symbol and k["kind"] == kind and k["expiry"] >= str(day)
    ]
    if not valid:
        raise ValueError("No current contract metadata.")
    expiry = min(k["expiry"] for k in valid)
    ladder = sorted((k for k in valid if k["expiry"] == expiry), key=lambda x: x["strike"])
    if len({k["strike"] for k in ladder}) != len(ladder) or len(ladder) < 3:
        raise ValueError("Incomplete or ambiguous strike ladder.")
    mid = min(range(len(ladder)), key=lambda i: abs(ladder[i]["strike"] - spot))
    if mid in (0, len(ladder) - 1):
        raise ValueError("Spot must be bracketed by listed strikes.")
    oc = {float(key): value for key, value in chain["oc"].items()}
    rows = []
    for label, idx in (("ATM", mid), ("ITM", mid - direction), ("OTM", mid + direction)):
        k = ladder[idx]
        row = {**k, "category": label}
        rows.append(row)
        q = (oc.get(k["strike"]) or {}).get(kind.lower()) or {}
        try:
            if historical:
                bid = ask = float(q["close"])
                volume, oi = float(q["volume"]), float(q["oi"])
                depth_b = depth_a = volume
            else:
                if str(q["security_id"]) != k["sid"]:
                    raise ValueError
                bid, ask, depth_b, depth_a, volume, oi = [
                    float(q[f])
                    for f in (
                        "top_bid_price",
                        "top_ask_price",
                        "top_bid_quantity",
                        "top_ask_quantity",
                        "volume",
                        "oi",
                    )
                ]
            delta = direction * float(q["greeks"]["delta"])
            if not all(math.isfinite(x) for x in (bid, ask, depth_b, depth_a, volume, oi, delta)):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            row["reason"] = "Missing or mismatched contract quote"
            continue
        lot, tick = k["lot"], k["tick"]
        row.update(delta=round(direction * delta, 4), oi=oi, volume=volume)
        if historical:
            row.update(close=ask, provisional=True)
        else:
            row.update(bid=bid, ask=ask)
        if not 0 < bid <= ask or min(depth_a, depth_b, volume, oi) < lot:
            row["reason"] = "No volume or OI" if historical else "No two-sided market for one lot"
            continue
        spread = (ask - bid) / ask
        if not historical:
            row["spread"] = round(100 * spread, 3)
        if spread > cfg.max_spread:
            row["reason"] = "Wide spread"
            continue
        if not cfg.min_delta <= delta <= cfg.max_delta:
            row["reason"] = "Delta outside band"
            continue
        entry = round_tick(ask + cfg.slip, tick, True)
        stop = round_tick(entry * (1 - cfg.premium_stop), tick, False)
        worst = max(tick, round_tick(stop - cfg.slip - (ask - bid), tick, False))
        charges = fees(symbol, entry, worst, lot, day)
        risk = round((entry - worst) * lot + charges, 2)
        row.update(
            entry=entry,
            premium_stop=stop,
            risk=risk,
            fees=round(charges, 2),
            debit=round(entry * lot, 2),
        )
        if stop <= 0 or stop >= bid or entry * lot + charges > equity or risk > budget:
            row["reason"] = "Premium, capital or risk limit"
            continue
        friction = (entry - bid + cfg.slip) * lot + charges
        if delta * reward * lot <= friction:
            row["reason"] = "Target move too small for costs"
            continue
        row.update(
            reason="Provisional" if historical else "Eligible",
            score=round(abs(delta - cfg.desired_delta) + spread, 6),
        )
    eligible = [r for r in rows if "score" in r]
    best = min(eligible, key=lambda r: (r["score"], -r["oi"], -r["volume"])) if eligible else None
    return dict(candidates=rows, selected=best, chain_spot=spot, expiry=expiry)
