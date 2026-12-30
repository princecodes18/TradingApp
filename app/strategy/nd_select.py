"""NiftyDesk's long-option contract selection, fill and sizing rules.

Ported from the separate NiftyDesk codebase (`niftydesk/strategy.py` universe/candidates and
`niftydesk/execution.py` fill_price/charges/size_order). Pure functions, no I/O, no broker
and no orders. This module is separate from `ml_signals.strikes` and `ict_options.rank`;
`docs/niftydesk.md` lists where the three rule sets differ.

The model-ranking stage of NiftyDesk (a gradient-boosted net-rupees forecast) is not here.
Algo_Trading already has that stage in `app/strategy/ml_signals.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, floor, isfinite

MIN_FEE_DATE = "2024-04-01"
BUCKETS = ("ATM", "ITM", "OTM")


@dataclass(frozen=True)
class Settings:
    per_trade: float = 5000.0  # planned loss per trade, including both legs' estimated costs
    daily_loss: float = 10000.0
    option_stop_pct: float = 20.0  # premium stop below the fill
    max_lots: int = 1
    slippage_ticks: int = 1
    include_expiry: bool = True
    brokerage: float = 20.0  # per executed order
    strike_steps: int = 1  # listed neighbours either side of ATM

    def __post_init__(self):
        if not (
            0 < self.per_trade <= self.daily_loss <= 1e9
            and 0 < self.option_stop_pct < 100
            and 1 <= self.max_lots <= 6
            and 0 <= self.slippage_ticks <= 100
            and 0 <= self.brokerage <= 1000
            and 0 <= self.strike_steps <= 5
        ):
            raise ValueError("Check the risk limits, stop, lots, slippage and strike steps.")


def round_fee(value: float, places: int = 2) -> float:
    """Positive amounts only, commercial half-up rounding."""
    scale = 10**places
    return floor(value * scale + 0.500000001) / scale


def charges(day: str, kind: str, buy: float, sell: float, brokerage: float) -> dict[str, float]:
    """Estimated round-trip charges on a bought-then-sold option. Buy and sell are INR turnover.

    NiftyDesk's schedule. Exchange plus IPFT is one combined rate. STT is on the sale.
    UNVERIFIED against NSE: check before relying on it. `options.option_charges` differs by
    rounding and by omitting IPFT before 2026-03-01 (see docs/niftydesk.md).
    """
    if day < MIN_FEE_DATE:
        raise ValueError("Fee data begins on 1 April 2024.")
    if kind not in ("CE", "PE"):
        raise ValueError("Only calls and puts are supported.")
    stt = 0.0015 if day >= "2026-04-01" else 0.001 if day >= "2024-10-01" else 0.000625
    exchange = 0.0003553 if day >= "2024-10-01" else 0.0005
    turnover = buy + sell
    brokerage = round_fee(2 * brokerage)
    exch = round_fee(turnover * exchange)
    sebi = round_fee(turnover * 0.000001)
    return {
        "brokerage": brokerage,
        "exchange_ipft": exch,
        "sebi": sebi,
        "gst": round_fee((brokerage + exch + sebi) * 0.18),
        "stt": round_fee(sell * stt, 0),
        "stamp": round_fee(buy * 0.00003, 0),
    }


def fill_price(raw: float, side: int, tick: float, slip: int = 0) -> float:
    """Round buys up and sales down to the tick, then add adverse slippage in ticks."""
    if not isfinite(raw) or raw <= 0 or side not in (1, -1):
        raise ValueError("A positive executable price and a side are required.")
    ticks = ceil(raw / tick - 1e-7) if side > 0 else floor(raw / tick + 1e-7)
    return round(max(1, ticks + side * slip) * tick, 6)


def universe(
    strikes: list[float],
    spot: float,
    direction: int,
    steps: int = 1,
    listed: set[tuple[str, float]] | None = None,
) -> list[dict]:
    """ATM first, then ITM/OTM neighbours one grid step at a time. Never bridges a hole.

    `strikes` is the listed ladder of the chosen expiry. `listed` is the set of (kind, strike)
    pairs that exist (default: both kinds at every strike). ATM is the closest listed strike,
    the lower one on a tie. The grid step is the finest listed gap, capped at 50. A ladder
    whose nearest strike is more than half a step from spot yields nothing, so one far
    strike is never relabelled ATM. Only the bought side is returned: CE for direction +1,
    PE for -1.
    """
    if direction not in (-1, 1):
        raise ValueError("Direction must be 1 (call) or -1 (put).")
    ladder = sorted(set(strikes))
    if not ladder:
        return []
    kind = "CE" if direction == 1 else "PE"
    index = min(range(len(ladder)), key=lambda i: (abs(ladder[i] - spot), ladder[i]))
    step = min(50, min((b - a for a, b in zip(ladder, ladder[1:], strict=False)), default=50))
    atm = ladder[index]
    if abs(atm - spot) > step / 2:
        return []
    out = []
    for rel in [0] + [k for d in range(1, steps + 1) for k in (-d, d)]:
        strike = atm + rel * direction * step
        if (listed is None and strike in ladder) or (
            listed is not None and (kind, strike) in listed
        ):
            out.append(
                {
                    "kind": kind,
                    "strike": strike,
                    "bucket": "ATM" if rel == 0 else "ITM" if rel < 0 else "OTM",
                    "rel": rel,
                }
            )
    return out


def screen(candidates: list[dict], quotes: dict[float, dict] | None) -> list[dict]:
    """Keep contracts whose PRIOR completed bar is priced with positive volume.

    `quotes` maps strike to {"close": ..., "volume": ...} for the last completed bar before
    the decision. Contracts with no quote entry are rejected when quotes are supplied.
    With `quotes=None` the screen is skipped and every candidate stays eligible.
    """
    out = []
    for item in candidates:
        item = dict(item)
        if quotes is None:
            item["eligible"], item["reason"] = True, ""
        else:
            q = quotes.get(item["strike"]) or {}
            close, volume = q.get("close"), q.get("volume")
            ok = (
                isinstance(close, int | float)
                and isinstance(volume, int | float)
                and isfinite(close)
                and close > 0
                and volume > 0
            )
            item["eligible"] = ok
            item["reason"] = "" if ok else "No prior priced bar with volume"
            if ok:
                item["price"] = float(close)
        out.append(item)
    return out


def size_order(
    *,
    day: str,
    expiry: str,
    kind: str,
    direction: int,
    reference: float,
    lot: int,
    tick: float,
    settings: Settings,
    cash: float,
    today: float = 0.0,
    lots_limit: int | None = None,
) -> tuple[dict | None, str]:
    """Whole lots only. Refuse any order that cannot fund a lot and its planned stop.

    `cash` is net liquidation value. `today` is realized net P&L so far (gains never raise
    the loss allowance). Returns (order, "") or (None, reason).
    """
    if direction not in (-1, 1) or kind != ("CE" if direction > 0 else "PE"):
        raise ValueError("Buy calls for bullish signals and puts for bearish signals.")
    if lot < 1 or not tick > 0:
        raise ValueError("Lot size and tick must be positive.")
    if expiry < day or (expiry == day and not settings.include_expiry):
        return None, "Ineligible expiry"
    if not (reference > 0 and isfinite(reference)):
        return None, "Missing price"
    budget = min(settings.per_trade, settings.daily_loss + min(0, today))
    if budget <= 0 or cash <= 0:
        return None, "Daily loss limit" if budget <= 0 else "Insufficient cash"
    slip = settings.slippage_ticks
    entry = fill_price(reference, 1, tick, slip)
    stop = fill_price(max(tick, entry * (1 - settings.option_stop_pct / 100)), -1, tick)
    if entry <= stop:
        return None, "Price below stop resolution"
    stop_fill = fill_price(stop, -1, tick, slip)
    cap = min(settings.max_lots, lots_limit if lots_limit is not None else settings.max_lots)
    reason = "Insufficient liquidity"
    for lots in range(cap, 0, -1):
        qty = lot * lots
        fees = charges(day, kind, entry * qty, stop_fill * qty, settings.brokerage)
        risk = round((entry - stop_fill) * qty + sum(fees.values()), 2)
        if risk > budget:
            reason = "Trade risk exceeds remaining budget"
            continue
        required = round(entry * qty + sum(fees.values()), 2)
        if required > cash or risk > cash:
            reason = "Insufficient premium"
            continue
        return {
            "lots": lots,
            "qty": qty,
            "entry": entry,
            "stop": stop,
            "stop_fill": stop_fill,
            "risk": risk,
            "required": required,
            "planned_fees": round(sum(fees.values()), 2),
            "budget": round(budget, 2),
        }, ""
    return None, reason


def round_trip(
    day: str, kind: str, entry: float, exit_price: float, qty: int, brokerage: float = 20.0
) -> dict:
    """Gross, charges and net of one finished long-option round trip."""
    gross = round((exit_price - entry) * qty, 2)
    costs = charges(day, kind, entry * qty, exit_price * qty, brokerage)
    return {
        "gross": gross,
        "charges": costs,
        "fees": round(sum(costs.values()), 2),
        "net": round(gross - sum(costs.values()), 2),
    }
