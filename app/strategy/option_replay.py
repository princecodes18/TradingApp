"""Re-price lab trades on the downloaded option candles (data/options_history).

The lab strategies decide when to be long or short the index. This module asks what the same
decisions would have cost as one bought option: a long signal buys the ATM call, a short signal
buys the ATM put, and the exit follows that same strike. Research only, no orders.

Fill rules (assumptions, not facts about the market):
- Entry at the open of the signal's entry minute, on the strike Dhan labels ATM that minute.
- Exit at the open of the exit minute, or of the next minute when the index stop or target
  fired inside the bar (a one-minute reaction delay). The first of the next five minutes in
  which that strike has a candle is used.
- Buys round up and sells down to the tick, then one tick of slippage each way.
- Costs come from options.option_charges, the same estimate the other studies use.
- A trade is dropped, and counted, when there is no candle for it. The downloaded band is the
  ATM strike and one either side, so a strike that has drifted further away drops out, and
  winners drift out more often than losers. ``dropped_index_net`` is the index result of the
  trades dropped for that reason, so the bias can be read.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from app.dhan.auth import IST
from app.strategy import nd_select as sel
from app.strategy import options_history as oh
from app.strategy.options import option_charges

TICK = 0.05
SLIP_TICKS = 1
BROKERAGE = 20.0
REACH = 5  # minutes after the exit minute in which a candle for the strike is accepted
BAND = "Strike left the downloaded band"
AT_OPEN = ("Time", "Manual")  # exits taken at a bar open rather than inside a bar


def day_book(folder: Path, underlying: str, day: date) -> dict:
    """{CE|PE: {minute: [{shift, strike, open, volume}]}} for one session."""
    base = folder / "options_history" / underlying
    book = {"CE": defaultdict(list), "PE": defaultdict(list)}
    for start in (day, day - timedelta(days=1)):
        for path in base.glob(f"{start}_*_*.json.gz"):
            m = oh.NAME.match(path.name)
            if not m:
                continue
            data = oh.read(path)
            for i, ts in enumerate(data["timestamp"]):
                t = datetime.fromtimestamp(ts, IST).replace(tzinfo=None)
                if t.date() == day:
                    book[m[2]][t].append(
                        dict(
                            shift=int(m[3]),
                            strike=data["strike"][i],
                            open=data["open"][i],
                            volume=data["volume"][i],
                        )
                    )
    return book


def _minute(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=None, second=0, microsecond=0)


def reprice(
    folder: Path,
    underlying: str,
    trades: list[dict],
    qty: int,
    brokerage: float = BROKERAGE,
    rupees: bool = True,
) -> tuple[list[dict], dict]:
    """Option version of each lab trade, plus counts of what could not be priced."""
    out, skipped, dropped = [], Counter(), 0.0
    books: dict[date, dict] = {}
    for t in trades:
        opened = _minute(t["opened"])
        day = opened.date()
        if day not in books:
            books[day] = day_book(folder, underlying, day)
        kind = "CE" if t["side"] == "long" else "PE"
        rows = books[day][kind]
        why = None
        atm = next((r for r in rows.get(opened, []) if r["shift"] == 0), None)
        if not rows:
            why = "No option data for the day"
        elif atm is None or not atm["open"] > 0 or not atm["volume"] > 0:
            why = "No traded ATM candle at entry"
        else:
            at = _minute(t["closed"])
            at += timedelta(minutes=0 if t["reason"] in AT_OPEN else 1)
            row = next(
                (
                    r
                    for k in range(REACH + 1)
                    for r in rows.get(at + timedelta(minutes=k), [])
                    if r["strike"] == atm["strike"] and r["open"] > 0
                ),
                None,
            )
            if row is None:
                why = BAND
        if why:
            skipped[why] += 1
            if why == BAND and rupees:  # R-unit results cannot be added to rupees
                dropped += t["net"]
            continue
        buy = sel.fill_price(atm["open"], 1, TICK, SLIP_TICKS)
        sell = sel.fill_price(row["open"], -1, TICK, SLIP_TICKS)
        fees = option_charges(buy, sell, qty, day, brokerage).total
        gross = (sell - buy) * qty
        out.append(
            dict(
                side=t["side"],
                kind=kind,
                strike=atm["strike"],
                opened=t["opened"],
                closed=t["closed"],
                entry=buy,
                exit=sell,
                reason=t["reason"],
                qty=qty,
                gross=round(gross, 2),
                fees=round(fees, 2),
                net=round(gross - fees, 2),
            )
        )
    info = dict(
        priced=len(out),
        skipped=dict(skipped),
        qty=qty,
        dropped_index_net=round(dropped, 2) if rupees else None,
    )
    return out, info
